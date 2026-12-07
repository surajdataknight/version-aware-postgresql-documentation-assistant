"""Build and search a release-scoped PostgreSQL index."""

import re
from pathlib import Path

from psycopg.types.json import Jsonb

from .snapshot import citation, load, page_blocks, verify

PIPELINE = "docbook-lexical-v1"
MIGRATIONS = Path(__file__).resolve().parents[1] / "sql"
ROLES = ("client", "server", "release")
FLAGS = re.compile(r"(?<![\w-])--?[a-zA-Z][\w-]*")
WORDS = re.compile(r"\b[A-Za-z][\w]*\b")


def migrate(conn):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(49162581)")
        conn.execute("CREATE TABLE IF NOT EXISTS manual_migration (name text PRIMARY KEY)")
        applied = {r[0] for r in conn.execute("SELECT name FROM manual_migration")}
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name not in applied:
                conn.execute(file.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO manual_migration VALUES (%s)", (file.name,))


def page_role(page):
    if page.startswith("app-") or page == "pgarchivecleanup.html":
        return "client"
    return "release" if page.startswith("release-") else "server"


def _page(conn, build, page, blocks):
    rows = []
    refs = []
    role = page_role(page)
    for n, block in enumerate(blocks, 1):
        headings = block["headings"]
        rows.append((build, page, n, role, block["command"], block["aliases"],
                     headings, block["text"], " ".join(headings), block["text"]))
        refs.extend((build, page, n, link) for link in set(block["links"]))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO manual_evidence VALUES
            (%s,%s,%s,%s,%s,%s,%s,%s,
             setweight(to_tsvector('english', %s), 'B') ||
             setweight(to_tsvector('english', %s), 'A'))""", rows)
        cur.executemany("INSERT INTO manual_xref VALUES (%s,%s,%s,%s)", refs)


def index(conn, data, snapshot, encoder=None, *, flat=False, progress=None):
    verify(data, snapshot)
    folder, manifest = load(data, snapshot)
    major, patch = map(int, manifest["release"].split("."))
    pipeline = PIPELINE if encoder is None else f"{PIPELINE}:{encoder.fingerprint}:flat={flat}"
    conn.execute("SELECT pg_advisory_lock(49162582,%s)", (major,))
    try:
        with conn.transaction():
            conn.execute("""INSERT INTO manual_snapshot VALUES (%s,%s,%s,%s)
                            ON CONFLICT DO NOTHING""", (snapshot, major, patch, Jsonb(manifest)))
            conn.execute("""INSERT INTO manual_build(snapshot_id,pipeline) VALUES (%s,%s)
                            ON CONFLICT DO NOTHING""", (snapshot, pipeline))
            build = conn.execute("SELECT id FROM manual_build WHERE snapshot_id=%s AND pipeline=%s",
                                 (snapshot, pipeline)).fetchone()[0]
            conn.execute("INSERT INTO manual_import (build_id,status) VALUES (%s,'staging') ON CONFLICT DO NOTHING", (build,))
        done = dict(conn.execute("SELECT page,html_sha256 FROM manual_build_page WHERE build_id=%s", (build,)))
        for page, info in manifest["pages"].items():
            if done.get(page) == info["html_sha256"]:
                continue
            with conn.transaction():
                blocks = page_blocks(folder, manifest, page)
                _page(conn, build, page, blocks)
                fresh = 0
                if encoder is not None:
                    from .dense import index_spans
                    fresh = index_spans(conn, build, page, blocks, encoder, flat=flat)
                conn.execute("INSERT INTO manual_build_page VALUES (%s,%s,%s)",
                             (build, page, info["html_sha256"]))
            if progress:
                progress(page, fresh)
        with conn.transaction():
            expected = sum(p["count"] for p in manifest["pages"].values())
            count = conn.execute("SELECT count(*) FROM manual_evidence WHERE build_id=%s", (build,)).fetchone()[0]
            if count != expected:
                raise ValueError("incomplete build coverage")
            if encoder is not None:
                covered = conn.execute("""SELECT count(DISTINCT (page,ordinal)) FROM manual_span
                                         WHERE build_id=%s""", (build,)).fetchone()[0]
                if covered != expected:
                    raise ValueError("incomplete vector coverage")
            conn.execute("""INSERT INTO manual_active VALUES (%s,%s,%s)
                            ON CONFLICT (major, patch) DO UPDATE SET build_id=excluded.build_id""",
                         (major, patch, build))
            conn.execute("UPDATE manual_import SET status='published',updated_at=now() WHERE build_id=%s", (build,))
        return build
    finally:
        conn.execute("SELECT pg_advisory_unlock(49162582,%s)", (major,))


def installed(conn):
    return conn.execute("""SELECT a.major,a.patch,b.id,b.snapshot_id
                           FROM manual_active a JOIN manual_build b ON b.id=a.build_id
                           ORDER BY a.major,a.patch DESC""").fetchall()


def resolve(versions, version):
    if re.fullmatch(r"\d+(?:\.\d+)?", version):
        for major, patch, build, snapshot in versions:
            label = f"{major}.{patch}"
            if version in (str(major), label):
                return label, build, snapshot
    raise ValueError(f"release {version!r} unavailable; installed: " +
                     (", ".join(f"{a}.{b}" for a, b, _, _ in versions) or "none"))


def search(conn, selected, question, roles=ROLES, limit=5, *, encoder=None, mode="keyword"):
    label, build, snapshot = selected
    words = WORDS.findall(question)
    flags = FLAGS.findall(question)
    commands = [word for word in words if word.startswith("pg_")]
    flag_lookup = bool(commands and flags and WORDS.findall(FLAGS.sub(" ", question)) == commands)
    tokens = flags if commands and flags else list(dict.fromkeys([*flags, *words]))
    # A short flag can mean something different on every command.
    if not commands:
        tokens = [token for token in tokens if not token.startswith("-")]
    exact = conn.execute("""
        SELECT page,ordinal FROM manual_evidence
        WHERE build_id=%s AND role=ANY(%s) AND aliases && %s::text[]
          AND (cardinality(%s::text[])=0 OR command=ANY(%s))
        ORDER BY page,ordinal LIMIT %s""",
        (build, list(roles), tokens, commands, commands, limit * 4)).fetchall()
    if flag_lookup and not exact:
        return []
    lexical = conn.execute("""
        WITH q AS (SELECT to_tsquery('english', string_agg(quote_literal(t), ' | ')) AS ts
                   FROM unnest(tsvector_to_array(to_tsvector('english', %s))) AS t)
        SELECT page,ordinal FROM manual_evidence,q
        WHERE build_id=%s AND role=ANY(%s) AND fts @@ ts
        ORDER BY (command=ANY(%s)) DESC,ts_rank_cd(fts,ts) DESC,page,ordinal LIMIT %s""",
        (question, build, list(roles), commands, limit * 4)).fetchall()
    routes = {} if mode == "dense" else {"exact": exact, "fts": lexical}
    spans = {}
    if mode in {"hybrid", "dense"}:
        from .dense import candidates
        pipeline = conn.execute("SELECT pipeline FROM manual_build WHERE id=%s", (build,)).fetchone()[0]
        if encoder is None or encoder.fingerprint not in pipeline:
            raise ValueError("index this snapshot with the selected embedding model first")
        for page, ordinal, start, end in candidates(conn, build, list(roles), encoder.query(question), limit * 4):
            spans.setdefault((page, ordinal), (start, end))
        routes["dense"] = list(spans)
    hits = {}
    eligible = set(exact) if flag_lookup else None
    for route, results in routes.items():
        for rank, key in enumerate(results, 1):
            if eligible is not None and key not in eligible:
                continue
            hits.setdefault(key, {})[route] = rank
    def rank_key(key):
        routes = hits[key]
        # Keep a named command option ahead of passages that merely agree across text and vector search.
        named_option = bool(commands and flags and "exact" in routes)
        fusion = sum(1 / (60 + rank) for rank in routes.values())
        return (not named_option, -fusion, key)
    result = []
    for page, n in sorted(hits, key=rank_key)[:limit]:
        role, body, command = conn.execute("""SELECT role,body,command FROM manual_evidence
                                    WHERE build_id=%s AND page=%s AND ordinal=%s""",
                                  (build, page, n)).fetchone()
        span = (0, len(body)) if "exact" in hits[page, n] else spans.get((page, n), (0, len(body)))
        result.append({"release": label, "role": role, "command": command, "routes": hits[page, n], "text": body,
                       "span": span, "citation": citation(snapshot, page, n)})
    return result


def expand(conn, selected, hits, roles, data, limit=2):
    """Follow the first passages' explicit local references inside the bound build."""
    from urllib.parse import urldefrag
    label, build, snapshot = selected
    folder, manifest = load(data, snapshot)
    seen = {h["citation"] for h in hits}
    extra = []
    for hit in hits[:3]:
        name, block_id = hit["citation"].rsplit("/", 1)[1].split("#b")
        block = page_blocks(folder, manifest, name)[int(block_id) - 1]
        for target in block["links"]:
            page, anchor = urldefrag(target)
            page = page or name
            if page not in manifest["pages"]:
                continue
            for n, linked in enumerate(page_blocks(folder, manifest, page), 1):
                if anchor and anchor not in linked.get("anchors", [linked["anchor"]]):
                    continue
                loc = citation(snapshot, page, n)
                if loc in seen:
                    continue
                row = conn.execute("""SELECT role FROM manual_evidence WHERE build_id=%s
                                   AND page=%s AND ordinal=%s AND role=ANY(%s)""",
                                   (build, page, n, list(roles))).fetchone()
                if row:
                    seen.add(loc)
                    extra.append({"release": label, "role": row[0], "command": linked["command"], "text": linked["text"],
                                  "span": (0, len(linked["text"])), "citation": loc,
                                  "routes": {"xref": hit["citation"]}})
                break
            if len(extra) == limit:
                return extra
    return extra


def retrieve(conn, selected, question, roles, data, *, encoder=None, mode="keyword", context=False):
    hits = search(conn, selected, question, roles, encoder=encoder, mode=mode)
    if not context:
        return hits
    extra = expand(conn, selected, hits, roles, data)
    intents = [("release", r"\b(introduc\w*|remov\w*|added|changed|first release|since)\b"),
               ("server", r"\b(server|summaries|summarization|compatib\w*)\b")]
    for role, pattern in intents:
        if role in roles and len(roles) > 1 and re.search(pattern, question, re.I):
            extra.extend(search(conn, selected, question, [role], limit=2, encoder=encoder, mode=mode))
    seen = set()
    result = []
    for hit in hits[:2] + extra + hits[2:]:
        if hit["citation"] not in seen:
            seen.add(hit["citation"])
            result.append(hit)
    return result
