"""Check original source spans at equal retrieval and generation budgets."""

from time import perf_counter
from urllib.error import URLError

from .answers import LocalGenerator, pack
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


def evaluate(conn, data, modes, port):
    from .embedding import Encoder
    versions = installed(conn)
    encoder = Encoder() if any(m != "keyword" for m in modes) else None
    server = LocalGenerator(port)
    for version, question, facts in CASES:
        try:
            selected = resolve(versions, version)
        except ValueError as exc:
            yield {"release": version, "status": str(exc)}
            continue
        for mode in modes:
            before = perf_counter()
            hits = retrieve(conn, selected, question, ROLES, data, encoder=encoder, mode=mode, context=True)
            ms = (perf_counter() - before) * 1000
            invalid = 0
            for hit in hits:
                release, block = open_citation(data, hit["citation"])
                invalid += int(release != version or block["text"] != hit["text"])
            result = {"release": version, "mode": mode, "question": question, "facts": facts,
                      "search_ms": ms, "forbidden_version_hits": sum(h["release"] != version for h in hits),
                      "invalid_citations": invalid, "candidates": hits,
                      "candidate_facts": matched([(h["citation"], h["text"]) for h in hits], facts)}
            try:
                tokens, evidence = pack(question, [hits], server)
            except (URLError, OSError, TimeoutError):
                yield result | {"packed_facts": None, "status": "generator tokenizer unavailable"}
                continue
            packed = matched([(h["citation"], h["text"]) for h in evidence.values()], facts)
            yield result | {"prompt_tokens": len(tokens), "context": evidence, "packed_facts": packed,
                            "all_facts_packed": all(packed), "status": "evaluated"}
