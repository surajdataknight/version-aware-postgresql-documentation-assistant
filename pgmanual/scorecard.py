"""Score evaluation JSONL against original source evidence and independent claim reviews."""

import json
from collections import defaultdict
from functools import lru_cache
from math import ceil

from .benchmark import CASES, fact_matches, ranking
from .index import page_role
from .snapshot import open_citation


def read_rows(path):
    # Windows PowerShell redirection can produce UTF-16 JSONL.
    with path.open("rb") as source:
        prefix = source.read(2)
    encoding = "utf-16" if prefix in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    with path.open(encoding=encoding) as source:
        for number, line in enumerate(source, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("expected a JSON object")
                except ValueError as exc:
                    raise ValueError(f"{path}:{number}: {exc}") from exc
                yield row


def case_for(row):
    for case in CASES:
        if (row.get("release"), row.get("question")) == (case.release, case.question):
            if row.get("case_id", case.id) == case.id and row.get("role", "all") == case.role:
                return case
    raise ValueError(f"unknown benchmark case or scope: {row.get('question')!r}")


def review_key(case, claim):
    return case.id, claim["release"], claim["role"], claim["citation"], claim["quote"]


def review_template(rows):
    seen = set()
    for row in rows:
        case = case_for(row)
        for claim in row.get("claims", []):
            key = review_key(case, claim)
            if key not in seen:
                seen.add(key)
                yield {"case_id": case.id, "question": case.question, "release": claim["release"],
                       "role": claim["role"], "citation": claim["citation"], "quote": claim["quote"],
                       "required_facts": case.facts, "reviewer": "", "statements": None}


def load_reviews(rows):
    cases = {c.id: c for c in CASES}
    reviews = {}
    for row in rows:
        case = cases.get(row.get("case_id"))
        if case is None:
            raise ValueError("unknown case_id in claim review")
        if row.get("statements") is None:
            continue
        key = review_key(case, row)
        statements = row["statements"]
        if (key in reviews or not isinstance(row.get("reviewer"), str) or not row["reviewer"].strip()
                or not isinstance(statements, list) or not statements):
            raise ValueError(f"duplicate or incomplete review for {key[:4]}")
        for item in statements:
            if (not isinstance(item, dict) or not isinstance(item.get("claim"), str)
                    or not item["claim"].strip() or type(item.get("supported")) is not bool
                    or type(item.get("correct")) is not bool or not isinstance(item.get("facts"), list)
                    or not all(isinstance(f, str) and f in case.facts for f in item["facts"])):
                raise ValueError(f"invalid statement or fact ID in review for {case.id}")
        reviews[key] = statements
    return reviews


def ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def score_row(row, case, k, reviews, reopen):
    result = {"case_id": case.id, "release": case.release, "role": case.role,
              "mode": row["mode"], "status": row["status"], "answer_status": row.get("answer_status")}
    if "candidates" not in row:
        return result

    violations = {}

    def passage(record, stage):
        try:
            locator = record["citation"]
            release, block = reopen(locator)
            page = locator.rsplit("/", 1)[-1].partition("#")[0]
            role = page_role(page)
            valid = (release == case.release == record["release"] and role == record["role"]
                     and case.role in ("all", role) and record.get("side", 0) == 0)
            if row.get("snapshot"):
                valid = valid and locator.startswith("pgdoc://" + row["snapshot"] + "/")
            if stage == "claims":
                text = record["quote"]
                valid = valid and bool(text.strip()) and text in block["text"] and any(
                    entry["citation"] == locator and entry["release"] == release and entry["role"] == role
                    and ("id" not in record or record["id"] == entry.get("id"))
                    and text in entry["text"] for entry in valid_context)
            else:
                start, end = record["span"]
                text = block["text"][start:end]
                expected = block["text"] if stage == "candidates" else text
                valid = valid and 0 <= start < end <= len(block["text"]) and record["text"] == expected
            if valid:
                return locator, text
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            pass
        violations[stage] += 1
        return None

    violations["candidates"] = 0
    hits = [passage(hit, "candidates") for hit in row["candidates"]]
    result["ranking"] = ranking(case, hits, k)
    result["violations"] = violations
    valid_context = []
    if isinstance(row.get("context"), dict):
        violations["context"] = 0
        context = list(row["context"].values())
        packed = [passage(item, "context") for item in context]
        valid_context = [entry for entry, p in zip(context, packed) if p is not None]
        matches = fact_matches(case, [p for p in packed if p is not None])
        result["all_facts_packed"] = all(matches) if matches else None
        result["prompt_tokens"] = row.get("prompt_tokens")
    result["search_ms"] = row["search_ms"]
    if "end_to_end_ms" in row:
        result["end_to_end_ms"] = row["end_to_end_ms"]
    status = row.get("answer_status")
    if status not in ("answered", "partial evidence", "insufficient evidence"):
        return result
    result["search_and_answer_ms"] = row["search_ms"] + row["answer_ms"]
    violations["claims"] = 0
    claims = row["claims"]
    reviewed = 0
    statements = []
    covered = set()
    for claim in claims:
        valid = passage(claim, "claims") is not None
        judgment = reviews.get(review_key(case, claim))
        if judgment is None:
            continue
        reviewed += 1
        for item in judgment:
            statements.append((valid and item["supported"], item["correct"]))
            if valid and item["supported"] and item["correct"]:
                covered.update(item["facts"])
    result["reviewed_quotes"] = ratio(reviewed, len(claims))
    result["faithfulness"] = ratio(sum(supported for supported, _ in statements), len(statements))
    fully_reviewed = reviewed == len(claims)
    if case.facts:
        result["unnecessary_abstention"] = status == "insufficient evidence"
        if fully_reviewed:
            result["completeness"] = ratio(len(covered), len(case.facts))
        # Abstaining or expressly returning a partial answer cannot pass a fully answerable case.
        complete = None
        if status != "answered" or not claims or violations["claims"]:
            complete = False
        elif fully_reviewed:
            complete = len(covered) == len(case.facts) and all(s and c for s, c in statements)
        result["complete_correct"] = complete
    else:
        result["correct_abstention"] = status == "insufficient evidence" and not claims
    if status == "answered":
        completed = result.get("complete_correct", False)
        result["false_completion"] = None if completed is None else not completed
    return result


def summarize(rows):
    def rate(field):
        values = [r[field] for r in rows if r.get(field) is not None]
        return ratio(sum(values), len(values))

    ranks = [r["ranking"] for r in rows if "ranking" in r]
    summary = {"cases": len(rows), "retrieval_runs": len(ranks),
               "cases_without_retrieval": [r["case_id"] for r in rows if "ranking" not in r],
               "answer_status_counts": {}, "missing_reviews": 0}
    for row in rows:
        status = row.get("answer_status") or row["status"]
        counts = summary["answer_status_counts"]
        counts[status] = counts.get(status, 0) + 1
        coverage = row.get("reviewed_quotes", {})
        summary["missing_reviews"] += coverage.get("denominator", 0) - coverage.get("numerator", 0)
    ndcg = [rank["ndcg"] for rank in ranks if rank["ndcg"] is not None]
    summary["mean_ndcg_at_k"] = ratio(sum(ndcg), len(ndcg))
    summary["judged_hits_at_k"] = ratio(sum(r["judged_hits"] for r in ranks), sum(r["returned_hits"] for r in ranks))
    recall = [r["facts_found"] / r["facts_required"] for r in ranks if r["facts_required"]]
    summary["mean_fact_recall_at_k"] = ratio(sum(recall), len(recall))
    for field in ("all_facts_packed", "complete_correct", "false_completion",
                  "unnecessary_abstention", "correct_abstention"):
        summary[field] = rate(field)
    for field in ("faithfulness", "completeness", "reviewed_quotes"):
        values = [r[field] for r in rows if field in r]
        summary[field] = ratio(sum(v["numerator"] for v in values), sum(v["denominator"] for v in values))
    for stage in ("candidates", "context", "claims"):
        values = [r["violations"][stage] for r in rows if stage in r.get("violations", {})]
        summary[f"{stage}_violation_cases"] = ratio(sum(n > 0 for n in values), len(values))
    for field in ("end_to_end_ms", "search_and_answer_ms"):
        durations = sorted(r[field] for r in rows if field in r)
        if durations:
            summary[field] = {"n": len(durations), **{
                label: durations[ceil(q * len(durations)) - 1] for label, q in (("p50", .5), ("p95", .95))}}
    summary["pending_complete_correct"] = sum(
        "complete_correct" in r and r["complete_correct"] is None for r in rows)
    paired = {r["case_id"]: r for r in rows}
    older = paired.get("compatibility-17.4", {}).get("correct_abstention")
    newer = paired.get("compatibility-17.5", {}).get("complete_correct")
    summary["compatibility_pair_pass"] = older and newer if older is not None and newer is not None else None
    return summary


def report(data, rows, k, reviews):
    if k < 1:
        raise ValueError("k must be positive")

    @lru_cache(maxsize=256)
    def reopen(locator):
        return open_citation(data, locator)

    if not (data / "snapshots").is_dir():
        raise ValueError(f"missing manual snapshots directory: {data / 'snapshots'}")
    results = []
    modes = defaultdict(list)
    seen = set()
    for row in rows:
        case = case_for(row)
        key = case.id, row.get("mode")
        if key in seen:
            raise ValueError(f"duplicate case and mode {key}; score each run separately")
        seen.add(key)
        result = score_row(row, case, k, reviews, reopen)
        modes[result["mode"]].append(result)
        results.append(result)
    if not results:
        raise ValueError("empty evaluation")
    return {"k": k, "results": results, "by_mode": {mode: summarize(group) for mode, group in modes.items()}}
