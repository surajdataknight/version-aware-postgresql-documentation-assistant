// pgimport verifies an official source release before exposing its manual to the parser.
package main

import (
	"archive/tar"
	"compress/bzip2"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

//go:embed releases.json
var manifest []byte

func digest(file *os.File) (string, error) {
	h := sha256.New()
	if _, err := io.Copy(h, file); err != nil {
		return "", err
	}
	_, err := file.Seek(0, io.SeekStart)
	return hex.EncodeToString(h.Sum(nil)), err
}

// Cache only complete downloads. Open the verified file once for hashing and extraction.
func archiveFor(fileName, url, expected string) (*os.File, error) {
	file, err := os.Open(fileName)
	if errors.Is(err, os.ErrNotExist) {
		if err := os.MkdirAll(filepath.Dir(fileName), 0755); err != nil {
			return nil, err
		}
		client := http.Client{Timeout: 10 * time.Minute}
		response, err := client.Get(url)
		if err != nil {
			return nil, err
		}
		defer response.Body.Close()
		if response.StatusCode != http.StatusOK {
			return nil, fmt.Errorf("download: %s", response.Status)
		}
		tmp, err := os.CreateTemp(filepath.Dir(fileName), ".archive-*")
		if err != nil {
			return nil, err
		}
		defer os.Remove(tmp.Name())
		defer tmp.Close()
		if _, err := io.Copy(tmp, response.Body); err != nil {
			return nil, err
		}
		if _, err := tmp.Seek(0, io.SeekStart); err != nil {
			return nil, err
		}
		got, err := digest(tmp)
		if err != nil {
			return nil, err
		}
		if got != expected {
			return nil, fmt.Errorf("checksum mismatch for %s", url)
		}
		if err := tmp.Close(); err != nil {
			return nil, err
		}
		if err := os.Link(tmp.Name(), fileName); err != nil && !errors.Is(err, os.ErrExist) {
			return nil, err
		}
		file, err = os.Open(fileName)
		if err != nil {
			return nil, err
		}
	} else if err != nil {
		return nil, err
	}
	got, err := digest(file)
	if err != nil || got != expected {
		file.Close()
		return nil, fmt.Errorf("cannot verify %s: expected %s, got %s (%v)", fileName, expected, got, err)
	}
	return file, nil
}

func bundledHTML(file *os.File, release, dir string) (bool, error) {
	tr := tar.NewReader(bzip2.NewReader(file))
	prefix := "postgresql-" + release + "/doc/src/sgml/html/"
	found := false
	for {
		entry, err := tr.Next()
		if err == io.EOF {
			return found, nil
		}
		if err != nil {
			return false, err
		}
		name, ok := strings.CutPrefix(entry.Name, prefix)
		if !ok || entry.Typeflag != tar.TypeReg || path.Base(name) != name || !strings.HasSuffix(name, ".html") {
			continue
		}
		output, err := os.OpenFile(filepath.Join(dir, name), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0644)
		if err != nil {
			return false, err
		}
		_, err = io.Copy(output, tr)
		closeErr := output.Close()
		if err != nil {
			return false, err
		}
		if closeErr != nil {
			return false, closeErr
		}
		found = true
	}
}

func command(dir, program string, args ...string) error {
	cmd := exec.Command(program, args...)
	cmd.Dir = dir
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd.Run()
}

func run() error {
	release := flag.String("release", "", "pinned patch release (16.8, 17.4, 17.5)")
	data := flag.String("data", "", "durable data directory outside the checkout")
	python := flag.String("python", "python", "Python interpreter with lxml")
	indexMode := flag.String("index", "snapshot", "snapshot, keyword, or hybrid")
	flag.Parse()
	var pins map[string]string
	if err := json.Unmarshal(manifest, &pins); err != nil {
		return err
	}
	expected, ok := pins[*release]
	if *indexMode != "snapshot" && *indexMode != "keyword" && *indexMode != "hybrid" {
		return errors.New("invalid -index mode")
	}
	if !ok || *data == "" {
		return errors.New("supply -release and -data; run from the project root")
	}
	root, err := filepath.Abs(*data)
	if err != nil {
		return err
	}
	name := "postgresql-" + *release + ".tar.bz2"
	url := "https://ftp.postgresql.org/pub/source/v" + *release + "/" + name
	file, err := archiveFor(filepath.Join(root, "archives", name), url, expected)
	if err != nil {
		return err
	}
	defer file.Close()
	work, err := os.MkdirTemp(root, ".render-*")
	if err != nil {
		return err
	}
	defer os.RemoveAll(work)
	htmlDir := filepath.Join(work, "html")
	if err := os.Mkdir(htmlDir, 0755); err != nil {
		return err
	}
	bundled, err := bundledHTML(file, *release, htmlDir)
	if err != nil {
		return err
	}
	render := "HTML bundled in verified source release"
	if !bundled {
		if runtime.GOOS == "windows" {
			return errors.New("archive has no bundled HTML; run the same command under WSL2 with the documentation build tools installed")
		}
		// Native WSL storage supports configure's Unix links and avoids slow source builds on DrvFS.
		buildDir, err := os.MkdirTemp("", "pgmanual-build-*")
		if err != nil {
			return err
		}
		defer os.RemoveAll(buildDir)
		if err := command(buildDir, "tar", "-xjf", file.Name()); err != nil {
			return err
		}
		src := filepath.Join(buildDir, "postgresql-"+*release)
		if err := command(src, "./configure", "--without-icu", "--without-readline", "--without-zlib"); err != nil {
			return err
		}
		if err := command(src, "make", "-C", "doc/src/sgml", "html"); err != nil {
			return err
		}
		htmlDir = filepath.Join(src, "doc/src/sgml/html")
		render = "./configure --without-icu --without-readline --without-zlib && make -C doc/src/sgml html"
		for _, tool := range []string{"make", "xmllint", "xsltproc"} {
			output, err := exec.Command(tool, "--version").CombinedOutput()
			if err != nil {
				return fmt.Errorf("read %s version: %w", tool, err)
			}
			line, _, _ := strings.Cut(strings.TrimSpace(string(output)), "\n")
			render += "\n" + tool + ": " + line
		}
	}
	packageManual := exec.Command(*python, "-m", "pgmanual.snapshot", root, htmlDir, *release, url, expected, render)
	packageManual.Stderr = os.Stderr
	output, err := packageManual.Output()
	if err != nil {
		return err
	}
	snapshot := strings.TrimSpace(string(output))
	fmt.Println(snapshot)
	if *indexMode == "snapshot" {
		return nil
	}
	if err := command("", *python, "-m", "pgmanual", "--data", root, "migrate"); err != nil {
		return err
	}
	args := []string{"-m", "pgmanual", "--data", root, "index", snapshot}
	if *indexMode == "hybrid" {
		args = append(args, "--embeddings")
	}
	return command("", *python, args...)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
