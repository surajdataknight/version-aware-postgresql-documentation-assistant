import argparse
import json
import os
import sys
import uuid
from pathlib import Path

from .snapshot import load, open_citation, verify


def main():
    parser = argparse.ArgumentParser(description="Search a local PostgreSQL manual or reopen a frozen citation.")
    parser.add_argument("--data", type=Path, required=True, help="snapshot and trace directory")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("migrate")
    bench = sub.add_parser("evaluate")
    bench.add_argument("--modes", nargs="+", choices=["keyword", "dense", "hybrid"], default=["keyword"])
    bench.add_argument("--port", type=int, default=8080)
    bench.add_argument("--answers", action="store_true", help="generate and score final cited quotes")
    score = sub.add_parser("score", help="score a saved evaluate JSONL file against the local manuals")
    score.add_argument("results", type=Path)
    score.add_argument("--k", type=int, default=5)
    scoring = score.add_mutually_exclusive_group()
    scoring.add_argument("--reviews", type=Path, help="independent claim judgments in JSONL")
    scoring.add_argument("--review-template", action="store_true", help="emit unique quotes for review as JSONL")
    sub.add_parser("coverage")
    sub.add_parser("snapshots")
    sub.add_parser("verify").add_argument("snapshot")
    batch = sub.add_parser("index")
    batch.add_argument("snapshot")
    batch.add_argument("--embeddings", action="store_true")
    batch.add_argument("--flat", action="store_true", help="flat-window comparison index")
    sub.add_parser("download-models").add_argument("model", choices=["embedding", "generator"])
    sub.add_parser("open").add_argument("citation")
    sub.add_parser("trace").add_argument("id", type=uuid.UUID)
    for name in ("search", "ask", "compare"):
        query = sub.add_parser(name)
        query.add_argument("version")
        if name == "compare":
            query.add_argument("other_version")
            query.add_argument("--other-role", choices=["client", "server", "release"])
        query.add_argument("question")
        query.add_argument("--role", choices=["client", "server", "release"])
        query.add_argument("--mode", choices=["auto", "keyword", "dense", "hybrid"], default="auto")
        if name != "search":
            query.add_argument("--port", type=int, default=8080, help="local llama.cpp port")
    args = parser.parse_args()
    data = args.data
    if args.action == "download-models":
        if args.model == "embedding":
            from .embedding import model_directory
            print(model_directory(download=True))
        else:
            from .answers import fetch_generator
            print(fetch_generator())
    elif args.action == "score":
        from .scorecard import load_reviews, read_rows, report, review_template
        rows = read_rows(args.results)
        if args.review_template:
            for item in review_template(rows):
                print(json.dumps(item))
        else:
            reviews = load_reviews(read_rows(args.reviews)) if args.reviews else {}
            print(json.dumps(report(data, rows, args.k, reviews), indent=2))
    elif args.action == "open":
        release, block = open_citation(data, args.citation)
        print(f"PostgreSQL {release} | {' > '.join(block['headings'])}\n{block['text']}")
    elif args.action == "verify":
        verify(data, args.snapshot)
        print("Verified", args.snapshot)
    elif args.action == "snapshots":
        for file in sorted(data.glob("snapshots/*/manifest.json")):
            snapshot = file.parent.name
            _, manifest = load(data, snapshot)
            print(manifest["release"], snapshot, len(manifest["pages"]), "pages")
    elif args.action == "trace":
        print((data / "traces" / (str(args.id) + ".json")).read_text(encoding="utf-8"))
    else:
        import time
        import psycopg
        from .index import ROLES, index, installed, migrate, resolve, retrieve
        with psycopg.connect(os.environ.get("PGDOC_DSN", "dbname=pgmanual"), autocommit=True) as conn:
            if args.action == "migrate":
                migrate(conn)
            elif args.action == "evaluate":
                from .evaluate import evaluate
                for result in evaluate(conn, data, args.modes, args.port, answers=args.answers):
                    print(json.dumps(result))
            elif args.action == "index":
                if args.flat and not args.embeddings:
                    parser.error("--flat requires --embeddings")
                from .embedding import Encoder
                counts = []
                build = index(conn, data, args.snapshot, Encoder() if args.embeddings else None,
                              flat=args.flat, progress=lambda page, n: counts.append(n))
                print(f"Build {build} | processed pages {len(counts)} | fresh embeddings {sum(counts)}")
            elif args.action == "coverage":
                for major, patch, build, snapshot in installed(conn):
                    _, manifest = load(data, snapshot)
                    print(f"PostgreSQL {major}.{patch} | build {build} | {snapshot}")
                    print("  " + ", ".join(sorted(manifest["pages"])))
            else:
                started = time.perf_counter()
                from .embedding import Encoder
                versions = installed(conn)
                sides = [(resolve(versions, args.version), args.role)]
                if args.action == "compare":
                    sides.append((resolve(versions, args.other_version), args.other_role))
                if args.mode == "auto":
                    ids = [sel[1] for sel, _ in sides]
                    ready = conn.execute("""SELECT count(*) FROM manual_build WHERE id=ANY(%s)
                                         AND position(':cls:l2:' in pipeline)>0""", (ids,)).fetchone()[0]
                    args.mode = "hybrid" if ready == len(set(ids)) else "keyword"
                encoder = Encoder() if args.mode in {"dense", "hybrid"} else None
                groups = [retrieve(conn, selected, args.question, [role] if role else ROLES, data,
                                   encoder=encoder, mode=args.mode, context=args.action != "search")
                          for selected, role in sides]
                trace = {"question": args.question, "mode": args.mode,
                         "sides": [{"release": s[0], "build": s[1], "snapshot": s[2], "role": role}
                                   for s, role in sides], "candidates": groups,
                         "search_ms": (time.perf_counter() - started) * 1000}
                if args.action != "search":
                    from .answers import LocalGenerator, answer
                    start_answer = time.perf_counter()
                    scopes = [{"release": selected[0], "role": role or "all"} for selected, role in sides]
                    trace.update(answer(args.question, groups, LocalGenerator(args.port, scopes=scopes)))
                    trace["answer_ms"] = (time.perf_counter() - start_answer) * 1000
                trace_id = uuid.uuid4()
                folder = data / "traces"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"{trace_id}.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
                labels = ", ".join(f"PostgreSQL {sel[0]}" + (f" {role}" if role else "") for sel, role in sides)
                print(f"{labels} | trace {trace_id}")
                if args.action == "search":
                    for hit in groups[0]:
                        print(f"\n{hit['text']}\n{hit['citation']}")
                    if not groups[0]:
                        print("No eligible passages.")
                else:
                    print(trace["status"])
                    if trace.get("detail"):
                        print(trace["detail"])
                    for claim in trace["claims"]:
                        print(f"PostgreSQL {claim['release']} ({claim['role']}) | {claim['quote']}\n{claim['citation']}")
                    if trace["status"] == "partial evidence":
                        for part in trace.get("missing_parts", []):
                            print(f"Insufficient evidence for: {part}")
                    for side in trace.get("missing_sides", []):
                        print(f"Insufficient evidence for PostgreSQL {sides[side][0][0]} {sides[side][1] or ''}".rstrip())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
