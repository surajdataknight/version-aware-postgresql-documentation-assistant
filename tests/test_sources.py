import tempfile
import unittest
from pathlib import Path

from pgmanual.blocks import blocks
from pgmanual.snapshot import COMMON, citation, load, open_citation, publish, verify


def synthetic(data, release, option):
    """A tiny, artificial DocBook manual with two identically named commands."""
    src = data / ("fixture-" + release)
    src.mkdir()
    name = f"PostgreSQL {release} Documentation"
    (src / "index.html").write_text(f"<html><head><title>{name}</title></head><body/></html>")
    major = release.split(".")[0]
    pages = COMMON | {f"release-{major}.html", "release-" + release.replace(".", "-") + ".html"}
    if major == "17":
        pages.update(["app-pgcombinebackup.html", "app-pgwalsummary.html"])
    for page in pages:
        title = "pg_basebackup" if page == "app-pgbasebackup.html" else "fixture"
        body = '<p>Shared paragraph.</p>'
        if page == "app-pgbasebackup.html":
            body += (f'<dl><dt><code class="option">{option}</code></dt>'
                     '<dd><p>Manifest fixture requirement.</p></dd></dl>')
        html = (f'<html><head><title>{title}</title></head><body><div class="navheader">Next</div>'
                f'<span class="refentrytitle">{title}</span><h2>Usage</h2>{body}'
                '<pre>  synthetic example\n    second line</pre></body></html>')
        (src / page).write_bytes(html.encode("utf-8"))
    return publish(data, src, release, "synthetic fixture", "", "test")


class SourceTests(unittest.TestCase):
    def test_citation_reopens_source_and_detects_damage(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            snap = synthetic(data, "16.8", "-X")
            verify(data, snap)
            page = "app-pgbasebackup.html"
            _, block = open_citation(data, citation(snap, page, 2))
            self.assertEqual(block["aliases"], ["-X"])
            self.assertIn("Manifest fixture requirement.", block["text"])
            self.assertNotIn("Next", block["text"])
            _, code = open_citation(data, citation(snap, page, 3))
            self.assertEqual(code["text"], "  synthetic example\n    second line")
            with self.assertRaises(ValueError):
                open_citation(data, citation(snap, page, 0))
            folder, _ = load(data, snap)
            (folder / "pages" / page).write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "integrity"):
                open_citation(data, citation(snap, page, 2))

    def test_admonition_keeps_subject_and_code(self):
        raw = b'<html><body><div class="warning"><h3>Warning</h3><p>Read first.</p><pre>  x\n y</pre></div></body></html>'
        block, = blocks(raw)
        self.assertEqual(block["kind"], "warning")
        self.assertEqual(block["text"], "Warning\nRead first.\n  x\n y")
