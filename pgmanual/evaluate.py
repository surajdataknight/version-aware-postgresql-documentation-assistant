"""Check original source spans at equal retrieval and generation budgets."""

from time import perf_counter
from urllib.error import URLError

from .answers import LocalGenerator, answer, pack
from .index import ROLES, installed, resolve, retrieve
from .snapshot import open_citation

CASES = [
    ("16.8", "pg_basebackup --checkpoint", [
        ("app-pgbasebackup.html", "--checkpoint={fast|spread}"),
        ("app-pgbasebackup.html", "spread (the default)")]),
    ("17.4", "For pg_basebackup -i what manifest do I supply and which LSNs must the WAL summaries cover?", [
        ("app-pgbasebackup.html", "backup manifest for the reference backup must be provided"),
        ("continuous-archiving.html", "from the start LSN of the prior backup to the start LSN of the current backup")]),
]


def matched(passages, facts):
    return [any(loc.split("/")[-1].split("#")[0] == page and text in body
                for loc, body in passages) for page, text in facts]


def evaluate(conn, data, modes, port, *, answers=False):
    from .embedding import Encoder
    versions = installed(conn)
    encoder = Encoder() if any(m != "keyword" for m in modes) else None
    for version, question, facts in CASES:
        try:
            selected = resolve(versions, version)
        except ValueError as exc:
            yield {"release": version, "status": str(exc)}
            continue
        server = LocalGenerator(port, scopes=[{"release": version, "role": "all"}])
        for mode in modes:
            before = perf_counter()
            hits = retrieve(conn, selected, question, ROLES, data, encoder=encoder, mode=mode, context=True)
            ms = (perf_counter() - before) * 1000
            invalid = 0
            for hit in hits:
                try:
                    release, block = open_citation(data, hit["citation"])
                    invalid += int(release != version or block["text"] != hit["text"])
                except (ValueError, OSError):
                    invalid += 1
            result = {"release": version, "mode": mode, "question": question, "facts": facts,
                      "search_ms": ms, "forbidden_version_hits": sum(h["release"] != version for h in hits),
                      "invalid_citations": invalid, "candidates": hits,
                      "candidate_facts": matched([(h["citation"], h["text"][slice(*h["span"])]) for h in hits], facts)}
            started = perf_counter()
            if answers:
                outcome = answer(question, [hits], server)
                result.update(answer_status=outcome["status"], claims=outcome["claims"],
                              answer_ms=(perf_counter() - started) * 1000,
                              answer_facts=matched([(h["citation"], h["quote"]) for h in outcome["claims"]], facts))
                if "detail" in outcome:
                    result["detail"] = outcome["detail"]
                if "prompt_tokens" not in outcome:
                    yield result | {"packed_facts": None, "status": outcome["status"]}
                    continue
                evidence, token_count = outcome["context"], outcome["prompt_tokens"]
            else:
                try:
                    tokens, evidence = pack(question, [hits], server)
                    token_count = len(tokens)
                except (URLError, OSError, TimeoutError):
                    yield result | {"packed_facts": None, "status": "generator tokenizer unavailable"}
                    continue
            packed = matched([(h["citation"], h["text"]) for h in evidence.values()], facts)
            yield result | {"prompt_tokens": token_count, "context": evidence, "packed_facts": packed,
                            "all_facts_packed": all(packed), "status": "evaluated"}
