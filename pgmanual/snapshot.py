"""Package a verified render as a content-addressed, immutable snapshot."""

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

from .blocks import blocks, document, excerpt

COMMON = {
    "backup.html", "backup-dump.html", "backup-file.html", "continuous-archiving.html",
    "runtime-config-wal.html", "wal-configuration.html", "app-pgbasebackup.html",
    "app-pgverifybackup.html", "app-pgreceivewal.html", "pgarchivecleanup.html",
    "app-pgdump.html", "app-pg-dumpall.html", "app-pgrestore.html",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def publish(data, html_dir, release, url, archive_hash, render):
    major = release.split(".")[0]
    title = document((html_dir / "index.html").read_bytes()).findtext(".//title")
    if title != f"PostgreSQL {release} Documentation":
        raise ValueError(f"rendered manual title does not match release: {title!r}")
    pages = COMMON | {f"release-{major}.html", f"release-{release.replace('.', '-')}.html"}
    if major == "17":
        pages |= {"app-pgcombinebackup.html", "app-pgwalsummary.html"}
    root = data / "snapshots"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        stage = Path(scratch) / "snapshot"
        (stage / "pages").mkdir(parents=True)
        (stage / "blocks").mkdir()
        manifest = {"format": 1, "release": release, "source_url": url,
                    "archive_sha256": archive_hash, "render": render, "pages": {}}
        for page in sorted(pages):
            raw = (html_dir / page).read_bytes()
            parsed = blocks(raw)
            if not parsed:
                raise ValueError(f"empty page {page}")
            payload = encoded(parsed)
            manifest["pages"][page] = {"html_sha256": sha(raw), "blocks_sha256": sha(payload),
                                       "count": len(parsed)}
            (stage / "pages" / page).write_bytes(raw)
            (stage / "blocks" / (page + ".json")).write_bytes(payload)
        raw_manifest = encoded(manifest)
        snapshot = sha(raw_manifest)
        (stage / "manifest.json").write_bytes(raw_manifest)
        destination = root / snapshot
        try:
            stage.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            verify(data, snapshot)
        return snapshot


def checked(path, expected):
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError(f"integrity check failed: {path}")
    return raw


def load(data, snapshot):
    if not re.fullmatch(r"[0-9a-f]{64}", snapshot):
        raise ValueError("invalid snapshot ID")
    folder = data / "snapshots" / snapshot
    return folder, json.loads(checked(folder / "manifest.json", snapshot))


def verify(data, snapshot):
    folder, manifest = load(data, snapshot)
    for page, info in manifest["pages"].items():
        doc = document(checked(folder / "pages" / page, info["html_sha256"]))
        for block in page_blocks(folder, manifest, page):
            nodes = [node for path in block["paths"] for node in doc.xpath(path)]
            if len(nodes) != len(block["paths"]) or excerpt(nodes) != block["text"]:
                raise ValueError(f"stored passage differs from retained HTML: {page}")


def page_blocks(folder, manifest, page):
    return json.loads(checked(folder / "blocks" / (page + ".json"),
                              manifest["pages"][page]["blocks_sha256"]))


def citation(snapshot, page, ordinal):
    return f"pgdoc://{snapshot}/{page}#b{ordinal}"


def open_citation(data, locator):
    match = re.fullmatch(r"pgdoc://([0-9a-f]{64})/([a-z0-9-]+\.html)#b([1-9][0-9]*)", locator)
    if not match:
        raise ValueError("invalid citation")
    snapshot, page, ordinal = match.groups()
    folder, manifest = load(data, snapshot)
    if page not in manifest["pages"]:
        raise ValueError("page outside snapshot")
    items = page_blocks(folder, manifest, page)
    if int(ordinal) > len(items):
        raise ValueError("block outside page")
    block = items[int(ordinal) - 1]
    raw = checked(folder / "pages" / page, manifest["pages"][page]["html_sha256"])
    doc = document(raw)
    nodes = [node for path in block["paths"] for node in doc.xpath(path)]
    if len(nodes) != len(block["paths"]) or excerpt(nodes) != block["text"]:
        raise ValueError("citation differs from retained HTML")
    return manifest["release"], block


if __name__ == "__main__":
    data, html_dir, release, url, digest, render = sys.argv[1:]
    print(publish(Path(data), Path(html_dir), release, url, digest, render))
