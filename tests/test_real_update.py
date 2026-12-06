"""Opt-in interruption test on two retained patches and an isolated database."""
import os
from pathlib import Path
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql

from pgmanual.index import index, installed, migrate, resolve, search
from pgmanual.snapshot import load, open_citation


@unittest.skipUnless(all(os.environ.get(key) for key in (
    "PGDOC_TEST_DSN", "PGDOC_TEST_DATA", "PGDOC_TEST_OLD", "PGDOC_TEST_NEW")),
    "set PGDOC_TEST_DSN, PGDOC_TEST_DATA, PGDOC_TEST_OLD and PGDOC_TEST_NEW")
class RealPatchTests(unittest.TestCase):
    def test_reader_during_patch_update(self):
        data = Path(os.environ["PGDOC_TEST_DATA"])
        old, new = (os.environ[key] for key in ("PGDOC_TEST_OLD", "PGDOC_TEST_NEW"))
        _, prior = load(data, old)
        _, following = load(data, new)
        major, patch = map(int, prior["release"].split("."))
        new_major, new_patch = map(int, following["release"].split("."))
        self.assertEqual(major, new_major)
        self.assertGreater(new_patch, patch)
        encoder = None
        if os.environ.get("PGDOC_TEST_EMBEDDINGS") == "1":
            from pgmanual.embedding import Encoder
            encoder = Encoder()
        dsn = os.environ["PGDOC_TEST_DSN"]
        schema = sql.Identifier("manual_update_" + uuid4().hex)
        with psycopg.connect(dsn, autocommit=True) as writer, psycopg.connect(dsn, autocommit=True) as reader:
            writer.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                for conn in (writer, reader):
                    conn.execute(sql.SQL("SET search_path TO {}, public").format(schema))
                migrate(writer)
                index(writer, data, old, encoder)
                selected = resolve(installed(reader), str(major))

                def checkpoint_hit(build):
                    hit, = search(reader, build, "pg_basebackup --checkpoint", ["client"], encoder=encoder,
                                  mode="hybrid" if encoder else "keyword")
                    return hit

                hit = checkpoint_hit(selected)
                staged = []

                def interrupt(page, fresh):
                    staged.append(page)
                    self.assertEqual(resolve(installed(reader), str(major)), selected)
                    self.assertEqual(checkpoint_hit(selected)["citation"], hit["citation"])
                    with self.assertRaises(ValueError):
                        resolve(installed(reader), following["release"])
                    raise InterruptedError("stop after the first committed page")

                with self.assertRaises(InterruptedError):
                    index(writer, data, new, encoder, progress=interrupt)
                self.assertEqual(resolve(installed(reader), str(major)), selected)
                resumed = []
                build = index(writer, data, new, encoder, progress=lambda page, fresh: resumed.append(page))
                self.assertCountEqual(staged + resumed, following["pages"])
                active = resolve(installed(reader), str(major))
                self.assertEqual(active, (following["release"], build, new))
                self.assertIn(new, checkpoint_hit(active)["citation"])
                self.assertEqual(resolve(installed(reader), prior["release"]), selected)
                self.assertEqual(open_citation(data, hit["citation"])[1]["text"], hit["text"])
                pages = reader.execute("SELECT DISTINCT page FROM manual_evidence WHERE build_id=%s", (build,))
                self.assertEqual({row[0] for row in pages}, set(following["pages"]))
                self.assertEqual(index(writer, data, new, encoder, progress=lambda *_: self.fail("warm page")), build)
            finally:
                writer.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
