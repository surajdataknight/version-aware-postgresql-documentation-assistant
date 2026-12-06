package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestRejectChangedCachedArchive(t *testing.T) {
	name := filepath.Join(t.TempDir(), "postgresql-16.8.tar.bz2")
	if err := os.WriteFile(name, []byte("damaged download"), 0600); err != nil {
		t.Fatal(err)
	}
	file, err := archiveFor(name, "", "9468083a56ce0ee7d294601b74dad3dd9fc69d87aff61f0a9fb63c813ff7efd8")
	if err == nil {
		file.Close()
		t.Fatal("accepted a cached archive with a mismatched digest")
	}
}
