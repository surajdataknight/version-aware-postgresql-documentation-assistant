import os
import unittest
from unittest.mock import patch

from pgmanual.answers import LocalGenerator, answer, pack, validate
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
    def test_invalid_quote_gets_one_repair_using_the_same_context(self):
        from unittest.mock import Mock
        generator = FixtureGenerator()
        false_claim = {"id": "E1", "release": "17.4", "role": "client", "quote": "invented"}
        generator.complete = Mock(return_value={"claims": [false_claim]})
        hit = {"release": "17.4", "role": "client", "text": "Use a manifest.", "span": (0, 15),
               "citation": "fixture"}
        outcome = answer("Which manifest?", [[hit]], generator)
        self.assertEqual(outcome["status"], "insufficient evidence")
        self.assertEqual(outcome["claims"], [])
        first, second = generator.complete.call_args_list
        self.assertEqual(first.args, second.args)
        self.assertFalse(first.kwargs["repair"])
        self.assertTrue(second.kwargs["repair"])

    def test_empty_retrieval_abstains_without_server(self):
        result = answer("pg_basebackup -i", [[], []], None)
        self.assertEqual(result["status"], "insufficient evidence")
        self.assertEqual(result["missing_sides"], [0, 1])

    def test_unknown_named_subject_abstains_on_generic_matches(self):
        hit = {"text": "Back up the database cluster.", "span": (0, 29), "command": ""}
        result = answer("How do I configure Oracle RAC?", [[hit]], None)
        self.assertEqual(result["status"], "insufficient evidence")
        self.assertIn("RAC", result["detail"])

    def test_template_includes_requested_side_even_without_evidence(self):
        import json
        from unittest.mock import patch
        scopes = [{"release": "17.4", "role": "client"}, {"release": "16.8", "role": "server"}]
        server = LocalGenerator(8080, scopes=scopes)
        with patch.object(server, "call", side_effect=[{"prompt": "rendered"}, {"tokens": [1]}]) as call:
            self.assertEqual(server.tokens("Which server is supported?", []), [1])
        _, payload = call.call_args_list[0].args
        request = json.loads(payload["messages"][-1]["content"])
        self.assertEqual(request["requested"], scopes)

    def test_only_reviewed_quotes_count_toward_answer_status(self):
        scopes = [{"release": "17.4", "role": "client"}, {"release": "16.8", "role": "server"}]
        server = LocalGenerator(8080, scopes=scopes)
        question = "Can this client take an incremental backup from this server?"
        quotes = ["Incremental backups require server version 17 or later.",
                  "Instructs the server where to place the base backup."]
        groups = [[scope | {"text": quote, "citation": str(i), "span": (0, len(quote))}]
                  for i, (scope, quote) in enumerate(zip(scopes, quotes))]
        claims = [scope | {"id": f"{scope['release']}/{scope['role']}/E{i}", "quote": quote}
                  for i, (scope, quote) in enumerate(zip(scopes, quotes), 1)]
        with patch.object(server, "tokens", return_value=[1]), patch.object(
                server, "complete", return_value={"claims": claims}), patch.object(
                server, "review_json", side_effect=[{"support": quotes[0]}, {"reason": "States the minimum version.", "grade": "answers_question"},
                                                    {"support": quotes[1]}]):
            result = answer(question, groups, server)
        self.assertEqual(result["status"], "partial evidence")
        self.assertEqual(result["missing_sides"], [1])
        self.assertEqual([c["citation"] for c in result["claims"]], ["0"])

    def test_unverified_reviews_cannot_publish_a_citation(self):
        server = LocalGenerator(8080, scopes=[{"release": "17.4", "role": "client"}])
        question = "Where is the backup written?"
        hit = {"release": "17.4", "role": "client", "text": "At the target.", "span": (0, 14),
               "citation": "fixture"}
        claim = {"id": "E1", "quote": hit["text"], "release": "17.4", "role": "client"}
        for review in ({"support": ""}, {"support": "invented"}, {}, {"support": None}):
            with self.subTest(review=review), patch.object(server, "tokens", return_value=[1]), patch.object(
                    server, "complete", return_value={"claims": [claim]}), patch.object(
                    server, "review_json", return_value=review):
                result = answer(question, [[hit]], server)
            self.assertEqual(result["status"], "insufficient evidence")
            self.assertEqual(result["claims"], [])

    @unittest.skipUnless(os.environ.get("PGDOC_TEST_LLAMA_PORT"), "requires the pinned local generator")
    def test_local_reviewer_distinguishes_location_from_compatibility(self):
        server_port = int(os.environ["PGDOC_TEST_LLAMA_PORT"])
        server = LocalGenerator(server_port, scopes=[
            {"release": "17.4", "role": "client"}, {"release": "16.8", "role": "server"}])
        location = "Instructs the server where to place the base backup. The default target is client, which specifies that the backup should be sent to the machine where pg_basebackup is running."
        question = "Can this client take an incremental backup from this server?"
        command = {"command": "pg_basebackup"}
        for text, expected in [(location, False),
                               ("Incremental backups only work with server version 17 and later.", True)]:
            claim = {"release": "17.4", "role": "client", "quote": text}
            support = server.supporting_span(question, claim, command, requires_version_rule=True)
            self.assertEqual(bool(support), expected)

        server = LocalGenerator(server_port, scopes=[{"release": "17.4", "role": "client"}])
        claim = {"release": "17.4", "role": "client", "quote": location}
        for question, expected in [("Where does pg_basebackup send the backup by default?", True),
                                   ("Which manifest must I provide to pg_basebackup?", False)]:
            span = server.supporting_span(question, claim, command, requires_version_rule=False)
            self.assertEqual(bool(span), expected)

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
        for key, item in context.items():
            self.assertTrue(key.startswith(f"{item['release']}/{item['role']}/"))
        ref, entry = next(iter(context.items()))
        valid = {"id": ref, "quote": entry["text"], "role": entry["role"], "release": entry["release"]}
        self.assertEqual(validate({"claims": [valid]}, context)[0]["citation"], entry["citation"])
        for bad in ({"id": "absent"}, {"release": "9.6"}, {"role": "server"}, {"quote": "invention"}):
            with self.assertRaises(ValueError):
                validate({"claims": [valid | bad]}, context)
