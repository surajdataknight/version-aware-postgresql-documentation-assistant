import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from test_sources import synthetic


@unittest.skipUnless(os.environ.get("PGDOC_TEST_DSN"), "set PGDOC_TEST_DSN to an isolated PostgreSQL database")
class IndexTests(unittest.TestCase):
    def test_scope_replay_and_unavailable_patch(self):
        import psycopg
        from psycopg import sql
        from pgmanual.index import index, installed, migrate, resolve, search
        from pgmanual.snapshot import open_citation
        with tempfile.TemporaryDirectory() as temp, psycopg.connect(os.environ["PGDOC_TEST_DSN"]) as conn:
            data = Path(temp)
            schema = "manual_test_" + uuid4().hex
            try:
                conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                conn.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(schema)))
                migrate(conn)
                first = synthetic(data, "16.8", "-X")
                second = synthetic(data, "17.4", "-i")
                old_build = index(conn, data, first)
                new_build = index(conn, data, second)
                self.assertEqual(index(conn, data, first), old_build)
                self.assertNotEqual(new_build, old_build)
                versions = installed(conn)
                with self.assertRaisesRegex(ValueError, "16.8"):
                    resolve(versions, "16.7")
                for major, expected, snap in [("16", "16.8", first), ("17", "17.4", second)]:
                    hits = search(conn, resolve(versions, major), "pg_basebackup -i manifest", ["client"])
                    self.assertTrue(hits)
                    self.assertTrue(all(h["release"] == expected and h["role"] == "client" for h in hits))
                    self.assertTrue(all(snap in h["citation"] for h in hits))
                    for hit in hits:
                        self.assertEqual(open_citation(data, hit["citation"])[1]["text"], hit["text"])
                    if major == "16":
                        self.assertFalse(any("exact" in h["routes"] for h in hits))
                        self.assertEqual(search(conn, resolve(versions, major), "pg_basebackup -i", ["client"]), [])
                    else:
                        self.assertIn("exact", hits[0]["routes"])
                        literal = search(conn, resolve(versions, major), "pg_basebackup -i", ["client"])
                        self.assertEqual([h["citation"] for h in literal], [hits[0]["citation"]])
            finally:
                conn.rollback()



    def test_interrupted_patch_keeps_reader_on_published_build(self):
        """Exercise committed progress with two connections and a synthetic encoder."""
        import psycopg
        from psycopg import sql
        from pgmanual.index import index, installed, migrate, resolve, search
        from pgmanual.snapshot import open_citation
        from test_answers import FixtureTokenizer

        class Encoder:
            tokenizer = FixtureTokenizer()
            max_tokens = 128
            fingerprint = "synthetic-integration-test-only"
            computed = 0

            def encode(self, texts):
                self.computed += len(texts)
                return [[1.0] + [0.0] * 383 for _ in texts]

            def query(self, text):
                return [1.0] + [0.0] * 383

        dsn = os.environ["PGDOC_TEST_DSN"]
        with tempfile.TemporaryDirectory() as temp, psycopg.connect(dsn, autocommit=True) as writer, psycopg.connect(dsn, autocommit=True) as reader:
            data = Path(temp)
            schema = sql.Identifier("manual_test_" + uuid4().hex)
            writer.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                for conn in (writer, reader):
                    conn.execute(sql.SQL("SET search_path TO {}, public").format(schema))
                migrate(writer)
                encoder = Encoder()
                first = synthetic(data, "17.4", "-i")
                second = synthetic(data, "17.5", "-I")
                index(writer, data, first, encoder)
                selected = resolve(installed(reader), "17")
                result = search(reader, selected, "pg_basebackup -i", ["client"], encoder=encoder, mode="hybrid")
                old = next(h for h in result if "exact" in h["routes"])
                self.assertTrue(any("dense" in h["routes"] for h in result))
                # A long question naming an exact option can also match a clipped dense span.
                from unittest.mock import patch
                block = int(old["citation"].split("#b")[1])
                with patch("pgmanual.dense.candidates", return_value=[
                    ("app-pgbasebackup.html", 1, 0, 6), ("app-pgbasebackup.html", block, 0, 2)
                ]):
                    first_hit, = search(reader, selected, "pg_basebackup -i shared paragraph",
                                        ["client"], limit=1, encoder=encoder, mode="hybrid")
                self.assertEqual(first_hit["citation"], old["citation"])
                self.assertEqual(first_hit["span"], (0, len(first_hit["text"])))
                before = encoder.computed
                index(writer, data, first, encoder)
                self.assertEqual(before, encoder.computed)

                def interrupt(page, count):
                    self.assertEqual(resolve(installed(reader), "17"), selected)
                    raise InterruptedError("synthetic interruption")

                with self.assertRaises(InterruptedError):
                    index(writer, data, second, encoder, progress=interrupt)
                progress = writer.execute("""SELECT count(*) FROM manual_build_page p JOIN manual_import i
                                          USING(build_id) WHERE i.status='staging'""").fetchone()[0]
                self.assertEqual(progress, 1)
                self.assertEqual(resolve(installed(reader), "17"), selected)
                index(writer, data, second, encoder)
                self.assertEqual(resolve(installed(reader), "17")[0], "17.5")
                self.assertEqual(open_citation(data, old["citation"])[1]["text"], old["text"])
            finally:
                writer.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
