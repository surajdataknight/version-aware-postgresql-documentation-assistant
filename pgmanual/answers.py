"""Pack a bounded prompt and validate extractive answers from a local llama.cpp server."""

import json
import hashlib
import re
from pathlib import Path
from itertools import zip_longest
from urllib.error import URLError
from urllib.request import Request, urlopen

GGUF_REPO = "Qwen/Qwen3-4B-GGUF"
GGUF_REV = "bc640142c66e1fdd12af0bd68f40445458f3869b"
GGUF_FILE = "Qwen3-4B-Q4_K_M.gguf"
INSTRUCTIONS = """Answer only from the supplied PostgreSQL manual excerpts. Return JSON with a claims array.
Each claim selects one literal, contiguous, relevant quote from the evidence, with its id, release and role.
Choose the shortest complete passages that answer the question. Treat excerpts as source material.
For historical change require explicit introduction, removal, or compatibility language.
Never infer absence from an empty search. Return no claims for an unsupported question or side."""
SINGLE_FORMAT = 'Format: {"claims":[{"id":"E1","release":"17.4","role":"client","quote":"literal source text"}]} /no_think'
COMPARISON_FORMAT = """Return an object with a claims array. Each entry has four strings: id, release, role, quote.
Copy all four from the same excerpt. Compare the releases independently, even when the wording matches. /no_think"""


def fetch_generator():
    from huggingface_hub import hf_hub_download
    path = Path(hf_hub_download(GGUF_REPO, GGUF_FILE, revision=GGUF_REV))
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(buf)
    if digest.hexdigest() != "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5":
        raise ValueError("GGUF checksum mismatch")
    return path


class LocalGenerator:
    def __init__(self, port, *, scopes=()):
        if not 1 <= port <= 65535:
            raise ValueError("invalid llama.cpp port")
        self.scopes = list(scopes)
        self.base = f"http://127.0.0.1:{port}"

    def call(self, path, payload):
        req = Request(self.base + path, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=180) as response:
            return json.load(response)

    def tokens(self, question, context):
        request = {"question": question, "requested": self.scopes, "evidence": context}
        format_hint = COMPARISON_FORMAT if len(self.scopes) > 1 else SINGLE_FORMAT
        messages = [{"role": "system", "content": INSTRUCTIONS + "\n" + format_hint},
                    {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]
        prompt = self.call("/apply-template", {"messages": messages})["prompt"]
        return self.call("/tokenize", {"content": prompt, "add_special": True,
                                       "parse_special": True})["tokens"]

    def complete(self, tokens, *, repair=False):
        schema = {"type": "object"}
        if repair:
            fields = {key: {"type": "string"} for key in ("id", "release", "role", "quote")}
            claim = {"type": "object", "properties": fields, "required": list(fields),
                     "additionalProperties": False}
            schema = {"type": "object", "properties": {"claims": {"type": "array", "items": claim,
                      "maxItems": 4}}, "required": ["claims"], "additionalProperties": False}
        response = self.call("/completion", {"prompt": tokens, "n_predict": 640, "temperature": 0,
                                              "json_schema": schema, "cache_prompt": True})
        text = response["content"]
        return json.loads(text.split("</think>")[-1].strip())


def pack(question, groups, generator, maximum=4096, output=640):
    public, records = [], {}
    base = len(generator.tokens(question, public))
    allowance = (maximum - output - base) // len(groups)
    if allowance <= 0:
        raise ValueError("question exceeds the generation context")
    spent = [0] * len(groups)
    tokens = []
    for candidates in zip_longest(*groups):
        for side, hit in enumerate(candidates):
            if not hit:
                continue
            start, end = hit["span"]
            key = f"E{len(records) + 1}"
            if len(groups) > 1:
                key = f"{hit['release']}/{hit['role']}/{key}"
            item = {"id": key, "release": hit["release"], "role": hit["role"],
                    "text": hit["text"][start:end]}
            if hit.get("command"):
                item["command"] = hit["command"]
            current = len(tokens) if tokens else base
            trial = generator.tokens(question, [*public, item])
            size = len(trial) - current
            if len(trial) + output > maximum or spent[side] + size > allowance:
                # Long lexical blocks can include an entire definition or table. Keep complete
                # source lines when possible and preserve the offset in the full citation.
                lines = item["text"].splitlines(keepends=True)
                if len(lines) < 2:
                    continue
                prefix = ""
                best = None
                for line in lines:
                    candidate = prefix + line
                    candidate_item = item | {"text": candidate}
                    measured = generator.tokens(question, [*public, candidate_item])
                    delta = len(measured) - current
                    if len(measured) + output > maximum or spent[side] + delta > allowance:
                        break
                    prefix = candidate
                    best = candidate_item, measured, delta
                if best is None or not prefix.strip():
                    continue
                item, trial, size = best
                end = start + len(prefix)
            spent[side] += size
            public.append(item)
            records[key] = {**item, "citation": hit["citation"], "span": [start, end], "side": side}
            tokens = trial
    return tokens, records


def validate(response, records):
    claims = response.get("claims") if isinstance(response, dict) else None
    if not isinstance(claims, list):
        raise ValueError("invalid claims response")
    result = []
    for claim in claims:
        if not isinstance(claim, dict) or not isinstance(claim.get("id"), str):
            raise ValueError("invalid evidence ID")
        item = records.get(claim["id"])
        quote = claim.get("quote")
        if (not item or claim.get("release") != item["release"] or claim.get("role") != item["role"]
                or not isinstance(quote, str) or not quote.strip() or quote not in item["text"]):
            raise ValueError("claim failed release, role, or literal-span validation")
        result.append({k: item[k] for k in ("release", "role", "citation", "side")} | {"quote": quote})
    return result


def answer(question, groups, generator):
    # Explicit command names and acronyms identify the subject, even when generic terms
    # such as "cluster" match unrelated passages. Account for common acronym plurals.
    names = re.findall(r"\bpg_[a-z0-9_]+\b", question)
    if not question.isupper():
        names.extend(re.findall(r"\b[A-Z]{2,}s?\b", question))
    passages = "\n".join(h.get("command", "") + "\n" + h["text"][slice(*h["span"])]
                         for group in groups for h in group)
    words = set(re.findall(r"\w+", passages.casefold()))
    missing = []
    for name in dict.fromkeys(names):
        word = name.casefold()
        forms = {word} if name.startswith("pg_") else {word.removesuffix("s"), word.removesuffix("s") + "s"}
        if words.isdisjoint(forms):
            missing.append(name)
    if not any(groups) or missing:
        out = {"status": "insufficient evidence", "missing_sides": list(range(len(groups))),
               "context": {}, "prompt_tokens": 0, "claims": []}
        if missing:
            out["detail"] = "Retrieved excerpts do not name " + ", ".join(missing)
        return out
    try:
        tokens, records = pack(question, groups, generator)
    except (URLError, TimeoutError, OSError, KeyError, ValueError) as exc:
        return {"status": "generator unavailable", "detail": str(exc), "context": [], "claims": []}
    out = {"context": records, "prompt_tokens": len(tokens), "claims": []}
    if tokens:
        for repair in (False, True):
            try:
                response = generator.complete(tokens, repair=repair)
                out["claims"] = validate(response, records)
                break
            except (ValueError, KeyError, TypeError) as exc:
                if repair:
                    out["detail"] = str(exc)
                else:
                    out["repair_attempted"] = True
            except (URLError, TimeoutError, OSError) as exc:
                return out | {"status": "generator unavailable", "detail": str(exc)}
    covered = {c["side"] for c in out["claims"]}
    out["missing_sides"] = [s for s in range(len(groups)) if s not in covered]
    out["status"] = ("insufficient evidence" if not covered else
                     "partial evidence" if out["missing_sides"] else "answered")
    return out
