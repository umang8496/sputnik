<!-- markdownlint-disable MD033 -->
<!-- markdownlint-disable MD036 -->
<!-- markdownlint-disable MD040 -->
<!-- markdownlint-disable MD060 -->

# v3: enough data, modern architecture

A 15.7 M-parameter model trained on its full data budget: the Python standard library and venv packages plus the source code of 1,250 PyPI projects, 1.1 GB in all.  
It adds the pieces current LLMs use (SwiGLU, weight tying, a KV-cache, bf16 training), an evaluation notebook that scores it against v2 on code neither model has seen, and a server built on its modules.  
The builder covers what changes with enough data and a modern architecture; it assumes [v2](../v2/README.md) for the training mechanics.

Part of the [Scaled-Down Python Model](../README.md) project.

## At a glance

|                    | v2                                           | v3                                                          |
| ------------------ | -------------------------------------------- | ----------------------------------------------------------- |
| Data               | stdlib + venv packages: 19,265 files, 233 MB | + 1,250 PyPI projects: 125,551 files, **1,132 MB**          |
| Held-out split     | Random 10% of whole files                    | 91 whole **projects**, unseen by v2 and v3 (3%)             |
| Tokenizer          | 2,048 tokens, 3.03 chars/token, pickle       | **4,096** tokens, **3.51** chars/token, **JSON** + a module |
| Model              | 6 layers × 384, GELU, separate output table  | **8** layers × 384, **SwiGLU**, **tied** output table       |
| Parameters         | 12.2 M                                       | **15.7 M**                                                  |
| Training tokens    | 82 M (1.2 passes over 69 M), 28% of budget   | **319 M** (1.02 passes over 313 M), 100% of budget          |
| Precision          | fp32                                         | **bf16** mixed precision                                    |
| Training time      | ~1 h 40 min                                  | 6 h 50 min                                                  |
| Config             | copied by hand into the script               | one `config.json`, read by the script                       |
| Generation         | full recompute per token, 115 tokens/s       | **KV-cache**, 530 tokens/s                                  |
| Sampler            | top-k                                        | top-k, **top-p**, **repetition penalty**                    |
| Bits per character | 0.918                                        | **0.697** (24% fewer), both on the 91 unseen projects       |

## Files

```text
v3/
  v3_builder.ipynb          data, tokenizer, model, training setup, training run (9 sections)
  v3_inference.ipynb        exact evaluation against v2, curves, KV-cache, sampling, ast.parse (7 sections)
  v3_fetch.py               downloads PyPI source archives (written by the notebook)
  v3_packages.txt           pinned download list: project, version, file, URL
  v3_model.py               MiniLLM (SwiGLU, tied weights, KV-cache) + sample() (written by the notebook)
  v3_tokenizer.py           Tokenizer class + parallel encoding (written by the notebook)
  v3_train.py               resumable training script, reads v3_data/config.json (written by the notebook)
  serve.py                  HTTP server: POST /generate, with KV-cache, top-p, repetition penalty
  v3_train_log.txt          log of the training run
  v3_ckpt.pt                checkpoint with optimizer state, for resuming (~189 MB)
  v3_model.pt               weights + config only, for inference (~63 MB)
  loss_curves.svg           v2 and v3 training curves (written by v3_inference.ipynb)
  v3_data/
    config.json             model + training settings
    tokenizer.json          BPE merges, split regex, EOF marker
    train.bin, val.bin      token IDs as uint16 (~627 MB + ~20 MB)
    heldout_projects.txt    the 91 held-out projects
  v3_raw/                   downloaded archives (~1.2 GB, git-ignored)
```

`v3_inference.ipynb` also loads `../v2/` (`v2_model.py`, `v2_ckpt.pt`, `v2_data/tokenizer.pkl`) for its comparisons.

## Quick start

Requires Python 3.14, PyTorch (developed on 2.15), NumPy, and network access for the download. It runs on `mps`, `cuda` or the CPU.

```bash
cd sputnik/scaled-down-py-model/v3
source ../../../venv-3.14/bin/activate

# 1. download the source archives (~5 min, 1.2 GB into v3_raw/):
python v3_fetch.py --pinned                       # the same files as this run; drop --pinned for today's top projects
# 2. run v3_builder.ipynb sections 1-8
#    -> writes v3_data/ (config, tokenizer, train.bin, val.bin) and the .py modules
# 3. train in a terminal (Ctrl+C to stop; the same command resumes):
caffeinate -i nice -n 19 python v3_train.py       # 19,500 steps, ~7 h
# 4. evaluate: run v3_inference.ipynb
# 5. serve:
python serve.py                                   # http://127.0.0.1:8000
```

Run the notebooks with this folder as the working directory, since they read and write files here.

## The notebooks

**`v3_builder.ipynb`** builds the data, the tokenizer, the model and the training script, and records the training run.

| #   | Section                                                                      | #   | Section                                                      |
| --- | ---------------------------------------------------------------------------- | --- | ------------------------------------------------------------ |
| 1   | Sizing from the compute budget: measured speed + the 20× rule, `config.json` | 6   | The model module: SwiGLU, weight tying, KV-cache, `sample()` |
| 2   | Downloading source archives of the top PyPI projects                         | 7   | Smoke test: KV-cache exactness, fp32 vs bf16 speed           |
| 3   | Cleaning (skips vendored copies) + project-level held-out split              | 8   | Writing the resumable `v3_train.py`                          |
| 4   | A 4,096-token BPE                                                            | 9   | The training run (terminal log)                              |
| 5   | `v3_tokenizer.py`, `tokenizer.json`, parallel encoding                       |     |                                                              |

**`v3_inference.ipynb`** loads `v3_model.pt` beside v2's checkpoint and measures both. Nothing in it trains or writes to `v3_data/`.

| #   | Section          | Question                                                            |
| --- | ---------------- | ------------------------------------------------------------------- |
| 1   | Loading          | Can the model be rebuilt from the modules and the checkpoint alone? |
| 2   | Exact evaluation | How good is v3 against v2, measured over every held-out character?  |
| 3   | Training curves  | How did the two runs progress?                                      |
| 4   | KV-cache         | How much faster is generation with it?                              |
| 5   | Sampling         | Do top-p and a repetition penalty stop the repetition loops?        |
| 6   | Parsing          | How often is a generated function valid Python?                     |
| 7   | Your prompt      | A "try your own prompt" cell with the recommended settings          |

## Results

| Model (91 unseen projects, 34.1 M characters) | Loss      | Perplexity | Bits / char |
| --------------------------------------------- | --------- | ---------- | ----------- |
| v2 (step 10,000)                              | 1.921     | 6.83       | 0.918       |
| **v3 (step 19,500)**                          | **1.692** | **5.43**   | **0.697**   |

Measured exactly over every held-out token in `v3_inference.ipynb`, with both models reading the same characters.  
v3 needs **24% fewer bits per character** than v2 on code neither model has seen. The losses per token differ less because v3's tokens are 16% longer.  
The 20-batch estimate in the training log (1.680) was close to the exact figure.

![v2 and v3 training curves](loss_curves.svg)

The lines are the held-out estimates from each training log; the dots are the exact scores on the unseen projects.  
v2's line sits below v3's because its log scored random files from its own packages, an easier test: on unseen code v2 lands at 0.918.

The run took 6 h 50 min, about 2 hours longer than the benchmark predicted: it averaged about 13,000 tokens/s against 19,450, because it shared the GPU with everyday use.

**Generation and sampling** (from `v3_inference.ipynb`, sections 4–6):

| Sampler                               | Repeated lines | Functions that parse |
| ------------------------------------- | -------------- | -------------------- |
| v2, top-k 40                          | 19.3%          | 63%                  |
| v3, top-k 40 (v2's sampler)           | 17.9%          | 87%                  |
| v3, top-p 0.95                        | 22.5%          | 86%                  |
| v3, top-p 0.95 + penalty 1.05         | 15.8%          | 83%                  |
| **v3, top-p 0.95 + penalty 1.1**      | **8.8%**       | **75%**              |
| v3, top-p 0.95 + penalty 1.3          | 1.4%           | 64%                  |
| v3, penalty 1.3, whitespace penalised | 0.8%           | 43%                  |
| *Real held-out code*                  | *3.8%*         |                      |

- **The KV-cache makes generation 4.6× faster** (530 against 115 tokens/s), with identical output.
- **The repetition penalty fixes the loops, at a price.** Valid code has to repeat brackets, `return` and argument names, so a stronger penalty lowers the parse rate. Penalty 1.1 halves the repeated lines for 11 points of parse rate, and is `serve.py`'s default.
- **Whitespace must be exempt.** Penalising indentation tokens drops the parse rate to 43%.
- **Parsing isn't correctness.** `ast.parse` checks syntax only. The functions have the right shape but ignore what their names ask for: in one sample, `fibonacci(n)` checks `len(sys.argv)`.

Repeated lines: the share of lines (8+ characters) that repeat an earlier line of the same 400-token sample, over 8 openings × 5 seeds.  
Parse rate: 20 function signatures × 5 seeds, stopped at the end of the function or after 256 tokens.

A sample with the default settings (prompt `def encode_url(path: str) -> str:`):

```python
def encode_url(path: str) -> str:
    """
    Encode an expiring port from the given path.
    """
    for part in path.split("/"):
        if part.end():
            continue
        if len(part) > 1:
            raise ValueError(
                f"Expected start with prefix {part!r} in binary mode to "
                f"parsing a binary file; got: {part!r}"
            )

    return "".join(part)
```

It parses, has a docstring, a loop with a guard and a multi-line f-string error, and it's still nonsense: `str` has no `end()` method, and the function just returns the last path segment.

## HTTP API (`serve.py`)

Uses the standard library plus PyTorch, loads `v3_model.pt` and `v3_data/tokenizer.json` once, listens on `127.0.0.1:8000` by default, and runs one generation at a time.  
It imports `v3_model.py` and `v3_tokenizer.py`, so it has no copied code. It generates with the KV-cache, at about 500 tokens/s on this Mac.

| Method | Path        | Returns                                      |
| ------ | ----------- | -------------------------------------------- |
| `GET`  | `/`         | Usage help                                   |
| `GET`  | `/health`   | Model info: params, device, config, defaults |
| `POST` | `/generate` | A completion (JSON, or plain text)           |

**`POST /generate` body** (all fields optional)

| Field         | Type   | Range           | Default | Meaning                                                                      |
| ------------- | ------ | --------------- | ------- | ---------------------------------------------------------------------------- |
| `prompt`      | string | ≤ 4000 chars    | `""`    | Text to continue; empty = start a new file                                   |
| `max_new`     | int    | 1–1000          | 150     | Tokens to generate                                                           |
| `temperature` | number | 0–2             | 0.8     | 0 = greedy, < 1 = safer, > 1 = wilder                                        |
| `top_k`       | int    | 0–4096          | 0       | Sample only from the k most likely tokens (0 = all)                          |
| `top_p`       | number | 0.05–1          | 0.95    | Nucleus: sample from the smallest set of tokens holding p of the probability |
| `rep_penalty` | number | 1–2             | 1.1     | > 1 makes tokens from the last 256 less likely; whitespace tokens are exempt |
| `seed`        | int    | ≥ 0             | random  | Makes a sample repeatable                                                    |
| `format`      | string | `json` / `text` | `json`  | Reply format                                                                 |

The sampler defaults are the best balance measured in sections 5–6 of `v3_inference.ipynb`: 8.8% repeated lines and 75% of functions parsing (see [Results](#results)).  
For one short function, `"rep_penalty": 1.0` or `1.05` parses more often (86% and 83%).

```bash
curl -X POST http://127.0.0.1:8000/generate \
     -H 'Content-Type: application/json' \
     -d '{"prompt": "def read_config(path):", "max_new": 60, "seed": 1}'
```

```json
{
  "prompt": "def read_config(path):",
  "completion": "\n    \"\"\"Reads a configured JSON file and writes its ``config_files``.\"\"\"\n    from datamodel_code_generator.config import _TORCH_FILE_EXTENSIONS\n\n    path = os.environ.get(path)\n    if not path:\n        return None",
  "text": "def read_config(path):\n    \"\"\"Reads a configured JSON file and writes its ``config_files``.\"\"\"\n    ...",
  "tokens": { "prompt": 6, "generated": 60, "stopped": "max_new" },
  "settings": { "max_new": 60, "temperature": 0.8, "top_k": 0, "top_p": 0.95, "rep_penalty": 1.1, "seed": 1 },
  "elapsed_ms": 117,
  "tokens_per_s": 511.5,
  "warnings": []
}
```

`stopped` is `max_new`, or `eof` when the model ends the file first.  
Invalid input returns `400` with an `{"error": ...}` message (unknown fields, wrong types, out-of-range values). `GET /generate` returns `405`.  
Options: `--host`, `--port`, `--ckpt` (default `v3_model.pt`), `--tokenizer` (default `v3_data/tokenizer.json`), `--device {auto,mps,cuda,cpu}`. The server has no authentication, so only bind to `0.0.0.0` on a network you trust.

## Gotchas

- **End prompts at a non-space character, such as the `:`.** The tokenizer attaches whitespace to whatever *follows* it, so a prompt ending in `"\n"` or a space leaves the function body unindented. `serve.py` adds a warning when it happens.
- **Don't rerun builder sections 3–5 while training.** They rewrite `train.bin`, which the training script memory-maps, and truncating that file under a running process crashes it.
- **The download depends on the day's PyPI ranking.** `v3_packages.txt` pins the exact files, and `python v3_fetch.py --pinned` fetches them again. The local part of the corpus still depends on the venv, as in v2.
- **The recorded log's train column reads low.** The run used an earlier `estimate()` that scored the 20 batches it had just trained on. `v3_train.py` now scores 20 fixed random training windows, so future logs give comparable columns. The held-out column was always unbiased, and `v3_inference.ipynb` measures all of `val.bin`.
- **Training slows down when the Mac is in use.** With `nice -n 19` and a shared GPU, this run varied between 8.4 k and 15.4 k tokens/s, against 19.5 k in the benchmark, and took 6 h 50 min instead of the planned 4.6 h. Run it on power, with the lid open.
- **Some files are large.** `v3_raw/` (~1.2 GB) is git-ignored; `train.bin` (~627 MB) and the checkpoints are covered by the `*.bin` and `*.pt` rules.

---
