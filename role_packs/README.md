# Add a role

A role is one job a local model can do for you, such as reading text from a screenshot. A **role pack** is a folder that
measures which model does that job best on this machine:

| File | What it holds |
| --- | --- |
| `README.md` | What a pass means, where the items come from, who audited them |
| `role.yaml` | The models, the settings, the floor, and the pins that freeze it all |
| `items.yaml` | The questions, the accepted answers, and answers that must pass or fail |
| `check.py` | The checker: code that says pass or fail, never a model |
| `images/` | Only if the questions are about images |

You write no runner and no analyzer: `experiments/role_pack.py` checks, runs and analyses any pack.

## Does a pack fit?

A pack sends **one message** per item (text, or text and one image), the same wording to every model, and checks the
reply. These need something else, so copy the role named here instead:

- **The model writes code:** `roles/coder_hard_v2.yaml` with `runner.py`. The code has to run in the sandbox.
- **Embeddings:** `embedding_v1`. It uses another Ollama call and ranks notes.
- **Tool calls, several turns, or a different prompt per model:** not supported yet.

Two questions before you start. If either answer is no, stop here.

1. Will you use the pick for something real?
2. Can code tell a right answer from a wrong one?

## 1. Copy the template

```
cp -r role_packs/template role_packs/ID
```

Name it for the job plus a version, such as `receipt_total_v1`. The folder name is the role id, and it never changes once
a model has run. Set `id` and the items `path` in `role.yaml` to the new name. Then replace every `TODO`. A pack with a
`TODO` left counts as a draft: it can be committed, but it can't run.

Also in `role.yaml`, rewrite `answer_instruction`. It is sent after every question, so it must ask for exactly what the
checker reads, for example "Answer with only the number and its unit."

At any time, this lists what is still wrong. It calls no model:

```
python3 experiments/role_pack.py check role_packs/ID
```

## 2. Write the items

| Field | What it holds |
| --- | --- |
| `id` | `g01`, `r01`: `g` for generated items, `r` for real ones; the report counts them separately |
| `question` | What the model is asked |
| `accepted` | The right answer, in the form your `check.py` expects. Put numbers in quotes for the ready-made checker |
| `good`, `bad` | Lists of replies you wrote that must pass and must fail |
| `file`, `sha256` | Only for an image: its path from the repo root (PNG) and its pin. Then `capabilities` must say `[vision]` |
| `skill` | Optional: one word for what the item tests. `analyze` then also shows passes per skill |
| `note` | Optional, for you |

**How many.** 40 to 60. Fewer finds only huge differences. This is the chance of finding a challenger that really is
better, with 4 challengers (worked out for formula_hard_v1, section 56):

| Real lead | 30 items | 40 | 50 | 60 |
| --- | --- | --- | --- | --- |
| +15 points | 8% | 14% | 20% | 28% |
| +20 points | 17% | 27% | 39% | 51% |
| +25 points | 28% | 43% | 59% | 71% |
| +30 points | 41% | 60% | 76% | 86% |

**How hard.** If the best model passes 90% or more, the set can't separate the models and there is no pick. That happened
to the first coder, image-question and formula sets. Aim for a set where today's model passes about two thirds: easier
gets close to the 90% ceiling, and much harder risks that nobody reaches the floor. Mix easy, medium and hard items.

**Good and bad answers.** Every item needs at least one of each, written by hand. Make the bad ones near misses: the
number next to the right one, or the right answer with a wrong one beside it.

**Generated or real.** Generated items are cheap and their answers are certain. Real ones show whether the result holds
on your own material.

**Leave out**, and keep out of Git:

- anything with another person's name, username, server, address or folders (crop it, or drop the item)
- pages of published books and course handouts
- keys, tokens and passwords

Originals and rejected files go in `_incoming/` and `_set_aside/` inside the pack. Git ignores both.

## 3. Write the checker

`check.py` starts as the ready-made checker for short answers: an exact match after clean-up. Keep it if it fits.
Otherwise write two functions yourself. `answer` is the model's whole reply. `accepted` is the item's own field,
unchanged, so you choose its shape. With `accepted: {value: 38, unit: min, tolerance: 0.5}`:

```python
import re

def passes(answer, accepted):          # the score: True or False
    m = re.fullmatch(r"(\d+(?:\.\d+)?) *([a-z]+)", answer.strip().lower())
    return bool(m) and m[2] == accepted["unit"] and abs(float(m[1]) - accepted["value"]) <= accepted["tolerance"]

def verbose(answer, accepted):         # information only: a failed reply that holds a right answer in extra text
    return not passes(answer, accepted) and str(accepted["value"]) in answer
```

Rules for a checker:

- Clean the answer and the accepted forms the same way, and only remove differences that never change the meaning.
- Don't accept an answer because it *contains* the right one. "42 or 43" is not 42.
- Don't guess synonyms or units. List them as accepted forms.
- Return only `True` or `False`, and never crash on a strange reply: a crash in the middle loses the run.
- Use the standard library only, and no model.

## 4. Audit it

**The answers, before the freeze.** Someone answers every real item from the question alone, without seeing `accepted`,
and you compare. Look at every generated image once. Past audits corrected a key, reworded a question that could be
answered two ways, and sent back six handwritten formulas because one symbol could be read as another.

**The checker, if it does more than compare answers** (keywords, required parts, a score with a threshold). This one
needs real replies, so do it after the full run (step 7) and before the registry entry (step 8). Take at least 20 passed
and 20 failed replies, hide the verdict and the model's name, have a person judge them, then compare. Write down the
agreement you need at the freeze, not when you see the result. Don't skip it: in the planner role, half of the plans the
checker passed were bad (15 of 30), and the role ended with no pick.

Write who audited what, and what changed, in the pack's `README.md`.

## 5. Choose the models and the floor

- **Incumbent:** exactly one, the model you would use today. It keeps the job unless another is proven better.
- **Challengers:** 3 or 4. Each extra one makes the proof harder for all of them. They must fit fully on the GPU.
- **Digests:** the first 12 characters of the ID in `ollama list`.
- **`think: false`** for every model that can think. Leave the line out for the others.
- **Floor:** the fewest passes a pick may have. Use half the items, or beat a simple method that needs no model, as the
  embedding role did with keyword search.

The rest of the decision rule is fixed for every pack and written at the bottom of `role.yaml`. A challenger wins only if
its lead is unlikely to be luck (sign test, Holm 0.05), it has at least 4 more passes than the incumbent, and it reaches
the floor.

## 6. Freeze

1. Add a section to `NOTES_PIPELINE_HARNESS.md` with the next free number: the question, the items, the audit, the
   models, the rule. Section 56 is a good model. Put its number and the date in the pack's `README.md`.
2. `role_pack.py check` says `OK: no problems`. It prints the pin to paste for each file you changed.
3. Run `python3 tests/run_all.py`, then commit. That commit is the freeze.

From here on, don't edit `role.yaml`, the items or the images.

## 7. Smoke run, then the full run

Both call Ollama, so they need the user's go each time (AGENTS.md rule 11), a clean Git tree and a free GPU.

```
python3 experiments/role_pack.py run role_packs/ID --go --smoke --scratch-db C:/Claude/scratch/smoke_ID.db
```

The smoke run asks only the `smoke_items` and saves to a scratch database. Read the replies, not just the scores: past
smoke runs found a model that would not load, one that repeated itself until it was cut off, and one that wrote its
prompt back. If something has to change, write a lettered amendment in the notes (55.A) before the scored run. You may
drop or swap a model that can't do the job at all. You may not change an item, the checker or the floor because of how a
model scored.

Back up `runs/results.db` (AGENTS.md, "Outside the repo"), then:

```
python3 experiments/role_pack.py run role_packs/ID --go
python3 experiments/role_pack.py analyze role_packs/ID RUN_ID
```

## 8. Record the result

| Result | What to do |
| --- | --- |
| A pick | Audit the checker first if step 4 asks for it, then add the pick to `registry.yaml` (below) |
| Ceiling reached | No pick and no registry entry. Build a harder set as a new pack |
| `NO PICK` | No model reached the floor. Say so; don't lower the floor |

"The incumbent stays" means no big lead was found. It does not mean the models are equal.

```yaml
  receipt_total:
    run_ids:
      - RUN_ID
    status: FINAL
    cost_rule: vram_first
    is_critic: false
    floor: 0.5                  # floor_hits / number of items
    n_tasks_expected: 40
    prereg_role: role_packs/receipt_total_v1/role.yaml
    declared_pick: "MODEL"
    notes: >
      One or two sentences: the run, every model's passes, why this pick.
```

`prereg_role` makes `recommend.py` recompute the frozen decision instead of using its general tie rule. Run
`python3 recommend.py` and check that it shows the same pick. Then write the result section in the notes (`.R`), update
"Current state" in `AGENTS.md`, and commit.

**If you find a checker bug after the run,** keep the stored result. Fix the bug in its own commit, re-score the saved
replies, and write down which verdicts and whether the decision would change.

**If you tuned the checker on these models' replies,** the result needs confirming on new items, with the rule fixed
first. Use 20 or more: the critic role used 6, which would have rejected a good model about 28% of the time.

## Using someone else's pack

`check.py` is code that runs on your computer, outside the sandbox. Read it first, including before `role_pack.py check`.

## Worked example

`roles/vqa_hard_v1.yaml` with `tasks/vqa_hard_v1/` is the closest finished role: same runner, same checker, same rule. It
is older than packs, so its files sit in separate folders and stay there, because its results are tied to them. Its story
is in sections 53 to 53.R of `NOTES_PIPELINE_HARNESS.md`.
