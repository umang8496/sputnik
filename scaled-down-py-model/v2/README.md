<!-- markdownlint-disable MD033 -->
<!-- markdownlint-disable MD036 -->
<!-- markdownlint-disable MD040 -->
<!-- markdownlint-disable MD060 -->

# v2: scaling up

v1's architecture scaled up to 12.2 M parameters, with on-disk data, a model module, a saved tokenizer, and a resumable training script that runs in a terminal for well over an hour.  
The notebook covers what changes at scale; it assumes [v1](../v1/README.md) for the model internals.

Part of the [Scaled-Down Python Model](../README.md) project. Next: [v3](../v3/README.md) adds enough data and a modern architecture.

## At a glance

|                    |                                                               |
| ------------------ | ------------------------------------------------------------- |
| Data               | stdlib + venv packages: 19,265 files, 233 MB                  |
| Held-out split     | Random 10% of whole files                                     |
| Tokenizer          | Byte-level BPE, 2,048 tokens, 3.03 chars/token                |
| Model              | 6 layers, width 384, 6 heads, RoPE, RMSNorm, GELU             |
| Parameters         | 12,194,688                                                    |
| Context            | 512 tokens                                                    |
| Training           | 10,000 steps (~82 M tokens) in a terminal script, ~1 h 40 min |
| Held-out loss      | 1.48 (perplexity 4.4), from the training log                  |
| Bits per character | ≈ 0.70 on its own split; **0.918** on code it hasn't seen     |

## Files

```text
v2/
  v2_builder.ipynb          data, tokenizer, model, training setup, results (11 sections)
  v2_model.py               MiniLLM architecture (written by the notebook)
  v2_train.py               resumable training script (written by the notebook)
  v2_train_log.txt          log of the training run
  v2_ckpt.pt                checkpoint: weights + optimizer state + step + config (~146 MB)
  v2_data/
    train.bin, val.bin      token IDs as uint16 (~139 MB + ~15 MB)
    tokenizer.pkl           merges, vocab, split regex, EOF ID
  image.png                 screenshot of the training run
```

## Quick start

Requires Python 3.14, PyTorch (developed on 2.15) and NumPy. The benchmark cell (section 7) needs the Apple-silicon GPU (`mps`).

```bash
cd sputnik/scaled-down-py-model/v2
source ../../../venv-3.14/bin/activate

# 1. run v2_builder.ipynb sections 1-8
#    -> writes v2_data/, v2_model.py and v2_train.py
# 2. train in a terminal (Ctrl+C to stop; the same command resumes):
caffeinate -i nice -n 19 python v2_train.py       # 10,000 steps, ~1 h 40 min
# 3. run sections 10-11 of the notebook to load v2_ckpt.pt and generate
```

Run the notebook with this folder as the working directory, since it reads and writes files here.  
v2 has no server of its own; [v3's `serve.py`](../v3/README.md#http-api-servepy) replaces it.

## The notebook

**`v2_builder.ipynb`** covers what changes at scale.

| #   | Section                                                         | #   | Section                               |
| --- | --------------------------------------------------------------- | --- | ------------------------------------- |
| 1   | Sizing the model + the 20-tokens-per-parameter data budget      | 7   | Smoke test and speed benchmark        |
| 2   | Collecting the stdlib + `site-packages` files                   | 8   | Writing the resumable `v2_train.py`   |
| 3   | Cleaning (adds a long-line filter) + file-level held-out split  | 9   | The training run (terminal log)       |
| 4   | A faster BPE trainer with incremental pair counts, 2,048 tokens | 10  | Loading the checkpoint and generating |
| 5   | Encoding to `uint16` binaries + `tokenizer.pkl`                 | 11  | Fixing the prompt (whitespace gotcha) |
| 6   | Writing the model module `v2_model.py`                          |     |                                       |

## Results

| Model                     | Loss     | Perplexity | Bits / char |
| ------------------------- | -------- | ---------- | ----------- |
| Untrained (step 0)        | 7.71     | ~2,200     | 3.67        |
| **Trained (step 10,000)** | **1.48** | **4.4**    | **0.70**    |

These are estimates from 20 random held-out batches, taken from the training log.  
Train and held-out loss stayed close throughout (whole files held out, 1.2 passes over the data), so there's no sign of overfitting.

**The 0.70 is flattering.** The held-out files come from the same packages v2 trained on, so they share names, style and boilerplate with its training data. On 91 projects it has never seen, measured exactly in `v3_inference.ipynb`, v2 scores **0.918** bits per character (loss 1.921, perplexity 6.83). See [v3's results](../v3/README.md#results).

![v2 training run](image.png)

The output is much more convincing than v1's. It uses type hints, f-strings, `:param` docstrings and sensible method structure, though the logic is still wrong (here `__hash__` returns a string):

```python
    def __init__(self, value: str) -> None:
        self.value = value

    def __repr__(self) -> str:
        return f"<repr(value={self!r})>"

    def __hash__(self) -> int:
        return self.value
```

It still falls into **repetition loops**, repeating the same function or docstring line many times: 19.3% of its lines repeat an earlier one, against 3.8% in real code (measured in `v3_inference.ipynb`). v3 fixes this with a repetition penalty.

## Gotchas

- **End prompts at a non-space character, such as the `:`.** The tokenizer attaches whitespace to whatever *follows* it, so a prompt ending in `"\n"` or a space leaves the function body unindented. Section 11 of the notebook shows this.
- **`v2_train.py` has its own copy of `cfg`.** Keep it in sync with section 1 of the notebook. (v3 fixes this with `config.json`.)
- **The step count sets the cosine schedule.** Resume with the same step count you started with. (v3 stores it, and refuses a mismatched resume.)
- **The data depends on the installed packages.** The corpus comes from the venv's `site-packages`, so another machine produces different data.
- **The benchmark cell (section 7) needs `mps`.** It calls `torch.mps.synchronize()` unconditionally. (v3's runs on any device.)
- **Some files are large.** `v2_ckpt.pt` (~146 MB, two-thirds of it optimizer state) and `v2_data/train.bin` (~139 MB) exceed GitHub's 100 MB per-file limit. Ignore them in git or use Git LFS; the notebook and training script regenerate them.

---
