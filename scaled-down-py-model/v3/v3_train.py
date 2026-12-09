"""Train MiniLLM v3. Written by v3_builder.ipynb (section 08).

Run from the v3/ folder in a terminal:   caffeinate -i nice -n 19 python v3_train.py
Ctrl+C stops it; the same command resumes from the last checkpoint.

Every setting comes from v3_data/config.json, which the notebook writes in section 01,
so there is no second copy of the config to keep in sync (a v2 gotcha). The step count
is stored in the checkpoint too, so a resume always continues the same cosine schedule."""
import json, math, pathlib, sys, time
import numpy as np, torch, torch.nn.functional as F

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
from v3_model import MiniLLM

DATA, CKPT, FINAL = HERE / "v3_data", HERE / "v3_ckpt.pt", HERE / "v3_model.pt"
conf = json.loads((DATA / "config.json").read_text())
cfg, tr = conf["model"], conf["train"]
BATCH, SEQ, STEPS = tr["batch"], cfg["seq"], tr["steps"]
WARMUP, PEAK_LR, MIN_LR_FRAC = tr["warmup"], tr["peak_lr"], tr["min_lr_frac"]
EVAL_EVERY, SAVE_EVERY = 500, 500

device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
if device == "mps":
    torch.mps.set_per_process_memory_fraction(0.5)       # leave GPU memory for other apps
amp = torch.autocast(device, dtype=torch.bfloat16, enabled=device != "cpu")   # mixed precision (new in v3)

def sync():                                               # device-agnostic (v2's benchmark assumed mps)
    if device == "mps": torch.mps.synchronize()
    elif device == "cuda": torch.cuda.synchronize()

# ── data: memory-mapped token IDs ─────────────────────────────────────────────
train = np.memmap(DATA / "train.bin", dtype=np.uint16, mode="r")
val = np.memmap(DATA / "val.bin", dtype=np.uint16, mode="r")
N_WIN = (len(train) - 1) // SEQ                           # non-overlapping training windows

def train_batch(step):
    """New in v3: a shuffled pass over every window, so each token is seen once per pass
    (v2 drew random windows, which after 1.2 passes still leaves ~30% of the data unseen).
    The order depends only on (pass number, step), so a resumed run picks up exactly where it left off."""
    i = step * BATCH
    order = np.random.default_rng(1000 + i // N_WIN).permutation(N_WIN)
    wins = [order[(i + j) % N_WIN] for j in range(BATCH)]
    x = np.stack([train[w * SEQ: w * SEQ + SEQ + 1] for w in wins]).astype(np.int64)
    x = torch.from_numpy(x).to(device)
    return x[:, :-1], x[:, 1:]                            # target = input shifted by one

def random_batch(data, rng):
    starts = rng.integers(0, len(data) - SEQ - 1, BATCH)
    x = torch.from_numpy(np.stack([data[s: s + SEQ + 1] for s in starts]).astype(np.int64)).to(device)
    return x[:, :-1], x[:, 1:]

# ── model + optimizer ─────────────────────────────────────────────────────────
model = MiniLLM(**cfg).to(device)
decay = [p for p in model.parameters() if p.dim() >= 2]   # weight tables
no_decay = [p for p in model.parameters() if p.dim() < 2] # norm gains: decaying them would fight the norm
opt = torch.optim.AdamW([{"params": decay, "weight_decay": 0.1}, {"params": no_decay, "weight_decay": 0.0}],
                        lr=PEAK_LR, betas=(0.9, 0.95))
step = 0
if CKPT.exists():
    ck = torch.load(CKPT, map_location=device)
    if ck["steps"] != STEPS:
        sys.exit(f"checkpoint was made for a {ck['steps']}-step schedule but config.json says {STEPS}; "
                 f"delete {CKPT.name} to start over")
    model.load_state_dict(ck["model"]); opt.load_state_dict(ck["opt"]); step = ck["step"]
    print(f"resumed from step {step}")

def lr_at(s):                                             # warm-up, then cosine decay to MIN_LR_FRAC
    if s < WARMUP: return PEAK_LR * (s + 1) / WARMUP
    p = min(1.0, (s - WARMUP) / max(1, STEPS - WARMUP))
    return PEAK_LR * (MIN_LR_FRAC + (1 - MIN_LR_FRAC) * 0.5 * (1 + math.cos(math.pi * p)))

def loss_fn(x, y):
    with amp:
        logits = model(x)
    return F.cross_entropy(logits.float().view(-1, cfg["vocab"]), y.reshape(-1))   # loss in fp32

@torch.no_grad()
def estimate(n=20):
    """Average loss over n random batches of training data and n of held-out data: the same
    batches every time, so successive lines are comparable. (Scoring the batches just trained
    on would read low and jump around.) v3_inference.ipynb measures all of val.bin exactly."""
    model.eval()
    trn_rng, va_rng = np.random.default_rng(1), np.random.default_rng(0)
    trn = sum(loss_fn(*random_batch(train, trn_rng)).item() for _ in range(n)) / n
    va = sum(loss_fn(*random_batch(val, va_rng)).item() for _ in range(n)) / n
    model.train()
    return trn, va

log = open(HERE / "v3_train_log.txt", "a")
def say(msg):
    print(msg, flush=True); log.write(msg + "\n"); log.flush()

def save(path, with_opt):
    obj = {"model": model.state_dict(), "cfg": cfg, "step": step, "steps": STEPS}
    if with_opt: obj["opt"] = opt.state_dict()
    tmp = path.with_suffix(".tmp"); torch.save(obj, tmp); tmp.replace(path)   # never a half-written file

tps = BATCH * SEQ
say(f"params {sum(p.numel() for p in model.parameters()):,} | device {device} bf16 | train tokens {len(train):,} | "
    f"{STEPS:,} steps x {tps:,} = {STEPS * tps / 1e6:.0f}M tokens = {STEPS * tps / len(train):.2f} passes")

# ── training loop ─────────────────────────────────────────────────────────────
t_last, s_last = time.time(), step
try:
    while True:
        if step % EVAL_EVERY == 0 or step == STEPS:
            sync(); now = time.time()
            tok_s = (step - s_last) * tps / (now - t_last) if step > s_last else 0
            trn, va = estimate()
            eta = f"{(STEPS - step) * tps / tok_s / 60:.0f} min" if tok_s else "-"
            say(f"step {step:6} | lr {lr_at(step):.5f} | train {trn:.3f} | held-out {va:.3f} | {tok_s:,.0f} tok/s | ETA {eta}")
            t_last, s_last = time.time(), step
        if (step % SAVE_EVERY == 0 and step > 0) or step == STEPS:
            save(CKPT, with_opt=True)                     # for resuming
        if step >= STEPS:
            break
        for g in opt.param_groups:
            g["lr"] = lr_at(step)
        loss = loss_fn(*train_batch(step))
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        step += 1
        if step % 100 == 0 and not math.isfinite(loss.item()):      # check rarely: .item() waits for the GPU
            sys.exit(f"loss is {loss.item()} at step {step}; stopping (the last checkpoint is intact)")
except KeyboardInterrupt:
    say(f"interrupted at step {step}; rerun the same command to resume from the last checkpoint")
    sys.exit(1)

save(FINAL, with_opt=False)                               # weights + config only, for inference
say(f"done: {CKPT.name} (resumable) and {FINAL.name} (weights only)")
