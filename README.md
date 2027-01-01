# model-recommender

Which local AI model is best at **your** tasks? Write your tasks in one file and run one command: it asks the models you
have in [Ollama](https://ollama.com) every task and checks every answer. Code that a model writes is run against your
tests, and a model is only called better when its lead is unlikely to be luck.

One real run, with 22 of the author's own tasks (the lines that name the failed tasks are left out):

```
  qwen3.5:9b                                    3 of 22    9.3 s per task   52.2 tokens/s  100% on the GPU
  gemma4:e4b                                    7 of 22    4.2 s per task  150.6 tokens/s  100% on the GPU
  phi4:14b                                      5 of 22    6.4 s per task   32.4 tokens/s  100% on the GPU
  hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS    14 of 22   14.2 s per task   26.0 tokens/s  100% on the GPU

BETTER: use hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS. It solves 14 of 22 tasks and qwen3.5:9b solves 3. A lead like that is unlikely to be luck.
```

The code in this project was written with Claude Code, an AI coding tool.

## Test models on your own tasks

### 1. Install

- **Ollama**, running, with at least two chat models. `ollama list` shows what you have, `ollama pull qwen3.5:9b` gets
  one more (6.6 GB).
- **Python 3.11 or newer** (used with 3.11 on Windows 11, and with 3.12 on Ubuntu 24.04 in WSL while Ollama ran on
  Windows; not tested on a Mac yet).
- **This project**: download or clone it, and open a terminal in its folder.
- **PyYAML**, the only package it needs:

```
python3 -m pip install pyyaml
```

If Windows doesn't know `python3`, type `python` instead, here and below. Ubuntu and Debian come without `pip`; use
`sudo apt install python3-yaml` there.

Tasks that ask for code need a sandbox, so that code from a model can't touch your files or the internet. Windows needs
nothing extra. A Mac needs [Docker](https://www.docker.com), running. Linux has a built-in sandbox that needs systemd and
does not work on Ubuntu 24.04 or later with its default settings; use Docker there. In WSL it does work. If something is
missing, the command says so before any model is asked. Short-answer tasks need none of this.

### 2. Write your tasks

Copy the example file, then open `my_tasks.yaml` in a text editor and replace the 6 tasks with your own:

```
cp examples/my_tasks.yaml my_tasks.yaml
```

A task is a question with a short answer, or a question that asks for a Python function, with tests for it:

```yaml
tasks:
- question: "A clip runs from frame 101 to frame 148, both included. How many frames is it?"
  answer: 48
- question: "Write a Python function double(n) that returns n times 2."
  tests: |
    assert double(4) == 8
    assert double(-1) == -2
```

Use tasks you really have, some easy and some hard. **20 tasks is a start, 40 to 60 is good.** The 6 example tasks only
show the format. The comments at the top of the file explain the rest.

Code from a model runs as a whole, with any example lines it adds below the function. If one of those lines crashes, the
task counts as failed, even when the function is right.

### 3. See what would run

```
python3 try_models.py my_tasks.yaml
```

This asks no model. It checks your file and lists your models, or asks you to name 2 to 5 of them if you have more:

```
python3 try_models.py my_tasks.yaml --models qwen3.5:9b gemma4:e4b --current qwen3.5:9b
```

`--current` is the model you use today, the one to beat. Without it, that is the smallest one, so a bigger model has to
earn its place.

### 4. Ask the models

Add `--go` to the same command:

```
python3 try_models.py my_tasks.yaml --models qwen3.5:9b gemma4:e4b --current qwen3.5:9b --go
```

The run above, 22 tasks and 4 models, took 13 minutes on a 16 GB graphics card. The last line is the answer:

| Answer | What it means | What to do |
|---|---|---|
| `BETTER` | One model solves clearly more tasks than your current one | Use that model |
| `NO PROVEN DIFFERENCE` | No model has a lead that is big enough to rule out luck | Keep your model, or add tasks |
| `TOO EASY` | A model solves 90% or more, and no lead is proven | Keep your model, or add harder tasks |
| `NONE IS GOOD ENOUGH` | Even the best model solves less than half | Use none of them for this, or try other models |

With 2 models in the test, the winner needs at least 6 tasks that only it solves; with 5 models it needs 8. It needs more
if your current model also solves tasks that the winner fails.
Speed is shown but never counts. If no model solves a task, check your own answer or tests there first.

**Nothing is uploaded.** The questions only go to Ollama on your own computer, and Ollama's cloud models are left out.
Every reply is saved next to your tasks file, as `my_tasks_results_<time>.json`.

## What was measured here

These picks come from the project's own test sets, with the rules written down before each run:

| Job | Pick | Score | Good to know |
|---|---|---|---|
| Code, fast | `qwen3.5:9b` | 10 of 12 | 6 of 30 on the harder set |
| Code, best that fits 16 GB | `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS` | 23 of 30 on the harder set | about half as fast |
| Finding notes (embedding) | `qwen3-embedding:4b` | 36 of 41 | the old default, nomic-embed-text, got 23 |
| Reading text from images (OCR) | `gemma4:e4b` | 39 of 45 | `qwen3-vl:8b-instruct` got 40, no proven lead |
| Questions about images | `qwen3.5:9b` | 20 of 40 | the best of 4 models |
| Formula images to LaTeX | `gemma4:e4b` | 42 of 60 | `qwen3.5:9b` got 51, no proven lead |

Three jobs have no pick. For `critic` and `blender_scene` no model was good enough; for `planner_v2` the test itself
turned out to be unreliable.

**Everything was measured on one computer** with a 16 GB NVIDIA card (RTX 4060 Ti). On another card, speed and what fits
will differ. That is why testing on your own tasks comes first.

`python3 recommend.py` prints the full report behind this table. The scores it reads are in `runs/scores.sql`, one line for
every scored answer. The models' replies are not included.

## For developers

[AGENTS.md](AGENTS.md) has the layout, rules and full state. [NOTES_PIPELINE_HARNESS.md](NOTES_PIPELINE_HARNESS.md) has
every experiment; `try_models.py` is section 63.

### Add a job of your own

Copy `role_packs/template/`, fill it in, and let `experiments/role_pack.py` check, run and analyse it. The steps are in
[role_packs/README.md](role_packs/README.md).

### Score models on a built-in coding set

```
python3 runner.py roles/coder.yaml --dry-run          # validate the role file, no model calls
python3 runner.py roles/coder.yaml qwen2.5-coder:7b qwen3.5:9b
```

Options: `--runs N`, `--no-think`, `--sandbox auto|docker|windows|linux`. Both need a clean git
tree; `--allow-dirty` skips that check, for example when your own `my_tasks.yaml` is in the folder.

### Let a model write code until your tests pass

```
python3 pipeline.py --task-file task.txt --tests tests.py --model qwen3.5:9b                      # show the plan, call nothing
python3 pipeline.py --task-file task.txt --tests tests.py --model qwen3.5:9b --out result.py --go
python3 pipeline.py --check result.py --tests tests.py                        # re-test code, no model
python3 pipeline.py --task-dir DIR --model qwen3.5:9b --go                    # DIR/task.txt + DIR/tests.py -> DIR/result.py
python3 pipeline.py --task-dir DIR --model qwen3.5:9b --think --go            # thinking on (16k context, 600 s timeout)
python3 pipeline.py --task-dir DIR --model qwen3.5:9b --escalate qwen3.5:9b,think-on --go   # if the tests fail, ask again with thinking on
```

Without `--model` it takes the coder pick from the table above. `--escalate` takes one or more steps, `MODEL,think-on` or
`MODEL,think-off`; without steps it starts with a model that runs outside Ollama and needs a setup of its own.

`tests.py` holds plain `assert` lines about the code. They run inside the sandbox, never on the host. Exit code 1 means
the tests failed. `--out` asks before writing. Run logs go to `runs/pipeline/`.

`--task-dir DIR` stands for `--task-file DIR/task.txt --tests DIR/tests.py --out DIR/result.py`. It refuses to run when
`result.py` already passes its tests (`--force` overrides), copies an existing `result.py` to `result.prev.py` before
overwriting it, and appends a row to `DIR/../TASKS_LOG.md` (`--no-log` skips that).

### Tests

```
python3 tests/run_all.py
```

No model calls, no Ollama needed. Use a git clone: in a ZIP download `test_text_hygiene.py` fails, because it asks git for
the list of files. Tests that need something the public copy leaves out are skipped.

## What the public copy leaves out

This project grew in a private repo. The public copy starts with one commit and leaves out:

- **The old git history.** Commit ids in the notes, logs and role files belong to the private repo. The run scripts of
  `coder_hard_v3` and the `planner_v2` roles check for an old commit, so they refuse to start here.
- **The 15 screenshots of the OCR test and the 15 pictures of `vqa_v1`**, with their questions and answers. Some show private
  things or other people's work. The other 30 OCR images are here, but neither test can be repeated in full. Every OCR score
  is in `runs/scores.sql`; `vqa_v1` led to no pick.
- **A kit that copied the project to a second PC.** The notes mention it as `transfer_kit`.

## License

[MIT](LICENSE). The 10 pictures from public datasets in `tasks/vqa_hard_v1/real/` keep their own licenses, listed in
[SOURCES.md](tasks/vqa_hard_v1/SOURCES.md).

`runs/llmfit_compare_20261230T185851Z.json` quotes 8 test prompts of [llmfit](https://github.com/AlexsJones/llmfit)
(MIT, Copyright (c) 2026 Alex Jones).
