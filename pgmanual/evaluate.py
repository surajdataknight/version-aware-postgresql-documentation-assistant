"""Capture retrieval, packing and generation through the normal application paths."""

from time import perf_counter
from urllib.error import URLError

from .answers import LocalGenerator, answer, pack
from .benchmark import CASES, fact_matches
from .index import ROLES, installed, resolve, retrieve
from .snapshot import open_citation


def evaluate(conn, data, modes, port, *, answers=False):
    from .embedding import Encoder
    versions = installed(conn)
    encoder = Encoder() if any(m != "keyword" for m in modes) else None
    for case in CASES:
        version, question = case.release, case.question
        base = {"case_id": case.id, "role": case.role, "release": version, "question": question}
        try:
            selected = resolve(versions, version)
        except ValueError as exc:
            for mode in modes:
                yield base | {"mode": mode, "status": str(exc)}
            continue
        roles = ROLES if case.role == "all" else [case.role]
        server = LocalGenerator(port, scopes=[{"release": version, "role": case.role}])

        def matches(records, text):
            return fact_matches(case, [(r["citation"], text(r)) for r in records
                                       if r["release"] == version and r["role"] in roles])

        for mode in modes:
            started = perf_counter()
            hits = retrieve(conn, selected, question, roles, data, encoder=encoder, mode=mode, context=True)
            retrieved = perf_counter()
            if answers:
                outcome = answer(question, [hits], server)
            else:
                try:
                    tokens, evidence = pack(question, [hits], server)
                    outcome = {"prompt_tokens": len(tokens), "context": evidence, "status": "evaluated"}
                except (URLError, OSError, TimeoutError):
                    outcome = {"status": "generator tokenizer unavailable"}
            finished = perf_counter()

            invalid = 0
            for hit in hits:
                try:
                    release, block = open_citation(data, hit["citation"])
                    invalid += int(release != version or block["text"] != hit["text"])
                except (ValueError, OSError):
                    invalid += 1
            result = base | {"mode": mode, "snapshot": selected[2], "build": selected[1],
                             "facts": [sources[0] for sources in case.facts.values()],
                             "search_ms": (retrieved - started) * 1000, "candidates": hits,
                             "forbidden_version_hits": sum(h["release"] != version for h in hits),
                             "invalid_citations": invalid,
                             "candidate_facts": matches(hits, lambda h: h["text"][slice(*h["span"])])}
            if answers:
                result.update(answer_status=outcome["status"], claims=outcome["claims"],
                              answer_ms=(finished - retrieved) * 1000,
                              end_to_end_ms=(finished - started) * 1000,
                              answer_facts=matches(outcome["claims"], lambda h: h["quote"]))
            if "detail" in outcome:
                result["detail"] = outcome["detail"]
            if "prompt_tokens" not in outcome:
                yield result | {"packed_facts": None, "status": outcome["status"]}
                continue
            context = outcome["context"]
            packed = matches(context.values(), lambda h: h["text"])
            yield result | {"prompt_tokens": outcome["prompt_tokens"], "context": context,
                            "packed_facts": packed, "all_facts_packed": all(packed) if packed else None,
                            "status": "evaluated"}
