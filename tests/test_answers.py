import unittest

from pgmanual.answers import pack, validate
from pgmanual.embedding import chunks


class FixtureTokenizer:
    """A character tokenizer for deterministic boundary tests, including two special tokens."""
    def __call__(self, text, *, add_special_tokens, **kwargs):
        ids = list(range(len(text) + (2 if add_special_tokens else 0)))
        return {"input_ids": ids, "offset_mapping": [(i, i + 1) for i in range(len(text))]}


class FixtureGenerator:
    def tokens(self, question, context):
        return [0] * (3 + len(question) + sum(len(item["text"]) + 2 for item in context))


class PackingTests(unittest.TestCase):
    def test_serialized_budget_preserves_all_offsets(self):
        block = {"headings": ["Manual", "Usage"], "aliases": ["-X"], "kind": "definition",
                 "text": "-X\nfirst requirement\nsecond requirement\nthird requirement"}
        tokenizer = FixtureTokenizer()
        pieces = list(chunks(block, tokenizer, 40))
        self.assertGreater(len(pieces), 1)
        self.assertEqual("".join(block["text"][p.start:p.end] for p in pieces), block["text"])
        for p in pieces:
            self.assertLessEqual(len(tokenizer(p.serialized, add_special_tokens=True)["input_ids"]), 40)

    def test_compare_reserves_space_and_checks_release_role_and_quote(self):
        def hit(release, text):
            return {"release": release, "role": "client", "text": text, "span": (0, len(text)),
                    "citation": f"test-{release}"}
        groups = [[hit("16.8", "a" * 50), hit("16.8", "old fact")], [hit("17.4", "new fact")]]
        _, context = pack("q", groups, FixtureGenerator(), maximum=55, output=10)
        self.assertEqual({v["text"] for v in context.values()}, {"old fact", "new fact"})
        ref, entry = next(iter(context.items()))
        valid = {"id": ref, "quote": entry["text"], "role": entry["role"], "release": entry["release"]}
        self.assertEqual(validate({"claims": [valid]}, context)[0]["citation"], entry["citation"])
        for bad in ({"id": "absent"}, {"release": "9.6"}, {"role": "server"}, {"quote": "invention"}):
            with self.assertRaises(ValueError):
                validate({"claims": [valid | bad]}, context)
