"""Byte-level BPE tokenizer for MiniLLM v3. Written by v3_builder.ipynb (section 05).

The trained tokenizer lives in v3_data/tokenizer.json:
    {"split": <pre-split regex>, "eof": "<|eof|>", "merges": [[a, b], ...]}
IDs 0-255 are raw bytes, merge i creates ID 256 + i, and the last ID is <|eof|>.
JSON (unlike v2's pickle) is readable, diffable and safe to load from anywhere.
"""
import json, pathlib, re


class Tokenizer:
    def __init__(self, split, eof, merges):
        self.split_pattern, self.eof = split, eof
        self.split = re.compile(split)
        self.merges = {tuple(p): 256 + i for i, p in enumerate(merges)}       # (a, b) -> new ID
        self.vocab = [bytes([i]) for i in range(256)]
        for a, b in merges:
            self.vocab.append(self.vocab[a] + self.vocab[b])
        self.eof_id = len(self.vocab)
        self.vocab.append(eof.encode())
        self._cache = {}

    @classmethod
    def load(cls, path):
        return cls(**json.loads(pathlib.Path(path).read_text()))

    def save(self, path):
        merges = [list(p) for p, _ in sorted(self.merges.items(), key=lambda kv: kv[1])]
        pathlib.Path(path).write_text(json.dumps({"split": self.split_pattern, "eof": self.eof, "merges": merges}))

    def __len__(self):
        return len(self.vocab)

    @property
    def whitespace_ids(self):
        """IDs made only of spaces / newlines. Code repeats these constantly (indentation),
        so the sampler's repetition penalty should leave them alone."""
        return [i for i, b in enumerate(self.vocab[:-1]) if b.isspace()]

    def encode_chunk(self, c):
        """One pre-split chunk -> IDs, replaying merges earliest-learned first (lowest new ID)."""
        if c in self._cache:
            return self._cache[c]
        ids = list(c.encode("utf-8"))
        while len(ids) > 1:
            pair = min(zip(ids, ids[1:]), key=lambda p: self.merges.get(p, 1 << 30))
            new = self.merges.get(pair)
            if new is None:
                break
            out, i = [], 0
            while i < len(ids):
                if i < len(ids) - 1 and (ids[i], ids[i + 1]) == pair:
                    out.append(new); i += 2
                else:
                    out.append(ids[i]); i += 1
            ids = out
        if len(self._cache) > 500_000:                     # bounded, for long-running servers
            self._cache.clear()
        self._cache[c] = ids
        return ids

    def encode(self, text):
        return [i for c in self.split.findall(text) for i in self.encode_chunk(c)]

    def decode(self, ids):
        return b"".join(self.vocab[i] for i in ids).decode("utf-8", errors="replace")


# ── parallel encoding (used once, to encode the corpus) ──────────────────────
# Worker processes import this module, so the functions must live here, not in a notebook cell.
_worker_tok = None

def _init_worker(path):
    global _worker_tok
    _worker_tok = Tokenizer.load(path)

def _encode_doc(text):
    import numpy as np
    return np.array(_worker_tok.encode(text) + [_worker_tok.eof_id], dtype=np.uint16)   # <|eof|> after every file

def encode_many(texts, tok_path, processes=None):
    """Encode a list of files in parallel -> one uint16 array, each file followed by <|eof|>."""
    import multiprocessing as mp, numpy as np
    with mp.get_context("spawn").Pool(processes, initializer=_init_worker, initargs=(str(tok_path),)) as pool:
        return np.concatenate(list(pool.imap(_encode_doc, texts, chunksize=64)))
