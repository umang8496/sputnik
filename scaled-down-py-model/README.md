<!-- markdownlint-disable MD033 -->
<!-- markdownlint-disable MD036 -->
<!-- markdownlint-disable MD040 -->
<!-- markdownlint-disable MD060 -->

# Scaled-Down Python Model

A GPT-style language model built **from scratch** and trained to write Python code.
It has the same pieces as a production model, at a tiny scale: a data pipeline, a BPE tokenizer, a transformer with attention and RoPE, a training loop, sampling, checkpoints, and a serving endpoint.
The goal is understanding, not quality: every step is shown working before the next one is built.

The project has three versions, each in its own folder with its own README:

- **[v1](v1/README.md)** (0.9 M parameters): the teaching version. Every component is built and inspected in one notebook, then trained in about a minute.
- **[v2](v2/README.md)** (12.2 M parameters): the same architecture scaled up, with on-disk data, a model module, and a resumable training script that runs for well over an hour.
- **[v3](v3/README.md)** (15.7 M parameters): enough data at last, and a modern architecture. It adds 1.1 GB of source code from PyPI projects (the full 20-tokens-per-parameter budget), SwiGLU, weight tying, a KV-cache, bf16 training, an evaluation notebook and a new server. On code neither model has seen, it needs 24% fewer bits per character than v2.

```
.py source files ─► clean ─► BPE tokenizer ─► transformer ─► train ─► checkpoint ─► notebook / HTTP API
```

## Versions at a glance

|                        | [v1](v1/README.md)                                  | [v2](v2/README.md)                                            | [v3](v3/README.md)                                                  |
| ---------------------- | --------------------------------------------------- | ------------------------------------------------------------- | ------------------------------------------------------------------- |
| Data                   | Python stdlib: 423 files, 8.4 MB                    | stdlib + venv packages: 19,265 files, 233 MB                  | + 1,250 PyPI projects: 125,551 files, 1,132 MB                      |
| Held-out split         | Last 10% of one token stream                        | Random 10% of whole files                                     | 91 whole PyPI projects, unseen by v2 and v3                         |
| Tokenizer              | BPE, 512 tokens, 2.15 chars/token                   | BPE, 2,048 tokens, 3.03 chars/token                           | BPE, 4,096 tokens, 3.51 chars/token                                 |
| Model                  | 4 layers, width 128, 4 heads                        | 6 layers, width 384, 6 heads                                  | 8 layers, width 384, 6 heads, SwiGLU, tied embeddings               |
| Parameters             | 918,656                                             | 12,194,688                                                    | 15,735,168                                                          |
| Context                | 256 tokens                                          | 512 tokens                                                    | 512 tokens                                                          |
| Training               | 2,000 steps (~8 M tokens) in a notebook cell, ~70 s | 10,000 steps (~82 M tokens) in a terminal script, ~1 h 40 min | 19,500 steps (~319 M tokens, bf16) in a terminal script, 6 h 50 min |
| Held-out loss          | 2.34                                                | 1.48                                                          | 1.69                                                                |
| **Bits per character** | **≈ 1.57**                                          | **≈ 0.70**                                                    | **0.70** (v2 on the same unseen code: 0.92)                         |
| Extras                 | Inference notebook, HTTP server                     | Resumable training, saved tokenizer                           | KV-cache, top-p + repetition penalty, exact evaluation, HTTP server |

Losses aren't directly comparable across versions because the tokenizers differ.  
Bits per character is the fairer measure, but the held-out sets also differ, so treat it as approximate.  
v3 fixes this for v2 against v3: its held-out projects are unseen by both models, so `v3_inference.ipynb` scores the two on exactly the same text.  
That comparison shows v2's 0.70 was flattering: it was measured on random files from the packages v2 trained on. On genuinely new projects v2 scores 0.92, and v3 0.70.

## Layout

```text
scaled-down-py-model/
  README.md                   this overview
  v1/                         teaching version: one notebook, trained in a minute       -> v1/README.md
  v2/                         scaled up: on-disk data, model module, training script    -> v2/README.md
  v3/                         enough data, modern architecture, evaluation, server      -> v3/README.md
```

Each version folder is self-contained, and its files reference each other by relative paths.  
The one exception is `v3_inference.ipynb`, which also loads `../v2/` for its comparisons.

Each version's README covers its files, quick start, notebook sections, results, server API (v1 and v3) and gotchas.

## Requirements

Python 3.14 and PyTorch (developed on 2.15); v2 and v3 also need NumPy, and v3's download step needs network access.  
All versions use the Apple-silicon GPU (`mps`) when it's available. v2's benchmark cell requires it; v3 runs on `mps`, `cuda` or the CPU.  
The repo's virtual environment lives at `sputnik-repo/venv-3.14`. Run each notebook with its own folder as the working directory.

## Gotcha for all versions

**End prompts at a non-space character, such as the `:`.** The tokenizer attaches whitespace to whatever *follows* it. A prompt ending in `"\n"` leaves a lone newline token, which in training only came before column-0 code, so the function body never gets indented. A trailing space has a similar effect. `v1_inference.ipynb` (section 5) and `v2_builder.ipynb` (section 11) show this, and both servers add a warning when it happens.

## Ideas for v4

Done in v2: scaling up, file-level held-out split, a model module, and a saved tokenizer.  
Done in v3: more data (100% of the 20× budget), top-p and a repetition penalty, an inference notebook and a module-based server, exact evaluation with loss curves and an `ast.parse` check, and the modern extras (weight tying, SwiGLU, a KV-cache, bf16).

- **Execution-based evaluation**: run generated functions against small unit tests in a sandbox, not just `ast.parse`.
- **Near-duplicate removal**: MinHash, to catch files that differ by a line or a version string, which the exact SHA-1 check misses.
- **Longer context**: 1,024 tokens. The precomputed RoPE tables and the KV-cache make that cheap at inference time.
- **Fill-in-the-middle training**, so the model can complete code between a prefix and a suffix, as an editor needs.
- **Faster training**: `torch.compile` or grouped-query attention, or a CUDA machine to train a bigger model at the full 20× budget.

---
