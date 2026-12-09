"""MiniLLM v3: the v2 model with four modern changes, plus a sampler.

Written by v3_builder.ipynb (section 06). Imported by the notebooks, v3_train.py and serve.py.

Changes from v2:
  1. SwiGLU feed-forward instead of GELU (three tables, inner size ~8/3 x width).
  2. Weight tying: the output table IS the embedding table (one copy, used twice).
  3. A KV-cache: each layer keeps the keys and values it has already computed, so
     generating a token costs one position of work instead of the whole context.
  4. RoPE angles computed once and stored, so the cache can start at any position.
     (Mixed precision lives in v3_train.py; the module itself is dtype-agnostic.)
"""
import torch, torch.nn as nn, torch.nn.functional as F


class Rope(nn.Module):
    """Rotary position embedding with the cos / sin tables precomputed for `seq` positions."""
    def __init__(self, head_dim, seq, base=10000):
        super().__init__()
        half = head_dim // 2
        freqs = 1.0 / (base ** (torch.arange(half) / half))           # one rotation speed per field pair
        ang = torch.arange(seq)[:, None] * freqs[None, :]             # (seq, half) angles
        self.register_buffer("cos", ang.cos(), persistent=False)      # buffers follow .to(device),
        self.register_buffer("sin", ang.sin(), persistent=False)      # but are not saved in the checkpoint

    def forward(self, t, pos=0):
        """Rotate t: (batch, head, T, head_dim) as if it started at position `pos`."""
        T, half = t.shape[-2], t.shape[-1] // 2
        cos, sin = self.cos[pos:pos + T].to(t.dtype), self.sin[pos:pos + T].to(t.dtype)
        t1, t2 = t[..., :half], t[..., half:]
        return torch.cat([t1 * cos - t2 * sin, t1 * sin + t2 * cos], dim=-1)


class Block(nn.Module):                                   # one layer: Mix + Refine
    def __init__(self, width, heads, inner, rope):
        super().__init__()
        self.heads, self.rope = heads, rope
        self.norm1, self.norm2 = nn.RMSNorm(width), nn.RMSNorm(width)
        self.Wqkv = nn.Linear(width, 3 * width, bias=False)            # Q, K, V tables fused into one matmul
        self.Wo = nn.Linear(width, width, bias=False)
        self.Gate, self.Up = nn.Linear(width, inner, bias=False), nn.Linear(width, inner, bias=False)
        self.Down = nn.Linear(inner, width, bias=False)

    def forward(self, g, cache=None, pos=0):
        B, T, W = g.shape
        q, k, v = self.Wqkv(self.norm1(g)).split(W, dim=-1)
        sp = lambda t: t.view(B, T, self.heads, W // self.heads).transpose(1, 2)   # split into heads
        q, k, v = self.rope(sp(q), pos), self.rope(sp(k), pos), sp(v)
        if cache is not None:                             # KV-cache: prepend what earlier calls computed
            if cache:
                k, v = torch.cat([cache[0], k], dim=2), torch.cat([cache[1], v], dim=2)
            cache[:] = [k, v]
        # A causal mask is needed only when several new positions attend to each other.
        # One new token (a cached decode step) may attend to every key, so no mask.
        m = F.scaled_dot_product_attention(q, k, v, is_causal=T > 1)
        g = g + self.Wo(m.transpose(1, 2).reshape(B, T, W))           # Mix + residual
        h = self.norm2(g)
        return g + self.Down(F.silu(self.Gate(h)) * self.Up(h))       # SwiGLU Refine + residual


class MiniLLM(nn.Module):
    def __init__(self, vocab, width, layers, heads, inner, seq):
        super().__init__()
        self.seq, self.vocab = seq, vocab
        self.emb = nn.Embedding(vocab, width)                          # Embedding TABLE
        rope = Rope(width // heads, seq)                               # shared by every layer
        self.blocks = nn.ModuleList([Block(width, heads, inner, rope) for _ in range(layers)])
        self.norm = nn.RMSNorm(width)
        self.out = nn.Linear(width, vocab, bias=False)
        self.out.weight = self.emb.weight                              # weight tying: one table, two uses
        self.apply(self._init)
        for b in self.blocks:                                          # GPT-2: shrink the tables that write
            for t in (b.Wo, b.Down):                                   # into the residual stream, so its size
                nn.init.normal_(t.weight, std=0.02 / (2 * layers) ** 0.5)   # doesn't grow with depth

    @staticmethod
    def _init(m):
        if isinstance(m, (nn.Linear, nn.Embedding)):
            nn.init.normal_(m.weight, std=0.02)

    def forward(self, ids, cache=None, pos=0):
        """ids: (batch, T). cache: None, or a list with one [] per layer (filled in place).
        pos: the position of ids[:, 0], i.e. how many tokens the cache already holds."""
        g = self.emb(ids)
        for i, b in enumerate(self.blocks):
            g = b(g, None if cache is None else cache[i], pos)
        return self.out(self.norm(g))                                  # logits: (batch, T, vocab)

    def new_cache(self):
        return [[] for _ in self.blocks]


@torch.no_grad()
def sample(model, ids, max_new=200, temperature=0.8, top_k=40, top_p=1.0,
           rep_penalty=1.0, rep_window=256, no_penalty=(), eof_id=None,
           stop=None, use_cache=True, generator=None):
    """Generate up to max_new token IDs after the prompt `ids` (a list of ints).

    temperature  0 = greedy; lower = safer, higher = wilder
    top_k        keep only the k most likely tokens (0 = keep all)
    top_p        nucleus sampling: keep the smallest set of tokens whose probabilities sum to p
    rep_penalty  > 1 makes tokens seen in the last rep_window tokens less likely (CTRL-style);
                 IDs in no_penalty (e.g. whitespace tokens) are exempt
    eof_id       stop when the model ends the file
    stop         optional function(list_of_new_ids) -> bool, checked after every token
    Returns (new_ids, reason) with reason in {"eof", "stop", "max_new"}."""
    model.eval()
    dev = next(model.parameters()).device
    exempt = torch.tensor(sorted(no_penalty), dtype=torch.long)
    seq_all, new, cache, pos = list(ids), [], None, 0
    for _ in range(max_new):
        if use_cache and cache is not None and pos <= model.seq:      # decode: feed only the last token
            logits = model(torch.tensor([[seq_all[-1]]], device=dev), cache, pos - 1)
        else:                                                          # prefill (or the window is full:
            ctx = seq_all[-(model.seq // 2 if cache is not None else model.seq):]   # restart from its last half)
            cache = model.new_cache() if use_cache else None
            x = torch.tensor([ctx], device=dev)
            logits = model(x, cache, 0) if use_cache else model(x)    # model(x) alone also works for v2
            pos = len(ctx)
        # The filters below are many tiny operations on 4,096 numbers: one copy to the CPU
        # is faster than launching each of them as a GPU kernel
        logits = logits[0, -1].float().cpu()
        if rep_penalty != 1.0:
            seen = torch.tensor(sorted(set(seq_all[-rep_window:])), dtype=torch.long)
            if len(exempt):
                seen = seen[~torch.isin(seen, exempt)]
            l = logits[seen]
            logits[seen] = torch.where(l > 0, l / rep_penalty, l * rep_penalty)
        if temperature == 0:
            nxt = int(logits.argmax())
        else:
            logits = logits / temperature
            if top_k:
                kth = torch.topk(logits, min(top_k, logits.numel())).values[-1]
                logits[logits < kth] = -float("inf")
            if top_p < 1.0:
                srt, idx = logits.sort(descending=True)
                cum = srt.softmax(-1).cumsum(-1)
                drop = cum - srt.softmax(-1) > top_p                  # tokens entirely past the p mass
                logits[idx[drop]] = -float("inf")
            nxt = int(torch.multinomial(logits.softmax(-1), 1, generator=generator))
        seq_all.append(nxt); new.append(nxt); pos += 1
        if eof_id is not None and nxt == eof_id:
            return new, "eof"
        if stop is not None and stop(new):
            return new, "stop"
    return new, "max_new"
