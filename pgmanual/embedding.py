"""Pinned, CPU-only BGE encoding and source-span chunking."""

from bisect import bisect_right
import hashlib
import json
from dataclasses import dataclass

BGE = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
FILES = ["config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
         "special_tokens_map.json", "vocab.txt"]


def model_directory(download=False):
    from huggingface_hub import snapshot_download
    from pathlib import Path
    path = Path(snapshot_download(BGE, revision=REVISION, allow_patterns=FILES, local_files_only=not download))
    if not all((path / name).is_file() for name in FILES):
        raise ValueError("incomplete local embedding model; run download-models embedding")
    return path


class Encoder:
    def __init__(self):
        import torch
        import transformers
        from transformers import AutoModel, AutoTokenizer
        path = model_directory()
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, use_fast=True)
        self.model = AutoModel.from_pretrained(path, local_files_only=True, use_safetensors=True).cpu().eval()
        self.max_tokens = min(self.tokenizer.model_max_length, self.model.config.max_position_embeddings)
        self.fingerprint = f"{BGE}@{REVISION}:cls:l2:float32:v1:transformers-{transformers.__version__}:torch-{torch.__version__}"

    def encode(self, texts):
        import torch
        inputs = self.tokenizer(texts, padding=True, return_tensors="pt", truncation=False)
        if inputs.input_ids.shape[1] > self.max_tokens:
            raise ValueError("embedding input exceeds pinned model budget")
        with torch.inference_mode():
            hidden = self.model(**inputs).last_hidden_state[:, 0]
            return torch.nn.functional.normalize(hidden, dim=1).tolist()

    def query(self, text):
        return self.encode([QUERY_PREFIX + text])[0]


@dataclass(frozen=True)
class Chunk:
    start: int
    end: int
    serialized: str


def chunks(block, tokenizer, limit, *, flat=False):
    body = block["text"]
    header = "" if flat else " > ".join(dict.fromkeys(block["headings"])) + "\n"
    if block["kind"] == "definition" and not flat:
        header += " ".join(block["aliases"]) + "\n"
    if block["kind"] == "table" and not flat:
        header += body.partition("\n")[0] + "\n"
    if block["kind"] in {"warning", "important", "caution", "note"} and not flat:
        header += block["kind"].title() + "\n"

    def fits(text):
        return len(tokenizer(header + text, add_special_tokens=True, truncation=False, verbose=False)["input_ids"]) <= limit

    if not fits("x"):
        raise ValueError("section heading exceeds embedding budget")
    offsets = tokenizer(body, add_special_tokens=False, return_offsets_mapping=True,
                        truncation=False, verbose=False)["offset_mapping"]
    ends = [end for _, end in offsets]
    start = 0
    while start < len(body):
        n = min(len(ends), bisect_right(ends, start) + limit)
        end = len(body) if n == len(ends) else ends[n - 1]
        while not fits(body[start:end]) and n > 0:
            n -= 1
            end = ends[n - 1] if n else start
        if end <= start:
            raise ValueError("cannot fit a source token under the heading")
        if not flat and end < len(body):
            boundary = body.rfind("\n", start + (end - start) // 2, end)
            if boundary >= 0 and fits(body[start:boundary + 1]):
                end = boundary + 1
        yield Chunk(start, end, header + body[start:end])
        start = end


def cache_key(model, serialized):
    return hashlib.sha256(json.dumps([model, serialized], ensure_ascii=False).encode()).hexdigest()
