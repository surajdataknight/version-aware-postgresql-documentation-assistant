import json

from .embedding import cache_key, chunks


def _flat_spans(blocks, encoder):
    page_text = "\n\n".join(block["text"] for block in blocks)
    page_block = {"text": page_text, "headings": [], "kind": "page"}
    first = 0
    offset = 0
    for window in chunks(page_block, encoder.tokenizer, encoder.max_tokens, flat=True):
        while first < len(blocks) and offset + len(blocks[first]["text"]) <= window.start:
            offset += len(blocks[first]["text"]) + 2
            first += 1
        pos = offset
        for i in range(first, len(blocks)):
            if pos >= window.end:
                break
            size = len(blocks[i]["text"])
            start = max(0, window.start - pos)
            end = min(size, window.end - pos)
            if end > start:
                yield i + 1, start, end, window.serialized
            pos += size + 2


def index_spans(conn, build, page, blocks, encoder, *, flat=False):
    rows = []
    unique = {}
    spans = (_flat_spans(blocks, encoder) if flat else
             ((n, chunk.start, chunk.end, chunk.serialized)
              for n, block in enumerate(blocks, 1)
              for chunk in chunks(block, encoder.tokenizer, encoder.max_tokens)))
    for ordinal, start, end, serialized in spans:
        key = cache_key(encoder.fingerprint, serialized)
        unique[key] = serialized
        rows.append((build, page, ordinal, start, end, key))
    known = conn.execute("SELECT key FROM manual_embedding WHERE key=ANY(%s)",
                         (list(unique),)).fetchall()
    for key, in known:
        del unique[key]
    keys = list(unique)
    with conn.cursor() as cur:
        for i in range(0, len(keys), 8):
            batch = keys[i:i+8]
            texts = [unique[k] for k in batch]
            vectors = encoder.encode(texts)
            cur.executemany("""INSERT INTO manual_embedding VALUES (%s,%s,%s,%s::vector)
                            ON CONFLICT DO NOTHING""",
                            [(k, encoder.fingerprint, txt, json.dumps(v))
                             for k, txt, v in zip(batch, texts, vectors, strict=True)])
        cur.executemany("INSERT INTO manual_span VALUES (%s,%s,%s,%s,%s,%s)", rows)
    return len(keys)


def candidates(conn, build, roles, vector, limit):
    return conn.execute("""
        SELECT s.page,s.ordinal,s.start_char,s.end_char
        FROM manual_span s JOIN manual_embedding m ON m.key=s.embedding_key
        JOIN manual_evidence e USING (build_id,page,ordinal)
        WHERE s.build_id=%s AND e.role=ANY(%s)
        ORDER BY m.embedding <=> %s::vector,s.page,s.ordinal,s.start_char LIMIT %s""",
        (build, list(roles), json.dumps(vector), limit)).fetchall()
