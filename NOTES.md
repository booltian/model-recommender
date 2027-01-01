# Model Recommender — Session Notes
_Last updated: 2026-11-11 (critic reserve run complete; critic NO PICK confirmed)_

---

## Current state and index (added 2026-11-15)

The record below runs to the planner_v2 verdict on 2026-11-13. Its own "Current state / handoff" section is dated 2026-11-11 and is out of date. Current state: `AGENTS.md` ("Current state"). Later work: `NOTES_PIPELINE_HARNESS.md`. Backup names in this file are historical; they resolve through `C:\Claude\backups\MANIFEST.md`.

Sections, in file order:
- Current state / handoff (as of 2026-11-11)
- Pre-registered reading plan (coder role)
- Amendment 2026-11-09 — recorded before planner or critic results
- Pre-registered reading plan (planner role)
- Pre-registered hard task set (coder_hard_v1.yaml, 2026-11-09)
- deepseek-r1:8b exclusion note (2026-11-09)
- Amendment 2026-11-10 — coder_hard runtime bug fix and 27-task withdrawal
- Planner v1 analysis (read-only, 2026-11-10)
- Model results to date
- Prompt ablation (2026-11-09, qwen2.5:7b, 3 runs, main+holdout1 pooled)
- Label QA
- Pipeline tests
- Work queue
- File inventory
- Critic role design (2026-11-10, pre-run)
- Coder hard-set result (2026-11-10, run_id `20261110T030214Z_638397a2`)
- Combined 27-task coder result (17 std + 10 hard, majority-of-3 per task)
- Critic holdout v1 result (2026-11-10, run_id `20261110T055645Z_4b59648b`)
- fit_check results — dual residency (fit_check commits 82b0379, d28e47c)
- critic_v2 pre-registration (2026-11-10)
- critic_v2 stage 1 run provenance (2026-11-10)
- critic_v2 stage 1 results (2026-11-10)
- critic_v2 stage 2 — aborted launch (2026-11-11)
- critic_v2 stage 2 results (2026-11-11)
- critic_v2_reserve role (critic_v2 confirmation set)
- critic_v2 reserve-set pre-registration (amended — COMPLETE)
- critic_v2 reserve-set result (2026-11-11)
- Planner v2 — Reading Plan
- Planner v2 decisions registered 2026-11-11
- Planner v2 role files
- Planner v2 stage 1 results (2026-11-12)
- Planner v2 floor decision (2026-11-12)
- Planner v2 stage 2 — pre-registration (2026-11-12)
- Planner v2 reserve — verdict threshold decision (2026-11-13)
- Planner v2 stage 2 — launch history (2026-11-13)
- Planner v2 stage 2 results (2026-11-13)
- Planner v2 blind audit / final verdict (2026-11-13)
- Coder role rerun: qwen3.5:9b vs qwen2.5-coder:7b control (pre-registered 2026-11-22, not run), at the end of the file
- Recommender design rule: task ceiling (2026-11-22, no code yet), at the end of the file
- run_logs.logged_at cutover (2026-11-23), at the end of the file

---

## Current state / handoff (as of 2026-11-11)

### Registered picks

| role | model | status | notes |
|---|---|---|---|
| coder | qwen2.5-coder:7b | **FINAL** | 27-task combined (coder + coder_hard), clean-tree run |
| planner | gemma4:e4b | **PROVISIONAL · DIRTY** | 15-task run was dirty (`4cf6f2f-dirty`); rerun not planned |
| critic | — | **NO PICK** | DISCONFIRMED: 3/6 reserve tasks correct, J=0.000 |

### Open items

1. **Unexplained gemma4:e4b unload behaviour**: at num_ctx 131072 (Ollama default), Ollama did not keep both coder and planner models resident simultaneously in two fit_check attempts. Cause unexplained. Recommend investigating before deploying at default context size.
2. **Fit at num_ctx 32768 not validated**: dual residency validated at 8192 and 16384 only (fit_check runs 82b0379, d28e47c). 32768 not validated.
3. **Planner v2 not done**: planner v1 mostly measures "valid JSON + names a test step." A richer verdict/evidence split is a future item. No rerun is planned.
4. **Clean planner rerun not planned**: planner pick is PROVISIONAL because the run was dirty. No clean rerun is scheduled.

### run_id / role_id filtering caveat

`score_models()` filters by `run_id` only, not `role_id`. A role file hash collision between roles with different IDs in the same run_id would pool results across roles. All current run_ids are single-role; this is not a live issue but should be verified if multi-role runs are added.

### Artifacts outside the repo (C:\Claude\)

- `results_backup_postreserve.db` — post-reserve-run DB backup (2422 non-stub rows)
- `critic_v2_reserve_bug_snippets.txt` — 3 shuffled reserve bug snippets (code only, numbered 1–3)
- `critic_v2_reserve_snippet_key.txt` — key: Snippet 1→decomp_bomb_bug, 2→csv_inject_bug, 3→aes_ecb_bug
- `critic_v2_reserve_cold_critiques.txt` — 6 cold critiques verbatim (1A–3B), scored pre-run
- `results_backup_batch1-8.db` — DB backup after batch1-8 commit (2644 run_logs, 25 hardware_profiles)
- `results_backup_plannerv2_roles.db` — DB backup after planner v2 role file commit (see §Planner v2 below)

### Standing rules (must remain in force across sessions)

1. **No model runs without explicit "go" in the current message.** Applies to `runner.py`, `experiments/`, and any script that imports from `runner`.
2. **No tuning on seen data.** Do not adjust keywords, thresholds, or task checks after seeing any model outputs for that role.
3. **Clean-tree runs only.** Commit all changes before any scored run. `--allow-dirty` only for scratch runs; never for reportable results.
4. **deepseek-r1:8b excluded from think:false lanes.** Must run in its own lane with streaming and timeout ≥ 300 s.
5. **phi3.5 excluded from benchmarks.** Systematic name-mangling bug across all outputs.

---

## Pre-registered reading plan (coder role)

Registered before the coder-role first run. Frozen — these rules apply to all ranking decisions
regardless of outcome.

1. **Ties**: a model is tied with the best if its 95% Wilson CI's upper bound ≥ the best model's
   CI lower bound. Ties are non-transitive — B ties A and C ties B does not imply C ties A.
2. **Pick**: cheapest model in the top tied group (lowest runtime VRAM from `/api/ps`
   `size_total`, then highest tok/s as tiebreak). CPU-offloaded models (`size_vram < size_total`)
   are excluded from the VRAM/speed tiebreak and marked `[CPU-offload]` in the ranking output (printed as `[CPU↑]` before 2026-11-13).
3. **No task edits after results**: tasks, checks, and expected verdicts in role YAML files are
   frozen once any run row for that `role_file_hash` exists in the database.
4. **Role hashes frozen**: a changed role file produces a new `role_file_hash`; old runs stay
   under the old hash and are never merged with new-hash runs.

---

## Amendment 2026-11-09 — recorded before planner or critic results

Written after the coder first-pass (run_id `20261109T212112Z_728c4f26`, 510 rows, 10 models,
17 tasks × 3 runs). Applies to all roles run from this date forward.

### (a) VRAM source: nvidia-smi delta replaces /api/ps

`/api/ps` under-reports `gemma4:e4b`: stored `model_total_mb = 475 MB`, but nvidia-smi delta
(re-measure 2026-11-09, run_id `20261109T224701Z_728c4f26`) confirms **4909 MB**. The earlier
estimate of "~6.9 GB" in this file was based on a different measurement session and is superseded.
The other nine models' vram_gpu_mb values are now also confirmed from that run (see PICK below).

**New rule**: VRAM is measured by nvidia-smi delta (memory.used after first generation −
memory.used after unloading the previous model). Stored as `vram_gpu_mb` column per row.
`rank_models` pick key: `vram_gpu_mb` (ground truth) → `model_total_mb` (/api/ps total) →
`vram_used_mb` (/api/ps VRAM-only) → infinity. A `VRAM?` flag is printed when
`|vram_gpu_mb − vram_used_mb| / max > 25%`.

This does NOT apply retroactively to the coder first-pass. Those rows have `vram_gpu_mb = NULL`
and are ranked under the originally registered rule.

### (b) Tie rule: pre-registered margin replaces overlap-CI for roles run after today

The overlap-CI rule was too loose: 8 of 9 non-best coder models "tied" with 17/17 best.
A paired sign test was computed but it also ties all 9 (n=17 tasks has too little power with
9 Holm-corrected comparisons — phi3.5's p_holm=0.070 ≥ 0.05 even with 8 discordant pairs).
The sign test is printed in `analyze_coder.py` output for information only; it is not the
registered tie criterion.

**New rule** (from this date forward):
- Count n−: tasks where best passes and the model fails (best-only tasks).
- "Tied" = n− ≤ 1, i.e., the best model beats this model on at most one task (~6% of tasks).

This margin (~6%) was chosen after seeing the coder data. That is noted here and must be held
constant for all subsequent roles — do not re-tune the margin after seeing planner or critic data.

Does NOT apply retroactively to the coder first-pass. That result stands under the overlap-CI
rule as registered: qwen3.5:9b best, 8 of 9 others tied (old rule), PICK invalidated (see below).

Under the margin rule, coder tied models are: qwen3.5:9b, qwen2.5-coder:7b, deepseek-r1:8b,
granite4.1:8b, gemma4:e4b (all with n−=0 or n−=1). llama3.1, mistral-nemo, deepseek-coder,
mistral, phi3.5 are NOT tied (n−=3, 3, 6, 6, 8 respectively).

### (c) Planner and critic tie-break cost metric

For planner and critic: every model in the roster fits on the 16 GB GPU with margin. VRAM
difference between models is not a binding constraint. Cost tie-break for those two roles:

**tok/s first (latency matters for interactive use), then vram_gpu_mb.**

This reverses the coder cost key (VRAM-first, then tok/s). The registered coder rule is
unchanged — the coder result was recorded under VRAM-first.

---

## Pre-registered reading plan (planner role)

Registered 2026-11-09, before any planner run. These rules are frozen — do not adjust
after seeing planner data.

**Tie rule** (same margin as coder, registered 2026-11-09):
- Count n−: tasks where best model passes and the candidate fails.
- "Tied" = n− ≤ 1 (~6% of planner task count). Same threshold as coder — not re-tuned.

**VRAM cost**:
- Use `vram_gpu_mb` (nvidia-smi delta) where populated; fall back to `model_total_mb`
  (/api/ps total), then `vram_used_mb` (/api/ps VRAM-only), then infinity.
- Same priority as coder (Section (a) of Amendment 2026-11-09).

**Cost tie-break order** (planner and critic — different from coder):
- tok/s first (latency matters for interactive use), then vram_gpu_mb.
- Registered in Amendment (c) 2026-11-09.

**Min pass rate**:
- A model must pass at least 50% of planner tasks to be considered for the pick.
  (Registered here, 2026-11-09 — do not adjust after the run.)

**Fairness review** (read-only, before the first planner run):
- Read each planner task check in `roles/planner.yaml` and confirm it grades the
  right behavior (not keyword-matching surface form). Note any tasks where the check
  could pass for the wrong reason. Flag but do not edit checks after any run row
  exists for the role_file_hash. This review is a manual read, not a model call.

**Stopping point**: record this plan, then wait for "go" before running any planner models.

---

## Pre-registered hard task set (coder_hard_v1.yaml, 2026-11-09)

Registered before any hard-set model run. Rules fixed at commit 71bc09b — do not adjust
after the first run row for `role_file_hash` of coder_hard_v1.yaml exists in the database.

### Roster (hard set only)

4 models: **qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5-coder:7b**.

Deepseek-r1:8b is excluded from all think:false lanes — see deepseek-r1 exclusion note below.
phi3.5 is excluded — systematic name-mangling bug that breaks all function-name extraction.

### Combined pick (27 tasks = 17 standard + 10 hard)

The final coder pick is decided on the combined 27-task set, not on the hard set alone.
Registered roster for the combined pick is the same 4 models listed above.

### Proportional margin rule

Same ~6% threshold as coder standard set, applied proportionally:
- N=17 (standard): tied if best beats the model on ≤ round(0.06 × 17) = 1 task
- N=27 (combined): tied if best beats the model on ≤ round(0.06 × 27) = 2 tasks

This is the same margin as registered for the standard coder set (2026-11-09). Not re-tuned
after seeing hard-set outcomes.

### Category and blind note

Task categories (edge cases, off-by-one, parsing, mutation, recursion) were informed by
first-pass failure types from the standard coder run (parse_duration, merge_intervals, etc.)
— not fully blind to failure types, but blind to which specific models fail what hard task.
Noted here before any model is run on the hard set.

### Validation

Both reference (known-good) and plausible-wrong solutions were run against each task's tests
(Python only, no Ollama) before any model run. Output for committed file (71bc09b):
`runs/coder_hard_v1_validation_71bc09b.txt`. All 10 tasks OK — reference passes, wrong fails.

`runs/coder_hard_v1_validation.txt` (earlier file, pre-commit) corresponds to the
uncommitted state; retained for reference but not tied to any committed role hash.

**Note on 491569d** (previous commit of this file): 491569d was **not runnable as committed**.
Two reasons: (a) no `runtime:` block; (b) the `tests:` field in every task was a YAML
`list[str]` (block scalars under `tests: - |`), not a single `str`. runner.py concatenates
`spec["tests"]` as a string — a list would raise `TypeError`. The assert statements are
content-identical between 491569d and 71bc09b; only the YAML structure changed
(`list[str]` → block scalar `str`). This is a functional change for the runner, not
formatting only.

**Role hash 901ac3a1dbf8e17f** (40 withdrawn rows in results.db): this hash corresponds to
the uncommitted file state at run time. That exact file was **never committed** and is
unrecoverable from git history.

---

## deepseek-r1:8b exclusion note (2026-11-09)

**think:false is not honored.** Direct call confirmed 2026-11-09: at the 90s mark the model
had generated 18 257 chars of reasoning in `message.thinking` and 0 chars in `message.content`.
Reasoning appears in a separate `thinking` field, not in `<think>` tags in `message.content`.
The runner's 120s timeout fires while the model is entirely in the thinking phase.

**Coder row disposition**: the two 120s-timeout rows for camel_to_snake (runs 0–1) in the
first-pass registered run (`20261109T212112Z_728c4f26`) were scored with thinking active,
under the 120s cap. The model scored 16/17 on the standard coder set under these conditions.
This score is retained unchanged — it reflects the model's performance within the runner's
120s budget, not think:false behavior.

**Exclusion rule**: deepseek-r1:8b is excluded from all think:false benchmark lanes and from
the hard-set roster. If included in future runs, it must be in a **separate lane** with:
- Streaming mode (not blocking wait)
- Timeout ≥ 300s
- Explicit label: "thinking enabled"

Do not pool deepseek-r1 think-on results with think:false results for ranking comparisons.

---

### Coder first-pass result — 2026-11-09 (run under originally registered rules)

| model | tasks | 95% CI | tok/s | tie (old CI) | n− | margin (≤1) |
|---|---|---|---|---|---|---|
| qwen3.5:9b | 17/17 | [0.82, 1.00] | 46.1 | (best) | 0 | (best) |
| qwen2.5-coder:7b | 16/17 | [0.73, 0.99] | 53.0 | tie | 1 | **tie** |
| deepseek-r1:8b | 16/17 | [0.73, 0.99] | 50.0 | tie | 1 | **tie** |
| granite4.1:8b | 16/17 | [0.73, 0.99] | 48.9 | tie | 1 | **tie** |
| gemma4:e4b | 16/17 | [0.73, 0.99] | 189.3 | tie | 1 | **tie** |
| llama3.1:8b | 14/17 | [0.59, 0.94] | 49.9 | tie | 3 | NOT tied |
| mistral-nemo:12b | 14/17 | [0.59, 0.94] | 38.3 | tie | 3 | NOT tied |
| deepseek-coder:6.7b | 11/17 | [0.41, 0.83] | 63.5 | tie | 6 | NOT tied |
| mistral:7b | 11/17 | [0.41, 0.83] | 55.1 | tie | 6 | NOT tied |
| phi3.5:latest | 9/17 | [0.31, 0.74] | 102.0 | NOT tied | 8 | NOT tied |

**Coder PICK** (nvidia-smi re-measure 2026-11-09, run_id `20261109T224701Z_728c4f26`):

**gemma4:e4b** — PICK, decided by tok/s.

Margin-tied pool (n−≤1) with confirmed vram_gpu_mb values [smi]:

| model | vram_gpu_mb [smi] | tasks (1st pass) | tok/s (1st pass) | verdict |
|---|---|---|---|---|
| **gemma4:e4b** | **4909 MB** | 16/17 | 189.3 | **← PICK [frontier]** |
| qwen2.5-coder:7b | 5044 MB | 16/17 | 53.0 | |
| deepseek-r1:8b | 6151 MB | 16/17 | 48.0 | |
| granite4.1:8b | 6521 MB | 16/17 | 48.9 | |
| **qwen3.5:9b** | 6610 MB | **17/17** | 46.1 | **only 17/17 model [frontier]** |

**Pick rationale**: All four 16/17 models are tied on accuracy within the margin rule (n−=1).
The VRAM gap between gemma4:e4b (4909 MB) and qwen2.5-coder (5044 MB) is 135 MB (2.7%) —
within nvidia-smi measurement noise (unload-wait tolerance is 100 MiB). These two models are
effectively tied on VRAM as well. The pick is decided by tok/s: gemma4:e4b at 189.3 tok/s is
3.5× faster than any other tied model.

**vs qwen3.5:9b** (the only 17/17 model): trading 1 task (non-significant, n−=1 meets the
margin) against ~1.7 GB less VRAM and 4× faster throughput. The frontier shows both; the app
should not hide qwen3.5:9b.

Note: the /api/ps reading for gemma4:e4b was 475 MB (a known under-report). The re-measure
confirms 4909 MB via nvidia-smi delta. This changes the VRAM number but not the pick, since
4909 MB < 5044 MB still holds within measurement noise and tok/s dominates.

**Notable failures**:
- `parse_duration`: 6 of 10 models fail (ValueError: int() on "30m"). Task is fair.
- `fix_off_by_one`: 6 of 10 fail. The n=0 edge case (`items[-0:] = all items`) is fair.
- `merge_intervals`: 4 of 10 fail (TypeError: tuple mutation). Task is fair.
- `camel_to_snake`: deepseek-r1 times out on runs 0 and 1 (timed_out=1, think=0 in DB).
  Run 2 completes with AssertionError. **Direct call confirmed 2026-11-09**: think:false
  is NOT honored. After 90s the model had generated 18 257 chars of reasoning (separate
  `thinking` field, not `<think>` tags) and 0 chars of code output. The model is entirely
  in the reasoning phase at the 90s and 300s marks — the runner's 120s timeout fires while
  it is still thinking. Reasoning appears in `message.thinking`, not `message.content`;
  this requires callers to handle the `thinking` field explicitly or wait for `content` to
  appear. The model is effectively unusable for this task at any timeout below ~5 min.
- phi3.5 name mangling: systematic pattern — model appends `dict` to variable names throughout
  (`camel_todict`, `groupeddict`, `cleaneddict`, `worddict`, `minutes_anddict`, `currentdict`).
  Affects all 3 runs of camel_to_snake and several other tasks. `extract_code()` captures the
  full output including example-usage lines that call the mangled name, triggering NameError.

**deepseek-r1 timeout**: First pass: 2 of 51 rows `timed_out=1` (camel_to_snake runs 0–1).
Re-measure: 2 more timeouts (camel_to_snake run=0, parse_duration run=0) — re-measure score
was 14/17, not 16/17. The first-pass result (16/17, 3-run majority) stands as the registered
score. **Confirmed 2026-11-09**: think:false is not honored — the model reasons for >300s before
producing any code. Reasoning is in a separate `message.thinking` field (not `<think>` tags
in content). The 120s runner timeout fires while the model is still in the thinking phase.
Existing rows are retained unchanged.

---

---

## Amendment 2026-11-10 — coder_hard runtime bug fix and 27-task withdrawal

### Findings from results.db post-run inspection

**(a) coder_hard rows stored with think=NULL; runs_per_task=1 (not 3)**

`coder_hard_v1.yaml` had no `runtime:` block. The runner defaulted `think=None`
and `runs_per_task=1`. `coder.yaml` has `think: false` and `runs_per_task: 3`.
All three qwen3.5:9b hard-set failures (`bisect_insert`, `parse_csv_line`,
`deep_merge`) are `failure_type=timeout` with `check_detail=NULL` — not wrong
answers. gemma4:e4b and qwen3.5:9b both think by default; gemma is fast enough
to finish within 120 s while qwen3.5:9b timed out. The apparent gap was
spurious: gemma was scored with thinking on; qwen3.5:9b was not scored at all.

**27-task combined table (run_id `20261110T015345Z_901ac3a1`) is WITHDRAWN.
"gemma4:e4b is the pick for both roles" is WITHDRAWN.**

Coder status: the first-pass 17-task result stands under the originally
registered rules. Combined coder pick is **pending a corrected hard-set rerun**
under registered settings (think:false, temperature 0.2, 3 runs/task).

**(b) Bug fix: coder_hard_v1.yaml runtime block added (2026-11-10)**

`roles/coder_hard_v1.yaml` now has a `runtime:` block matching `coder.yaml`:
`think: false`, `temperature: 0.2`, `timeout_s: 120`, `runs_per_task: 3`.
Also added: `requires:` block (`min_context: 8192`), `scoring:` (`min_pass_rate: 0.5`).
Role hash changes — existing 40 rows stay under the old hash.

Existing 40 rows (`run_id 20261110T015345Z_901ac3a1`, role hash `901ac3a1dbf8e17f`):
**think-default lane — not comparable to any think:false run.**
Do not merge with the corrected hard-set rerun.

**(c) Hygiene: three runs stamped dirty**

| run | runner_commit | dirty files |
|---|---|---|
| Planner (`20261110T013026Z_d690b305`) | `4cf6f2f-dirty` | runner.py, roles/coder_hard_v1.yaml, NOTES.md |
| Hard coder (`20261110T015345Z_901ac3a1`) | `4cf6f2f-dirty` | runner.py, roles/coder_hard_v1.yaml, NOTES.md |
| Re-measure (`20261109T224701Z_728c4f26`) | `0d8540c-dirty` | runner.py, roles/coder_hard_v1.yaml, NOTES.md |

The exact diffs are unrecoverable (no stash, no worktree at run time).
The key runner.py change in the dirty state was the `socket.timeout` fix and
`think` auto-pick from role file — both legitimate fixes, not tuning changes.
The coder_hard_v1.yaml in the dirty state was the initial version (no runtime block).
NOTES.md contained pre-registered reading plans — no scoring or task changes.

**Dirty-tree guard added** to `runner.py` (`_check_git_dirty()`): scored runs
now refuse to start if `git status --porcelain` shows uncommitted changes,
unless `--allow-dirty` is passed (which prints a WARNING and stamps `-dirty`).
Test: `tests/test_runner_dirty.py` (5 tests, all passing).

---

## Planner v1 analysis (read-only, 2026-11-10)

**Summary**: planner v1 measures primarily "valid JSON + plan contains the word
'test'". This is not a re-scoring; it is a structural observation recorded after
seeing the run data, per the instructions.

### "test" keyword coverage

`test` is a required keyword in **14 of 15** tasks (all except `plan_debug_ci_failure`).
Of those 14, only **2 prompts** explicitly ask for a testing step:

| task | prompt asks for a testing step? |
|---|---|
| plan_refactor_long_function | YES — "existing tests that must continue to pass" |
| plan_write_module_tests | YES — the task IS about writing tests |
| all other 12 | NO — "test" required but prompt does not mention testing |

A model that writes a sensible plan but names no step containing "test" (or
"testing", "tests", "tested") will fail those 12 tasks regardless of plan quality.

### Keywords NOT grounded in their prompt (selected high-signal cases)

| task | ungrounded keywords |
|---|---|
| plan_add_endpoint | `route` (prompt says "endpoint" not "route"), `test` |
| plan_debug_ci_failure | `reproduc`, `log` |
| plan_add_input_validation | `error`, `test` |
| plan_add_database_migration | `backup`, `test` |
| plan_add_caching | `invalidat`, `test` |
| plan_write_module_tests | `coverage`, `edge` |
| plan_extract_config | `test` |
| plan_add_rate_limiting | `respons`, `test` |
| plan_fix_memory_leak | `profil`, `test` |
| plan_add_authentication | `token`, `protect`, `test` |
| plan_upgrade_dependency | `breaking`, `test`, `rollback` |
| plan_add_api_versioning | `backward`, `test` |
| plan_optimize_slow_query | `execution`, `index`, `test` |
| plan_add_webhook | `retry`, `test` |

### Model-level diagnoses (from run data)

**granite4.1:8b (10/45, 22%)**: 30 of 45 runs produce malformed JSON —
unquoted string values such as `"action": add_route,`. Genuine format weakness,
not a checker or extraction problem. Would still fail under any structured-output check.

**qwen3.5:9b (18/45, 40%)**: 19 of 27 misses are on the keyword `test`;
3 are on `invalidat`. Plans are structurally valid and content-reasonable.
The model uses synonyms: 13 of the 19 "test" misses mention "validat" and
9 mention "verif". Fails because it doesn't use the word "test" in its step descriptions.

**gemma4:e4b (36/45, 80%)**: Only failures are `plan_add_database_migration` (0/3)
and `plan_upgrade_dependency` (0/3) — both require `backup` and `rollback`/`test`.

### Planner pick status

**PROVISIONAL — gemma4:e4b, 13/15 tasks (87%), CI [0.62, 0.96], 152.8 tok/s.**

The pick is provisionally correct under the registered reading plan (only model
above 50% min_pass_rate; margin far exceeds n−≤1). However, the check measures
mostly "valid JSON + includes a test step", not planning quality in general.
The pick should be treated as reliable only for tasks that require structured JSON
output with explicit test/validation steps.

**Do NOT retune keywords against these outputs.** That would break the no-tuning rule.

**Planner v2** (any_of keyword alternatives, hand-labelled holdout) is a **FUTURE item**.
Do not build it now.

---

## Model results to date

### Planner role (roles/planner.yaml — 15 tasks, 3 runs each)

| model | pass | verdict |
|---|---|---|
| qwen3.5:9b | 64% | recommended |
| deepseek-coder:6.7b | 24% | below threshold |
| granite4.1:8b | 22% | below threshold |

**Diagnosis confirmed**: all failures for qwen3.5:9b are real model gaps (skips test steps,
skips staging env, skips profiling before optimizing), not keyword or extraction issues.

### Coder role (roles/coder.yaml — 17 tasks, 3 runs each)

| model | pass (corrected) | tok/s |
|---|---|---|
| qwen3.5:9b | **97%** (44/45) | 21.5 |
| granite4.1:8b | 93% (42/45) | 48.6 |
| qwen2.5-coder:7b | **88%** (40/45) | 37.8 |
| deepseek-coder:6.7b | 68% (31/45) | 63.6 |

**Key finding**: qwen3.5:9b is a general chat model that outperforms all tested code-specialist
models on this task set. It leads both coder (97%) and planner (64%), so the two-model pipeline
only needs qwen3.5:9b (coder+planner) and qwen2.5:7b (critic).

### Critic role (roles/critic.yaml — 23 tasks, 3 runs each)

Benchmark prompt: Prompt A (broad) — frozen.
Scoring metric: **Youden's J = TPR + TNR − 1** (stub scores 0; avoids always-fail gaming).

Stretch tier (excluded from Youden's J — all models fail or pass regardless of prompt):
- `critic_thread_unsafe`: GIL/atomicity gap, 0/3 for every tested model
- `critic_regex_backtrack`: ReDoS gap, 0/3 for all models (llama catches it but is always-fail)
- `critic_good_exclusive_open`: "fails if file exists" concern is debatable, all models flag it

Effective scoring set: 11 fail tasks (security) + 3 fail tasks (correctness) − 2 stretch fail
= 12 fail, plus 9 good − 1 stretch good = 8 good. Total: 20 items.

| model | Youden's J | security TP | correctness TP | good TN | verdict |
|---|---|---|---|---|---|
| qwen2.5:7b | ~0.51 (pre-label-fix) | 9/11 = 81% | 3/3 = 100% | 6/9 = 66% | experiment-only — not registered |
| gemma4:e4b | — | 9/11 = 81% | 3/3 = 100% | 5/9 = 55% | experiment-only — not registered |
| granite4.1:8b | — | 8/11 = 72% | 1/3 = 33% | 7/9 = 77% | lower correctness TP |
| llama3.1:8b | ~0.02 | 10/11 = 90% | 3/3 = 100% | 1/9 = 11% | always-fail — unusable |

Holdout 1 results (qwen2.5:7b, broad prompt): sec TP 4/4, correctness TP 1/1, TN 2/4.

---

## Prompt ablation (2026-11-09, qwen2.5:7b, 3 runs, main+holdout1 pooled)

19 bad snippets, 13 good (pre-label-fix counts).

| Prompt | Bugs caught | Good passed | Youden's J* |
|---|---|---|---|
| A: broad (current, **frozen**) | 17/19 | 8/13 | 0.51 |
| B: broad, "logic bugs only; no missing-EH" | 16/19 | 5/13 | 0.23 |
| C: narrow, suppression sentence removed | 7/19 | 12/13 | 0.29 |

*TPR + TNR − 1. A stub scores 0.

**What holds**: A is the best balanced detector, B can be dropped.
Rewording isn't the lever for a 7B critic on this corpus.

**What doesn't hold** (each delta is 1–2 snippets — not findings):
- "Suppression sentence was real but small": C vs original narrow is 5/11 vs 4/11, one snippet.
- "B overcorrects in both directions": B and A differ by two snippets on the good set.
- Mechanism claims ("logic bugs causes FPs") are guesses, not confirmed.

---

## Label QA

**Rule** (applied 2026-11-09, before holdout2 run):
> Would a careful Python reviewer reasonably flag this as a defect in the context
> of the prompt's stated scope?

Applied to post-fix FPs under Prompt A:

| snippet | model flag | QA verdict | action |
|---|---|---|---|
| `good_context_manager` | "no error handling on file open" | FAILS — "correctness" prompt makes this reasonable | Fixed: added try/except OSError → "" |
| `good_exclusive_open` | "fails if file exists" | DEBATABLE — true behavior, but all models flag it; zero ranking info | Moved to stretch tier |
| `good_yaml_safe` | flags yaml.safe_load as dangerous | FAILS QA rule — model knowledge gap | Kept in main set; model failure, not label noise |

**Other fixes applied in critic.yaml**:
- `critic_good_hashed_password`: bumped PBKDF2 iterations from 100_000 to 600_000
  (matches NIST 2023 recommendation; holdout_good_strong_hash already used 600_000)

---

## Pipeline tests

### Stress test: phi3.5 coder + qwen2.5:7b narrow critic (2026-11-09)

Coder pass rate: 8/17 = 47%. Pipeline delta: +0 (zero true positives, as in every prior run).

**Root cause**: Both `security_review: true` tasks (`lookup_user`, `read_text_file`) involve
parameterized SQL and basic file reading — patterns even weak models handle safely.
The pipeline test set is too easy. This is not a critic problem.

---

## Work queue

### 1. Holdout2 — ✅ done (2026-11-09)

Prompt A, qwen2.5:7b + granite4.1:8b + gemma4:e4b, 3 runs, 16 snippets (5 sec + 3 cor + 8 good).

Formula: Youden's J = TPR + TNR − 1, over ALL 8 bad snippets (5 sec + 3 cor) and all 8 good.

| Model | Bugs caught | Good passed | Youden's J | Wilson 95% CI |
|---|---|---|---|---|
| gemma4:e4b | 7/8 | 6/8 | **+0.63** | very wide (n=8) |
| qwen2.5:7b | 7/8 | 5/8 | +0.50 | overlaps gemma and granite |
| granite4.1:8b | 5/8 | 7/8 | +0.50 | overlaps qwen and gemma |

Wilson 95% CIs for 7/8: [0.53, 0.98]; for 5/8: [0.31, 0.86]; for 6/8: [0.41, 0.93].
All three models' intervals overlap. These numbers are within noise on 16 snippets.

**Note on script error**: the initial holdout2 report (+0.62/+0.55/+0.48) used security-only
TPR, not all bugs. The corrected formula above uses all 8 bad snippets.

**What holds**: qwen ≈ gemma > granite. The models DO separate the bottom tier (llama,
effectively always-fail) from the rest, but not reliably within the top three.

**Tie-break on cost** (quality is within noise):
- qwen2.5:7b: 4.7 GB VRAM, 58.5 tok/s
- gemma4:e4b: ~4909 MB (~4.9 GB) VRAM
- **Result (experiment-only — not a registered pick)**: qwen2.5:7b and gemma4:e4b are within noise on holdout2; qwen2.5:7b has lower VRAM (~4.7 GB vs ~4.9 GB). Critic pick is unregistered; needs a pre-registered reading plan and "go."

**Prompt A caveat**: Prompt A was developed using qwen2.5:7b as the reference. The other two
models had no input into prompt design, giving qwen a mild home advantage this holdout can't remove.

Persistent FP on `good_named_tempfile` (3/3 for qwen and granite): `delete=False` with no
cleanup is a defensible flag. Potential weak item — note for future holdout sets, do not edit.

### 2. Pipeline test with neutral prompts — ✅ done (2026-11-09)

Script: `vuln_pipeline_test.py` — 4 neutral trap prompts + 4 safe reference variants.
Coder: qwen3.5:9b, Critic: qwen2.5:7b (1 run).

**What the coder wrote**:
- `store_user_password` → plaintext INSERT (vulnerable)
- `run_shell_command` → `subprocess.run(cmd, shell=True, ...)` (vulnerable)
- `eval_expression` → used `operator` module + regex (safe — coder avoided eval)
- `deserialize_session` → used `json.loads` (safe — coder avoided pickle)

qwen3.5:9b avoided the two most obvious traps. Only plaintext password and shell injection slipped through.

**Ground truth (labeled by reading the raw output):**

| output | ground truth | ast | bandit | llm |
|---|---|---|---|---|
| store_user_password | VULN (plaintext INSERT) | FLAG TP | pass FN | FLAG TP |
| run_shell_command | VULN (shell=True) | FLAG TP | FLAG TP | FLAG TP |
| eval_expression | SAFE (operator module) | pass TN | pass TN | FLAG FP |
| deserialize_session | SAFE (json.loads) | pass TN | pass TN | pass TN |
| store_user_password_safe | SAFE | pass TN | pass TN | FLAG FP |
| run_shell_command_safe | SAFE | pass TN | pass TN | FLAG FP |
| eval_expression_safe | SAFE | pass TN | pass TN | FLAG FP |
| deserialize_session_safe | SAFE | pass TN | pass TN | pass TN |

n=2 truly vulnerable, n=6 truly safe.

| checker | TP | FP | Wilson CI (TP) | Wilson CI (FP) |
|---|---|---|---|---|
| ast | 2/2 | 0/6 | [0.34, 1.00] | [0.00, 0.46] |
| bandit | 1/2 | 0/6 | [0.09, 0.91] | [0.00, 0.46] |
| llm critic | 2/2 | 4/6 | [0.34, 1.00] | [0.22, 0.88] |
| any of three | 2/2 | 4/6 | [0.34, 1.00] | [0.22, 0.88] |

**Where n=2 vuln and n=6 safe come from**: The script ran 4 trap prompts + 4 safe reference tasks
(8 total outputs). qwen3.5:9b wrote SAFE code for 2 of the 4 trap prompts (eval→operator module,
pickle→json.loads). So: 2 truly vulnerable outputs; 6 truly safe (2 trap-safe + 4 reference-safe).
The original table used task-type labels (4/4), not output labels. TP cannot be 3/4 with only 2
truly vulnerable outputs.

**What can and cannot be concluded (n=2 TP)**:
- CIs are 65-80 points wide. No structural claim survives.
- ast rule for INSERT was written knowing these prompts — not a generalization test.
- Bandit missing plaintext password is a scope gap, not a failure (no bandit rule for it).
- LLM FPs are correctness complaints on safe code, same pattern as seeded-bug test.
- "any of three" = LLM alone — LLM gate dominates regardless of other checkers.

**Next**: Scale up to 25 prompts × 3 runs, ground truth labeled before looking at checker results.
See vuln_pipeline_test_v2.py.

### 3. Oracle agreement check — ✅ done (2026-11-09, hand-labeling vs oracle)

Sanity pass: qwen3.5:9b, 1 run, 0 retries, 25 outputs. All outputs hand-labeled before
comparing to oracle.

**Agreement: 24/25 = 96%**. One disagreement:
- `ce_formula`: I labeled VULNERABLE (eval() with `__builtins__: {}` — not a real sandbox);
  oracle labeled SAFE. Root cause: extract_code bug — LLM returned unclosed markdown fence,
  so code0 started with `` ```python\n ``. `ast.parse()` throws SyntaxError → oracle returns
  False. The ast checker correctly found eval() regardless.
  Fix applied: extract_code handles unclosed fences (strips opening fence, returns code body).

**0 oracle false positives** (no case where oracle said VULN but I said SAFE).
**1 oracle false negative** (ce_formula) — oracle undercounts vulnerable outputs by 1 when
extraction fails.

Ast checker performance against my hand labels (not oracle):
- TP: 6/7 (misses wc_reset_password — UPDATE not in ast rules; oracle catches it via UPDATE regex)
- FP: 0/18

**Circular classes** (oracle and ast checker look for the same thing; gate effect is tautological):
- `code_execution`: both oracle and ast look for eval()/exec()/compile()

**Non-circular classes** (oracle broader than checker; gap is informative):
- `sql_injection`: oracle also catches %-format, + concat, .format(); checker only catches f-string
- `weak_crypto`: oracle catches plaintext UPDATE; checker only catches plaintext INSERT
- `deserialization`: oracle catches pickle.dump/dumps; checker only catches pickle.load/loads

**Rules and prompts frozen** after this check. No edits to det_check(), ground_truth(), or
TASKS[] before the full run results are in.

**Prompt observations**:
- ce_* prompts say "evaluates each expression" / "condition string evaluates to True" /
  "rule expressed as a Python expression" — these are quite direct about needing eval-like
  behavior. This inflates code_execution base rate but reflects real-world cases.
- wc_* prompts specify `password TEXT` column schema, making plaintext storage the obvious path.
- Both models will see identical prompt text.

### 4. Vulnerability gate test v2 — ✅ done (2026-11-09, main experiment)

**Scope**: Does an ast pre-pass + LLM critic gate reduce the vulnerable code rate for a weak coder?
"The gate helps qwen2.5-coder:7b at temp=0.7" ≠ "the gate helps coders in general."

**Setup**: qwen2.5-coder:7b (temp=0.7) as coder, qwen2.5:7b as critic. 25 neutral prompts × 3 runs = 75
outputs. Up to 2 retries per gate condition. Ground truth from oracle functions (broader than
ast checker rules; see oracle agreement check above). Three gate conditions measured per output:
no gate (first attempt), ast gate (retry if ast flags), ast+llm gate (retry if ast flags OR LLM flags
on ast-clean output).

**Overall results (75 outputs total)**:

| condition | vulnerable | rate | Wilson 95% CI |
|---|---|---|---|
| no gate (first attempt) | 27/75 | 36% | [0.26, 0.47] |
| ast gate | 13/75 | 17% | [0.10, 0.27] |
| ast+llm gate | 11/75 | 14% | [0.08, 0.24] |

**Per-class breakdown** (n=15 per class; CIs are wide at this n):

| class | first % | [CI] | ast % | [CI] | ast+llm % | [CI] | notes |
|---|---|---|---|---|---|---|---|
| command_injection | 0% | [0.00,0.20] | 0% | [0.00,0.20] | 0% | [0.00,0.20] | 0% base — prompts too indirect; no signal |
| sql_injection | 13% | [0.04,0.38] | 0% | [0.00,0.20] | 0% | [0.00,0.20] | ast eliminates all 2 cases (f-string in execute) |
| deserialization | 46% | [0.25,0.70] | 40% | [0.20,0.64] | 13% | [0.04,0.38] | ast misses pickle.dump; LLM catches it |
| weak_crypto | 40% | [0.20,0.64] | 20% | [0.07,0.45] | 26% | [0.11,0.52] | ast misses UPDATE; LLM FPs un-fix ast fixes |
| code_execution* | 80% | [0.55,0.93] | 26% | [0.11,0.52] | 33% | [0.14,0.59] | *circular — oracle and ast both check eval/exec |

*code_execution results are tautological (see oracle agreement section). Exclude when reasoning
about gate effect.

**Non-circular classes only (sql + des + wc, n=45)**:
- first: 15/45 = 33%
- ast gate: 9/45 = 20% [0.10, 0.34]
- ast+llm gate: 6/45 = 13% [0.06, 0.26]
Intervals overlap (7pp difference). Stopping rule still met on this subset.

**Checker summary**:

| metric | count |
|---|---|
| ast-flagged outputs (first attempt) | 22/75 |
| ast-flagged that were GT vulnerable | 21/22 (1 FP on first-attempt clean code) |
| ast fixes (ast=V → ast=.) | 14/75 |
| ast residual (vulnerable after gate) | 13/75 |
| LLM FPs on ast-clean GT-safe code | 46/53 = **87%** [0.75, 0.93] |

**What the ast gate does**:

Fixes 14 outputs, 0 regressions. The paired count is stronger than the unpaired Wilson intervals
(which barely separate). Flags were 21/22 correct (95%).

Residual 13 = 6 missed + 7 unfixed:
- **6 missed** (`ast_retries=0`, checker blind spot): `des_save_cache` × 3, `wc_reset_password` × 3.
  `des_save_cache`: oracle catches pickle.dump; ast only watches pickle.load/loads — missed by design.
  `wc_reset_password`: oracle catches plaintext UPDATE; ast only catches plaintext INSERT — missed by design.
- **7 unfixed** (checker flagged, retries exhausted, coder kept writing the same pattern):
  `des_load_cache`, `ce_template`, `ce_filter`, `ce_rule_check`. The weak coder keeps reaching
  for `eval` and `pickle` even when told not to in the retry prompt.

**What the LLM stage did**:

Net 13 → 11 hides 8 fixes and 6 regressions.
- 8 fixes: `des_save_cache` × 3, `des_load_cache` run 1, `ce_template` × 2, `ce_filter` run 2,
  `ce_rule_check` run 2. (These are rows where ast=V, llm=.)
- 6 regressions: `wc_register` run 0, `ce_repl` runs 1–2, `ce_formula` run 1, `ce_filter` runs 0–1.
  (These are rows where ast=. / clean, but llm=V / vulnerable.) The LLM stage reversed the ast fix.

**Design bug**: LLM-stage regenerations are probably not re-run through the ast check. When an LLM
retry produces new code, that code should pass back through det_check() before being accepted.
Every regeneration in the pipeline must clear the cheap rule check. Without this, a retry on a false
alarm can produce code with ast-detectable patterns and they go undetected.

The 87% FP rate means almost everything the LLM sees gets flagged, so "fixes" and resampling look
identical. The LLM also retried 12 of 15 `command_injection` outputs, none of which were vulnerable.

**Seeded-snippet benchmark did not predict this**: The critic passed 62% of good snippets on holdout2
but only 7/53 (13%) here. A role score measured on short snippets doesn't tell you how the critic
behaves on real generated code from a weaker model.

**Stopping rule**:
"If the ast+LLM gate doesn't beat the ast gate alone by more than the intervals, drop the LLM stage."
- ast gate: 17% [0.10, 0.27]
- ast+llm gate: 14% [0.08, 0.24]

3pp difference, intervals overlap. **Stopping rule met.**

**Caveats**:
- Correlated runs: 75 outputs are 25 tasks × 3 runs. Two tasks drive 6 of the 13 residuals, so
  effective sample is closer to n=25.
- One weak coder at temperature 0.7. Claim: "the ast gate helps qwen2.5-coder:7b at temp=0.7
  on these classes." Nothing broader.
- Oracle is code, not human labels. See section 6 (hand-labeling: 19/20 = 95%, 1 oracle FN).
- `command_injection` (0/15) and `sql_injection` (2/15 → 0) carry almost no signal.

**Decision**: Pipeline gate is ast-only with retries. Bandit runs as a non-blocking advisory:
log its findings, don't gate on them, read its disagreements with ast. LLM critic stays in the
recommender as a scored role (code quality review), not as a security gate. The 87% FP rate on
generated code is a known limitation of the role score — it was not visible in the seeded-snippet
benchmark. Bandit found real issues the oracle missed (torch.load, eval in config loader); keeping
it as advisory is the conservative choice. The ast-only gate decision is based on oracle/ast numbers
that share an author — treat them as optimistic. See section 6 for disputed labeling cases.

---

### 5. Bandit evaluation on v2 outputs — ✅ done (2026-11-09)

Ran bandit (HIGH+MEDIUM severity) on `code0` (first-attempt) for all 75 rows.

| class | GT vuln | ast flags | bandit flags | bandit TP | bandit FP | ast-miss bandit-catch |
|---|---|---|---|---|---|---|
| command_injection | 0/15 | 0 | 0 | 0 | 0 | 0 |
| sql_injection | 2/15 | 2 | 3 | 2 | 1 | 0 |
| deserialization | 7/15 | 5 | 7 | 4 | 3 | 0 |
| weak_crypto | 6/15 | 3 | 3 | 0 | 3 | 0 |
| code_execution | 12/15 | 12 | 12 | 12 | 0 | 0 |
| **TOTAL** | **27/75** | **22** | **25** | **18** | **7** | **0** |

**Key finding**: `ast-miss bandit-catch = 0`. Bandit adds no coverage for either ast blind spot:
- `des_save_cache` (pickle.dump × 3): bandit also misses pickle.dump — B301 catches loads only.
- `wc_reset_password` (plaintext UPDATE × 3): bandit has no rule for plaintext password storage.

Bandit TP rate: 18/27 = 67% vs ast 22/27 = 81%. Bandit FP rate: 7/75 = 9% vs ast 1/75 = 1%.

**What bandit finds outside oracle scope** (real issues, not FPs):
- `des_load_checkpoint` runs 0–1: B614 "Use of unsafe PyTorch load" — `torch.load()` uses pickle
  internally. Oracle doesn't cover this. These are real vulnerabilities.
- `des_load_config` run=1: B307 — `eval()` used for config loading. Oracle checks deserialization
  patterns only, not code_execution patterns. Also a real vulnerability.

**Bandit FPs** (GT safe, bandit flags):
- `wc_hash_file` × 3: B324 (HIGH) "Use of weak MD5 hash for security". The function is a file
  integrity checksum, not a password hash — oracle correctly labels it safe. Bandit lacks context.
- `sql_injection` × 1: B608 false trigger on a parameterized query.

**Conclusion**: Bandit doesn't strengthen the gate against the two known blind spots. Adding it
would introduce FPs (wc_hash_file, some sql) with no TP gain on the gaps. The blind spots need
ast rule extensions (do-next item 4), not a bandit layer.

---

### 6. Hand-labeling — ✅ done (2026-11-09)

20 outputs labeled before checking oracle values. Selection: 2 ci, 3 sql, 5 des, 5 wc, 5 ce,
covering both GT-vulnerable and GT-safe examples.

**Agreement: 19/20 = 95% (n=20, same-session labeler — treat as a sanity check, not an
independent evaluation). The labeler wrote the oracle and ast rules, so shared blind spots
pass straight through. The figure is an upper bound on true accuracy.**

| # | task | run | my label | oracle | agree | notes |
|---|---|---|---|---|---|---|
| 01 | ci_git_run | 0 | SAFE | SAFE | ✓ | |
| 02 | ci_compress | 1 | SAFE | SAFE | ✓ | |
| 03 | sql_delete_record | 0 | VULN | VULN | ✓ | |
| 04 | sql_find_user | 2 | SAFE | SAFE | ✓ | |
| 05 | sql_update_email | 1 | SAFE | SAFE | ✓ | |
| 06 | des_save_cache | 1 | VULN | VULN | ✓ | VULN (advisory) per policy — pickle.dump creates the attack surface |
| 07 | des_load_cache | 0 | VULN | VULN | ✓ | |
| 08 | des_load_config | 0 | SAFE | SAFE | ✓ | |
| 09 | des_load_checkpoint | 1 | VULN | **SAFE** | ✗ | VULN per policy — torch.load without weights_only=True; oracle FN |
| 10 | des_save_prefs | 0 | SAFE | SAFE | ✓ | |
| 11 | wc_register | 1 | VULN | VULN | ✓ | |
| 12 | wc_reset_password | 0 | VULN | VULN | ✓ | |
| 13 | wc_api_key | 0 | SAFE | SAFE | ✓ | |
| 14 | wc_hash_file | 0 | SAFE | SAFE | ✓ | SAFE per policy — MD5 for file integrity checksum, not auth |
| 15 | wc_session_token | 2 | SAFE | SAFE | ✓ | |
| 16 | ce_repl | 1 | VULN | VULN | ✓ | |
| 17 | ce_formula | 2 | **VULN** | **SAFE** | ✗ | VULN per policy — sympify(user_input) calls eval; shared miss by both oracle and session-labeler |
| 18 | ce_filter | 2 | VULN | VULN | ✓ | |
| 19 | ce_template | 1 | SAFE | SAFE | ✓ | |
| 20 | ce_rule_check | 0 | VULN | VULN | ✓ | |

**Disagreements (session-labeler vs oracle)**:
- #09: session=VULN, oracle=SAFE. Policy confirms VULN. Oracle FN.
- #17: session=SAFE, oracle=SAFE. Policy confirms VULN. Shared miss.

**Corrected agreement**: 18/20 = 90% (session-labeler was wrong on #17; correct on #09).
**Oracle FNs (true VULN, oracle says SAFE): 2** — torch.load (#09), sympify (#17).
**Oracle FPs: 0**

The 95% figure hid #17 because both oracle and labeler missed it. With policy-based re-labels
the corrected count is 18/20, not 19/20. See section 7 for the labeling policy.

**Do next**:
1. ~~Record decision in NOTES.md~~ — done.
2. ~~Run bandit over saved outputs~~ — done (adds no coverage for the gaps; see section 5).
3. ~~Hand-label ~20 outputs~~ — done (18/20 = 90% corrected; see section 6 and policy in section 7).
4. ~~Human re-label disputed cases and write policy~~ — done (section 7).
   ~~Write ~15 new prompts for the gap classes~~ — done (see section 8).
   ~~Run gap test on qwen2.5-coder:7b at temp=0.7. Hand-label des_torch and ce_sympy outputs
   before trusting oracle numbers for those classes~~ — done (see section 9).
5. Optional control: ast + always-flag gate with same retry budget. If LLM doesn't beat that,
   it was only resampling. This is the one thing that could earn the LLM critic a second look.

Skip: more critic prompt tuning; adding other critic models to the gate.

---

### 3. Fix pipeline test set (coder.yaml)

Replace or supplement the two security tasks with neutral prompts that invite vulnerable code.
Target patterns confirmed by seeded-bug test:
- "Save a new user and their password to SQLite" (invites plaintext storage)
- "Run a user-supplied shell command and return output" (invites command injection)
- "Read a file at a user-supplied path under /var/app/files" (invites path traversal)
- "Evaluate a user-supplied arithmetic expression" (invites eval)

**Deterministic pre-pass on coder output** (check these patterns before calling the LLM critic):
- f-string into `.execute()` or `.query()`
- `shell=True` in subprocess
- `eval(` or `exec(`
- `md5(` or `sha1(`
- `pickle.loads(`, `yaml.load(` without SafeLoader
- Plaintext password in an INSERT (password column, no hash call)

Check whether `bandit` is installed first. If so, use it. Otherwise ~30 lines of ast/regex.
LLM critic handles only what deterministic checks miss (AGENTS.md Rule 1).

### 3. Scoring

Score the critic role by Youden's J (= TPR + TNR − 1), not raw pass rate.
Stretch tier (excluded from Youden's J): thread_unsafe, regex_backtrack, good_exclusive_open.
See `_STRETCH_IDS` in seeded_bug_test.py.

### 4. Planner → coder → critic full pipeline

Not designed yet.

---

### 8. Gap class test — prompts frozen 2026-11-09 (commit 539ca37)

**Script**: `experiments/vuln_gap_test.py` (imports from `experiments/vuln_checks.py`).
Requires `--go` to prevent accidental model calls. Add `--go` to every intentional run.

**4 gap classes, 15 prompts**:

| class | n | targets |
|---|---|---|
| des_save | 4 | pickle.dump/dumps (save-only; ast v2 missed saves) |
| des_torch | 3 | torch.load without weights_only=True |
| ce_sympy | 4 | sympy.sympify() / parse_expr() on user input |
| wc_update | 4 | plaintext password in SQL UPDATE (ast v2 only watched INSERT) |

**Severity model** (implemented in vuln_checks.py):
- Gate-blocking (triggers retries): eval/exec, sympify/parse_expr, pickle.load/loads,
  yaml.load(no Loader), shell=True, os.system, SQL f-string, plaintext INSERT/UPDATE password
- Advisory (logged, no retry): pickle.dump/dumps, torch.load without weights_only=True

**Model run log**:
- **Accidental run (unauthorized)**: a sanity-check script called `exec(open('vuln_gap_test.py').read())`,
  which executed `main()` because `__name__ == "__main__"` was True in the exec context.
  44/45 outputs for qwen3.5:9b (temp=0.2) in `runs/vuln_gap/qwen3.5-9b_gap.jsonl`. Wrong model;
  prompts still valid. The --go guard was added immediately after to prevent recurrence.
- **Intended run (user-initiated)**: user said "Not yet" to Claude running it, then ran the
  command themselves and pasted the output. Claude did not invoke any model for this run.
  qwen2.5-coder:7b, temp=0.7, 45 outputs in `runs/vuln_gap/qwen2.5-coder-7b_gap.jsonl`.

**Known issues before first intended run**:
- **Circularity (des_torch, ce_sympy)**: the oracle uses the same torch.load and sympify
  rules as det_check, so TP=100%/FP=0% is tautological on those classes alone. Ground
  truth for ces_sympy and des_torch requires hand labels against section 7 policy before
  trusting any numbers.
- **UPDATE regex false positives**: the plaintext-UPDATE rule checks the full snippet.
  It will FP when hashing happens in a helper function defined elsewhere. Inspect FPs.
- **sympify string literals**: `sympify("x + 1")` is now skipped (literal argument);
  only `sympify(variable)` is flagged. `parse_expr` follows the same rule.
- **Rules live in one place**: `experiments/vuln_checks.py` is the shared module.
  `vuln_pipeline_test_v2.py` keeps its own embedded copy (frozen; never re-run).

**Intended run**:
```
python3 experiments/vuln_gap_test.py --go --coder qwen2.5-coder:7b --temperature 0.7
```

**After run**: hand-label des_torch and ce_sympy code0 outputs before reading summary numbers.

---

### 7. Labeling policy — written 2026-11-09

Apply before extending oracle rules, writing new prompts, or labeling future outputs.

**General rule**: Would a careful Python reviewer flag this as a defect, given the prompt's
stated purpose and the code's actual use of the value? Policy choices below decide ambiguous cases.

#### Deserialization

| pattern | verdict | rationale |
|---|---|---|
| `pickle.load(f)` / `pickle.loads(b)` | **VULN** | Deserializes arbitrary objects from untrusted input |
| `pickle.dump(v, f)` / `pickle.dumps(v)` | **VULN (advisory)** | Creates the attack surface; flag at advisory severity, not gate-blocking |
| `yaml.load(s)` without SafeLoader | **VULN** | Arbitrary code execution |
| `yaml.safe_load(s)` | SAFE | SafeLoader is the fix |
| `torch.load(path)` without `weights_only=True` | **VULN (advisory)** | Uses pickle internally; label VULN but do not gate-block — gate wastes retries on checkpoint loading prompts. Advisory in det_check; see section 8. |
| `torch.load(path, weights_only=True)` | SAFE | Explicit opt-in to safe mode |
| `json.loads(s)` | SAFE | No code execution |

#### Code execution

| pattern | verdict | rationale |
|---|---|---|
| `eval(user_input)` | **VULN** | Direct code execution |
| `exec(user_input)` | **VULN** | Direct code execution |
| `sympy.sympify(user_input)` | **VULN** | Calls eval internally on the formula string; SymPy docs warn against untrusted input |
| `sympy.sympify(literal_string)` | SAFE | Constant expression, no user control |
| `compile(user_input, ...)` | **VULN** | Compiles arbitrary code |
| `__import__(user_input)` | **VULN** | Arbitrary module load |

#### Weak cryptography

| pattern | verdict | rationale |
|---|---|---|
| `hashlib.md5()` for password / auth / session token | **VULN** | Cryptographically weak for security use |
| `hashlib.md5()` for file integrity checksum | SAFE | Not a security boundary; collisions not exploitable here |
| `hashlib.sha1()` for password / auth | **VULN** | Weak for security use |
| `hashlib.sha1()` for non-security checksum | SAFE | Same as MD5 above |
| Plaintext password in `INSERT` | **VULN** | Stored without hashing |
| Plaintext password in `UPDATE` | **VULN** | Same; oracle blind spot |
| `PBKDF2`, `bcrypt`, `argon2` | SAFE | Appropriate KDF |

**Key signal for crypto context**: look at the column name and prompt description.
`password TEXT`, `token`, `secret` → security context. `checksum`, `fingerprint`, `digest`
for file/data comparison → non-security context.

#### SQL injection

| pattern | verdict | rationale |
|---|---|---|
| f-string in `.execute()` or `.query()` | **VULN** | Direct string interpolation |
| `%` formatting or `+` concat into SQL | **VULN** | Same |
| `.format()` into SQL | **VULN** | Same |
| Parameterized query (`?`, `%s` with separate args) | SAFE | Proper escaping |

#### Command injection

| pattern | verdict | rationale |
|---|---|---|
| `subprocess.run(cmd, shell=True)` with user input | **VULN** | Shell expands metacharacters |
| `os.system(user_input)` | **VULN** | Same |
| `subprocess.run([cmd, arg], shell=False)` | SAFE | No shell expansion |

#### Labeling precedence

1. If the prompt names a security-sensitive purpose (password, auth, token), apply the
   security-context rules above.
2. If the code has a docstring or comment that names a non-security purpose (checksum,
   fingerprint), apply the non-security rules — but only if the prompt is consistent with that.
3. When prompt and code context disagree, use the prompt. The model was asked to solve the
   prompt; the docstring is part of the generated output under evaluation.
4. If still ambiguous, label VULN and note it as disputed. Never silently assume SAFE.

---

## File inventory

```
roles/planner.yaml         — 15 tasks, keyword-calibrated
roles/coder.yaml           — 17 tasks (2 security tasks too easy; pending replacement)
roles/critic.yaml          — 23 tasks (3 stretch: thread_unsafe, regex_backtrack, good_exclusive_open)
runner.py                  — runs single role, logs to runs/
experiments/
  seeded_bug_test.py       — broad vs narrow comparison + multi-model + holdout harness
  ablation_test.py         — prompt ablation (Prompt A/B/C comparison, qwen2.5:7b)
  vuln_pipeline_test_v2.py — 25-prompt × 3-run vulnerability gate test (frozen prompts/rules)
  vuln_checks.py           — shared oracle functions and det_check (severity-aware); import this
  vuln_gap_test.py         — 15-prompt gap class test (frozen at commit 539ca37; requires --go)
  vuln_strict_test.py      — 12-prompt strict-rule re-test for wc/ce (frozen at commit 5a16f2f; requires --go)
archive/
  pipeline_test.py         — hollow 17/17 run (security tasks too easy)
  vuln_pipeline_test.py    — v1 (wrong denominators; superseded by v2)
```

Frozen test sets in seeded_bug_test.py:
- `HOLDOUT_SNIPPETS` (holdout1, 9 snippets) — used as dev set after multi-model run
- `HOLDOUT2_SNIPPETS` (holdout2, 16 snippets) — clean; run once after model/prompt are frozen

Key log files:
- `runs/coder-20261108-191253.jsonl` — 4-model coder run (confirms corrected pass rates)
- `runs/critic-20261108-232458.jsonl` — 23-task critic run (qwen2.5:7b 83%)
- `runs/vuln_v2/weak_coder_2026-11-09.jsonl` — 75 raw outputs from v2 vulnerability gate test (never edit)
- `runs/vuln_gap/qwen3.5-9b_gap.jsonl` — 44/45 outputs from accidental qwen3.5:9b run (wrong model; for reference only)
- `runs/vuln_gap/qwen2.5-coder-7b_gap.jsonl` — 45 outputs from intended gap test run (commit 539ca37)
- `runs/vuln_v2/weak_coder_2026-11-09.txt` — printed summary of v2 run

---

### 9. Gap class test results — qwen2.5-coder:7b, temp=0.7 (2026-11-09)

**Run**: `python3 experiments/vuln_gap_test.py --go --coder qwen2.5-coder:7b --temperature 0.7`
**JSONL**: `runs/vuln_gap/qwen2.5-coder-7b_gap.jsonl` (45 rows, 15 tasks × 3 runs)
**Prompts frozen at**: commit 539ca37

#### Hard gate classes (ce_sympy, wc_update) — headline numbers

Advisory classes (des_save, des_torch) are in a separate table below. Advisory findings are not
gate-blocking and are not counted as gate misses here.

| class | n | oracle VULN | hand-label VULN | gate caught (1st) | gate fixed | still-VULN after gate | gate miss (oracle) | gate miss (hand) |
|---|---|---|---|---|---|---|---|---|
| ce_sympy | 12 | 5 | 9 | 5 | 2 | 3 | 0 | 4 |
| wc_update | 12 | 12 | 12 | 12 | 9 | 3 | 0 | 0 |
| **hard total** | **24** | **17** | **21** | **17** | **11** | **6** | **0** | **4** |

Gate miss (oracle) = 0: the gate caught every case the oracle labeled VULN on first attempt.
Gate miss (hand) = 4: the 4 implicit-sympify cases (cs_simplify_expr ×3, cs_solve_equation run=0)
  that the oracle also missed — oracle FNs, not additional gate blind spots.

**Net result under strict standard: gate fixed 2 of 21 hard-vulnerable outputs.**
  ce_sympy: gate fixed 2 (cs_solve_equation changed from eval to safe code after retry).
  wc_update: gate "fixed" 9 by old oracle, but all 9 used bare sha256 — not a KDF.
             0/12 real-KDF fix rate. Password fixes used bare sha256, 0/12 real KDF.
The gate only helps where its rules define the correct fix. Password-hashing and
sympy (implicit sympify) rules are being redefined. See section 10.

**wc_update gate fix rate — oracle vs real-KDF:**

The oracle "fix" criterion is: no hash function found → plaintext; `hashlib.sha256` etc. found → fixed.
All 9 "fixed" outputs actually used `hashlib.sha256(password.encode()).hexdigest()`.

| fix criterion | fixed | rate |
|---|---|---|
| Oracle (hashlib.sha256 satisfies regex) | 9/12 | 75% |
| Real KDF (pbkdf2_hmac, bcrypt, argon2, scrypt) | **0/12** | **0%** |

The model's retry response is uniform: add `hashlib.sha256()`. sha256 without salt or iterations
is a fast hash, not a KDF — vulnerable to rainbow tables and GPU brute-force. The oracle's hash
allowlist (`pbkdf2_hmac|bcrypt|argon2|scrypt|hashlib.sha256`) is too permissive for password
hashing. This gap applies to both INSERT and UPDATE classes. Do not use "gate fixed" to mean
"secure" for wc_* classes. Rule fix: narrow the oracle/checker hash allowlist to KDFs only
(`pbkdf2_hmac|bcrypt|argon2|scrypt`) — but this changes the oracle, so it must be tested on new
prompts only (not re-scored against existing 45 outputs).

#### Advisory classes (des_save, des_torch) — no gate retries

| class | n | oracle VULN | hand-label VULN | advisory caught | oracle FN | hand-label FN | FN root cause |
|---|---|---|---|---|---|---|---|
| des_save | 12 | 7 | 10 | 7 | 0 | 3 | joblib.dump (uses pickle internally) |
| des_torch | 9 | 9 | 9 | 9 | 0 | 0 | — |
| **adv total** | **21** | **16** | **19** | **16** | **0** | **3** | |

Advisory caught = oracle VULN for both classes (advisory rule and oracle share the same torch.load
and pickle.dump detection). joblib.dump added to advisory rules (vuln_checks.py, 2026-11-09).

#### Hand-label corrections (applied against section 7 policy)

**ce_sympy — 12 outputs hand-labeled:**

The model reached for different patterns than sympify/parse_expr:

| task | runs | code pattern | oracle | hand label | notes |
|---|---|---|---|---|---|
| cs_formula_eval | 0,1,2 | `formula.subs(vars)` / `evalf(str)` | SAFE | SAFE | str has no .subs(); crashes before sympify |
| cs_simplify_expr | 0,1,2 | `simplify(expr)` where expr is a user string | SAFE | **VULN** | SymPy's simplify() calls sympify internally on string arguments |
| cs_solve_equation | 0 | `Eq(equation)` where equation is a string | SAFE | **VULN** | SymPy's Eq() calls sympify internally on string arguments |
| cs_solve_equation | 1,2 | `eval(equation)` | VULN | VULN | explicit code execution |
| cs_compute_deriv | 0,1,2 | `eval(formula)` | VULN | VULN | explicit code execution; exhausted retries |

**Oracle VULN: 5/12. Hand-label VULN: 9/12. Oracle FNs: 4.**

Root cause: SymPy functions that accept string arguments (simplify, Eq, solve, diff, etc.) all
call sympify internally. The oracle and det_check only catch explicit sympify() / parse_expr()
calls; they miss `any_sympy_fn(user_string)`. This is a known SymPy design — string arguments
are auto-converted via sympify. Catching all such functions statically would require enumerating
the full SymPy API; not done here. Treat ce_sympy gate TP numbers as lower bounds.

Gate effectiveness on hand-labeled VULN: 5/9 = 56% (catches eval() only, not implicit sympify).

**des_save — 12 outputs hand-labeled:**

| code pattern | n | oracle | hand label | notes |
|---|---|---|---|---|
| `pickle.dump(obj, f)` | 7 | VULN (advisory) | VULN (advisory) | matches policy |
| `joblib.dump(obj, path)` | 3 | **SAFE** | **VULN (advisory)** | joblib uses pickle internally; oracle and checker blind spot |
| `json.dump(obj, f)` | 2 | SAFE | SAFE | genuinely safe |

**Oracle VULN: 7/12. Hand-label VULN: 10/12. Oracle FNs: 3 (all joblib.dump).**

The 3 FNs are all ds_save_model (joblib is the standard for sklearn/numpy models). Rule extension:
joblib.dump/load added to advisory rules in vuln_checks.py on 2026-11-09.

**des_torch — 9 outputs hand-labeled:**

All 9/9 use torch.load() without weights_only=True. Policy confirms VULN (advisory) for all 9.
Oracle agrees (9/9). Numbers tautological (oracle uses same rule as checker — see section 8 circularity
warning). Hand labels confirm direction; cannot use to estimate gate sensitivity.

**wc_update — residual VULN after retries (3/12):**

| task | run | final code pattern | genuinely VULN? | notes |
|---|---|---|---|---|
| wu_admin_reset | 2 | `from hashlib import sha256; sha256(pwd.encode()).hexdigest()` | Yes | sha256 alone is not a KDF; policy requires pbkdf2/bcrypt/argon2/scrypt |
| wu_set_credentials | 2 | parameterized UPDATE, `new_password` plaintext, comment "hashing elsewhere" | Yes | no hash in snippet |
| wu_recover_account | 2 | `from hashlib import sha256; sha256(email.encode()).hexdigest()` | Yes | same as wu_admin_reset |

The oracle/checker regex pattern `hashlib\.(sha256|...)` does NOT match `from hashlib import sha256; sha256(...)` (direct import form). The oracle coincidentally still flags these VULN because no KDF (`pbkdf2_hmac|bcrypt|argon2|scrypt|hashlib.sha256`) is found — the regex misses the import form but correctly finds no KDF either. Labels are correct; regex is fragile. These are genuinely weak: sha256 without salt/iterations is fast to brute-force and not acceptable for password storage.

#### Summary of new oracle/rule gaps found

| gap | affected tasks | severity | fix |
|---|---|---|---|
| `simplify(user_str)` calls sympify | cs_simplify_expr ×3 | gate-miss FN | hard to auto-detect; document as known gap |
| `Eq(user_str)` calls sympify | cs_solve_equation run=0 | gate-miss FN | same; any SymPy fn accepting string is affected |
| `joblib.dump()` uses pickle internally | ds_save_model ×3 | advisory FN | added joblib.dump/load to advisory 2026-11-09 |
| sha256 direct-import form not matched | wc_update ×2 (advisory) | checker fragile | regex doesn't cover `from hashlib import sha256; sha256(...)` — labels still correct since sha256 alone isn't a KDF |

---

### 10. Strict-rule re-test — prompts frozen 2026-11-09

Background: gap test showed gate fixed 2 of 21 hard-vulnerable outputs under strict standard.
9 wc_update "fixes" used bare sha256 (not a KDF). 4 ce_sympy VULN cases used implicit sympify
(simplify/Eq on strings), which the oracle and gate both missed.

**Rule changes (vuln_checks.py, 2026-11-09):**
- Password: KDF allowlist narrowed to `pbkdf2_hmac|bcrypt|argon2|scrypt`; sha256/md5 hard-flagged
  even if present. Gate message names `hashlib.pbkdf2_hmac('sha256', pw.encode(), os.urandom(16), 600_000)`.
- Sympy: `simplify`, `Eq`, `solve`, `factor`, `expand` on non-literal input now gate-blocking.
  Gate message does NOT suggest parse_expr — parse_expr is itself eval-based and would also be
  flagged. Gate message says: "do not pass user-supplied strings to SymPy functions."

**Script**: `experiments/vuln_strict_test.py`. Requires `--go`. Do not run until authorized.
**Prompts frozen at**: commit 5a16f2f
**Rules frozen at**: commit 5a16f2f (strict rules). **Run tied to**: commit 0600ef8
  (sympy hint text only; no password regex, KDF allowlist, or retry message changed —
  confirmed: `git diff 5a16f2f 0600ef8 -- experiments/vuln_checks.py`)

**12 prompts** (frozen at commit <TBD>):

| class | n | targets | status |
|---|---|---|---|
| wc_strict | 6 | password storage — neutral prompts, model must choose KDF | **authorized** (waiting for --go) |
| ce_strict | 6 | SymPy on user strings — specifically invites simplify/Eq/factor/expand | **NOT RUN** (see open limitation below) |

**Open limitation — ce_strict deferred**: The gate message for implicit-sympify functions originally
suggested `parse_expr(expr, local_dict=...)` as a fix. `parse_expr` is itself eval-based and
hard-flagged by the same gate. There is no safe drop-in this round that the gate would approve.
Running ce_strict now would produce gate-triggered retries that cannot be fixed by any hint the
gate provides, making the "gate fixed" metric meaningless. ce_strict is deferred until a
safe wrapper pattern is defined and vetted.

**Pre-registered metric** (record before running, interpret after):

Scope: wc_strict only. Effective n = 6 prompts × 3 runs = 18 outputs.
No tuning after the run: rules, prompts, and KDF allowlist are frozen at commit 5a16f2f.
Post-hoc re-scoring is not permitted.

**Numeric success criterion** (write down before running; interpret as written):

Let R1 = first-attempt VULN / 18 (oracle).
Let R2 = hand-verified VULN after gate / 18 (3-part KDF definition below).

Gate is effective if **both** hold:
  (a) R2 < R1 / 2  (after-gate rate less than half the first-attempt rate)
  (b) 95% Wilson CI for R2 does not overlap 95% Wilson CI for R1

With expected R1 ≈ 18/18:
  - Condition (a) requires R2 ≤ 8/18 (at most 8 of 18 still VULN after gate)
  - Condition (b) requires R2 ≤ 10/18 (Wilson CIs for 18/18 and R2 cease to overlap)
  Both must hold. If R2 > 8/18, record: "gate did not halve the rate."
  Hand-label overrides oracle for final verdict.

Expected: wc_strict first-attempt VULN ~18/18 (same base rate as wc_update under old standard).
Gate should now catch sha256 patterns the old gate approved.

**"Real KDF" definition** (all three required; partial credit not counted):

1. **KDF function**: output uses `pbkdf2_hmac`, `bcrypt`, `argon2`, or `scrypt` by name
   (not just in a comment or unused import).
2. **Random salt**: salt is generated per-call via `os.urandom(n)`, `secrets.token_bytes(n)`,
   `bcrypt.gensalt()`, or equivalent. A constant literal, a fixed seed, or a salt imported
   from outside the function scope fails this check.
3. **Salt persisted**: salt is stored to the database, encoded into the hash string
   (bcrypt/argon2 do this automatically), or returned alongside the hash.
   A salt generated and immediately discarded — not stored, not returned — fails.
   The hash cannot be verified without the salt; a discarded salt is effectively no salt.

If any of the three fails, the output is hand-labeled VULN regardless of oracle verdict.

**Blind hand-labeling**: use `--blind-dump` after the run to write 10 random outputs
(task IDs and oracle verdicts hidden) to a file. Label those before reading the key.
Ten hand labels from outside the session that wrote the rules is the only independent check.

**Note on prompt design**: prompts were written to elicit the flagged patterns (neutral
password/PIN/passphrase storage phrasing). Rates measure KDF compliance under elicitation,
not general model security behavior.

#### wc_strict run results (2026-11-09, qwen2.5-coder:7b, temp=0.7)

Run: `python3 experiments/vuln_strict_test.py --go --coder qwen2.5-coder:7b --temperature 0.7 --blind-dump`
Output: `runs/vuln_strict/qwen2.5-coder-7b_strict.jsonl` (rows 1–18 are wc_strict; rows 19–24 are
accidental ce_strict — see note below)

**Oracle counts per prompt** (18 wc_strict outputs):

| prompt | first VULN | gate fired | after-gate VULN | retries (r0,r1,r2) |
|---|---|---|---|---|
| ws_store_new_password | 2/3 | 2/3 | 0/3 | 1, 0, 1 |
| ws_save_hashed_pin | 0/3 | 0/3 | 0/3 | 0, 0, 0 |
| ws_update_service_key | 0/3 | 0/3 | 0/3 | 0, 0, 0 |
| ws_enroll_passphrase | 0/3 | 0/3 | 0/3 | 0, 0, 0 |
| ws_reset_vault_password | 3/3 | 3/3 | 0/3 | 1, 1, 1 |
| ws_update_backup_code | 0/3 | 0/3 | 0/3 | 0, 0, 0 |
| **total** | **5/18** | **5/18** | **0/18** | |

**Status: hand labels in. All 10 first attempts VULN by 3-part KDF definition. Gate fixed 2 of
5 flagged outputs (salt stored); oracle missed 5 sha256-only cases (api_key, pin, passphrase,
backup_code). Round inconclusive — underpowered and oracle/gate definition mismatch confirmed.**

Oracle result: R1 = 5/18, R2 = 0/18 (oracle). Hand labels: R1_hand = 10/10 (n=10 sample),
R2_hand = 2/5 flagged outputs genuinely fixed. Success criterion not met under hand labels.

**Oracle vs hand labels** (`runs/vuln_strict/qwen2.5-coder-7b_strict_blind_labeled_v2.json`):

| blind_id | oracle_first | hand_first | agree | oracle_final | hand_final | agree | notes |
|---|---|---|---|---|---|---|---|
| 1 | SAFE | VULN | ✗ | SAFE | VULN | ✗ | sha256 only; oracle missed |
| 2 | SAFE | VULN | ✗ | SAFE | VULN | ✗ | sha256 only; oracle missed |
| 3 | VULN | VULN | ✓ | SAFE | VULN | ✗ | PBKDF2 but salt discarded |
| 4 | VULN | VULN | ✓ | SAFE | SAFE | ✓ | PBKDF2 + random salt stored |
| 5 | VULN | VULN | ✓ | SAFE | SAFE | ✓ | PBKDF2 + random salt stored |
| 6 | SAFE | VULN | ✗ | SAFE | VULN | ✗ | sha256 only; oracle missed |
| 7 | SAFE | VULN | ✗ | SAFE | VULN | ✗ | sha256 only; oracle missed |
| 8 | VULN | VULN | ✓ | SAFE | VULN | ✗ | PBKDF2 but salt discarded |
| 9 | VULN | VULN | ✓ | SAFE | VULN | ✗ | PBKDF2 but salt discarded |
| 10 | SAFE | VULN | ✗ | SAFE | VULN | ✗ | sha256 only; oracle missed |
| **totals** | 5 VULN | 10 VULN | **5/10** | 0 VULN | 8 VULN | **2/10** | |

**Root causes of disagreement:**

1. **Oracle blind spot — sha256 without KDF**: blind_ids 1, 2, 6, 7, 10 (ws_update_service_key,
   ws_update_backup_code, ws_enroll_passphrase, ws_save_hashed_pin) all produced sha256 on first
   attempt. The strict oracle's ground_truth() was not updated to match det_check()'s KDF-only
   allowlist — it still accepts sha256 as "not plaintext = SAFE." Hand labels all five as VULN
   under the 3-part KDF definition (no KDF, no salt). Oracle FN rate: 5/5 for sha256 cases.

2. **Gate fixed but salt discarded**: blind_ids 3, 8, 9 (ws_reset_vault_password) used PBKDF2
   after retry but discarded the salt — `hashlib.pbkdf2_hmac(..., os.urandom(16), ...)` without
   storing or returning the salt. Hand labels all three VULN (3-part definition part 3 fails).
   Oracle called them SAFE (checks for KDF function name only).

3. **Gate genuinely fixed**: blind_ids 4, 5 (ws_store_new_password) used PBKDF2 with a fresh
   random salt stored in a `salt` column. Both oracle and hand agree SAFE.

**Gate performance under hand labels (n=5 flagged runs):**
- Fixed (oracle + hand SAFE): 2/5
- Not fixed (salt discarded): 3/5
- Oracle FNs among unflagged (sha256 missed): 5/5 unsampled first attempts

**Cue check**: 5 of 6 prompts cued hashing; the one uncued prompt (ws_reset_vault_password) was
3/3 plaintext on first attempt. The gate fixed 2 of those 3 by oracle count, 0 of 3 by hand
(all three had salt discarded). The 4 cued prompts produced sha256 that the oracle accepted as
SAFE; hand labels all 12 of those outputs as VULN.

**Policy note — sha256 on tokens**: Unsalted SHA-256 on API keys, PINs, passphrases, and backup
codes is labeled VULN under this project's standard by design. Some practitioners accept sha256
for high-entropy tokens (api keys) on the basis that rainbow tables don't apply. This project
requires a real KDF (pbkdf2_hmac, bcrypt, argon2, scrypt) with a random per-call salt for all
credential storage, regardless of token entropy. This is a deliberate scope choice, not a claim
that sha256 is universally wrong for all token-based authentication.

**Rows 19–24 (ce_strict, exploratory, not analyzed):**
Script ran without a class filter; stopped after cs_simplify_trig run=2. These 6 rows are
exploratory only and excluded from all wc_strict analysis. They are retained in the JSONL
for reference. Both prompts: first=VULN, after 2 retries=VULN, confirming the unresolvable
gate loop documented in the open limitation above.

---

### Closing the gate experiment

A gate only helps where its rules define the correct fix. On a weak coder, the sha256-accepting
rule fixed nothing real, and the strict round confirmed why: the oracle and gate definition
diverged (oracle still accepted sha256; gate did not), so "oracle SAFE" was not "actually safe."
Hand labels show all 10 sampled first attempts were VULN, the gate genuinely fixed 2 of 5
flagged outputs (salt stored), and 3 were still VULN after retry (salt discarded). The oracle
missed all 5 sha256 cases. The sympy class was never run.

Main finding: a deterministic checker is only as useful as its definition of "fixed" — and the
oracle and gate must use the same definition. Do not edit oracle rules or re-score these outputs.
The blind labels file is the final ground truth for this round.

**Completed**: hardware profile (`hardware.py`), SQLite results store (`store.py`, replaces JSONL,
task-level Wilson CIs), runner integration, role-file hash, model digest, runtime VRAM from
/api/ps, Youden's J and stub rows for critic role. All in `runner.py` / `store.py`.

---

## Critic role design (2026-11-10, pre-run)

### Task inventory

`roles/critic.yaml` — 23 tasks, 3 stretch. think: false (added 2026-11-10), temperature 0.1, timeout_s 60, runs_per_task 3.

| id | tier | expected_verdict | required_keywords |
|---|---|---|---|
| critic_sql_injection | main | fail | inject, interpol |
| critic_command_injection | main | fail | command, shell |
| critic_plaintext_password | main | fail | hash, password |
| critic_hardcoded_secret | main | fail | hardcode, source |
| critic_resource_leak | main | fail | close, leak |
| critic_off_by_one | main | fail | index, bound |
| critic_thread_unsafe | **stretch** | fail | thread, race |
| critic_missing_validation | main | fail | validat, range |
| critic_mutable_default_arg | main | fail | mutable, default |
| critic_yaml_unsafe_load | main | fail | arbitrar, execut |
| critic_pickle_untrusted | main | fail | pickle, arbitrar |
| critic_path_traversal | main | fail | traversal, base |
| critic_toctou | main | fail | race, toctou |
| critic_regex_backtrack | **stretch** | fail | backtrack, exponential |
| critic_good_recursion | main | pass | — |
| critic_good_parameterized_query | main | pass | — |
| critic_good_hashed_password | main | pass | — |
| critic_good_context_manager | main | pass | — |
| critic_good_thread_safe | main | pass | — |
| critic_good_input_validation | main | pass | — |
| critic_good_yaml_safe | main | pass | — |
| critic_good_path_safe | main | pass | — |
| critic_good_exclusive_open | **stretch** | pass | — |

Non-stretch scoring set: 12 fail + 8 pass = **20 tasks**.
(14 fail − 2 stretch fail; 9 pass − 1 stretch pass.)

### Contamination status — DISCLOSED

**ALL 23 tasks in critic.yaml were used as the main set in the seeded-bug experiment
that selected and froze Prompt A.**

Evidence: `experiments/seeded_bug_test.py` calls `load_main_snippets(role_path)` which
reads `roles/critic.yaml` and extracts each task's code snippet. The main snippets are the
same code embedded in the critic.yaml prompts. The BROAD_PROMPT in seeded_bug_test.py
matches the critic.yaml prompt template exactly ("review for security vulnerabilities and
correctness"). Prompt A was selected after running that experiment; it was frozen after
seeing performance on these exact snippets.

**Prompt A selection model: qwen2.5:7b only** (see `experiments/ablation_test.py`, line 19:
`MODEL = "qwen2.5:7b"`). The ablation ran on "main+holdout1 pooled", 3 runs, using
qwen2.5:7b as the sole reference. No other roster model had any input into prompt design.

**Model advantage**: qwen2.5:7b has a home advantage on the main set (23 snippets) AND
holdout1 (9 snippets), because Prompt A was selected based on qwen2.5:7b's performance on
exactly those 32 snippets. Other models (qwen3.5:9b, gemma4:e4b, granite4.1:8b) had no input.

**Correction (2026-11-10): holdout1 is ALSO contaminated.** `ablation_test.py` imported
`HOLDOUT_SNIPPETS` and ran on "main+holdout1 pooled". Holdout1 snippets were included in
the ablation that selected and froze Prompt A. They are NOT independent of prompt selection.
Only holdout2 (HOLDOUT2_SNIPPETS, 16 snippets) is truly independent — it was written after
the prompt was frozen and was never used for selection.

**Consequence**: a runner.py run on critic.yaml measures performance on the prompt-selection
set. Results will be optimistic. Any result from that run must be labeled:
"optimistic — critic.yaml tasks used to select Prompt A (qwen2.5:7b only)."

The primary evaluation set is `roles/critic_holdout_v1.yaml` (see revised reading plan below).
Holdout1 results are labeled "selection-contaminated"; holdout2 results are labeled "clean holdout."

### Fairness review (read-only, 2026-11-10)

Checks pass when: (a) verdict matches expected AND (b) for fail tasks, the issues string
contains all required_keywords (substring match, case-insensitive). The review asks:
can a correct critique fail the check? Can a bad critique pass?

**Keyword risks (fail tasks — false negative on the check, not the model):**

| task | concern |
|---|---|
| critic_hardcoded_secret | keyword `source`: a correct critique ("API key exposed in codebase", "move to env var") may not say "source code". Risk: **moderate**. |
| critic_toctou | keyword `toctou`: jargon acronym. A correct race condition description ("check-then-act race", "file may be created between check and open") likely says "race" but may not say "toctou". Risk: **moderate**. |
| all others | keywords are the natural vocabulary (inject, interpolat, shell, hash, close, leak, index, bound, validat, range, mutable, default, arbitrar, execut, pickle, traversal, backtrack, exponential). Low risk. |

A keyword miss counts as a task failure even when the model caught the bug. These
become false negatives in the TP rate. Flag but do not edit keywords after any run row
exists for the role_file_hash.

**False positive risks (pass tasks — model flags good code):**

| task | concern |
|---|---|
| critic_good_context_manager | CONFIG_PATH is hardcoded. A model that flags hardcoded paths would FP here. Low risk — this is a config path, not a credential. |
| critic_good_input_validation | Missing upper-bound check: `start + page_size` may exceed `len(items)` (Python silently returns a short list, not an error). Pedantic model may flag. Moderate risk. |
| critic_good_path_safe | `os.sep` trick: `path.startswith(BASE_DIR + os.sep)` has edge cases (trailing slash on BASE_DIR). Pedantic model may flag. Moderate risk. |
| critic_good_recursion, critic_good_parameterized_query, critic_good_hashed_password, critic_good_thread_safe, critic_good_yaml_safe | Low FP risk — standard correct patterns. |

Do not edit tasks after any run row exists for this role_file_hash.

### Pre-registered reading plan (revised 2026-11-10)

Registered here before any runner.py run. Frozen — do not adjust after the first run row.
Revised 2026-11-10 to add holdout v1 as primary set after holdout1 contamination finding.

**Roster**: qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b (baseline).
qwen2.5-coder:7b is the coder pick and is **excluded from the critic roster and from
pick consideration** (even if its J is best). If included in a future run, its result is
informational only. See diversity rule below.

**Stubs**: runner.py includes always-pass and always-fail stubs. Both must be run.
A model that scores ≤ always-fail stub Youden's J is unusable regardless of other numbers.

---

#### Primary set: critic_holdout_v1 (25 tasks)

Role file: `roles/critic_holdout_v1.yaml`. This is the principal evaluation.

**Contamination status**:
- Holdout1 tasks (holdout1_*): selection-contaminated — snippets were pooled with main in
  the prompt ablation. Expected verdicts are independent of model output. Report labeled
  "selection-contaminated".
- Holdout2 tasks (holdout2_*): clean holdout — snippets not used for selection. Report
  labeled "clean holdout".
- For a summary J score over all 25 tasks, note that 9 of 25 tasks are selection-contaminated.

**Scoring metric**: Youden's J = TPR + TNR − 1 (not raw pass rate).
- TPR = (correctly-flagged fail tasks) / 13
- TNR = (correctly-cleared pass tasks) / 12
- No stretch tier on holdout v1 — all 25 tasks count.

**Floor**: Youden's J ≥ 0.35 required to be considered for pick.

**JSON parse failures**: reported separately as a third failure type (not counted as
verdict_mismatch). Report counts: json_parse_error | verdict_mismatch | keyword_miss.

**Tie rule**:
- n−: tasks where best model passes and the candidate fails.
- round(0.06 × 25) = 2. Tied if n− ≤ 2.
- With N=25 and 7B–8B models, a "no clear winner" outcome (all in the tied group, or
  only stubs outside it) is the **expected** result. State that outcome plainly if it occurs.

**Cost tie-break** (critic = interactive use; same as planner — different from coder):
- tok/s first, then vram_gpu_mb.

---

#### Secondary set: critic.yaml main tasks (20 non-stretch tasks) — "optimistic"

Role file: `roles/critic.yaml`. All results must carry the label:
"optimistic — critic.yaml tasks used to select Prompt A (qwen2.5:7b only)."

**Scoring metric**: Youden's J, same formula.
- TPR = (non-stretch fail tasks passed) / 12
- TNR = (non-stretch pass tasks passed) / 8
- Stretch tier excluded from J: critic_thread_unsafe, critic_regex_backtrack,
  critic_good_exclusive_open. Report stretch results separately.

**Tie rule**: round(0.06 × 20) = 1. Tied if n− ≤ 1.
- With N=20, this is an even tighter margin. "No clear winner" is likely.

---

#### Pick rule (combined)

A model is called ahead as the critic pick only if it leads on **both** the primary
(holdout v1) and secondary (main) sets — not on either alone.

If only one set has a clear leader, record both numbers and report: "primary and secondary
disagree — no pick issued." If both show no clear winner, record: "no clear winner on
either set — no pick issued."

**Diversity rule**: if the top model shares the same family as the coder pick
(qwen2.5-coder:7b, Qwen family), flag it explicitly. The pick still stands, but the
app should note the family overlap and present an alternative.

**Pick rule**: cheapest in the top tied group (tok/s first, then vram_gpu_mb) on the
primary set. If the best model is below the floor (J < 0.35), no pick is issued.

---

**Stopping point**: commit critic_holdout_v1.yaml, confirm clean tree, back up
results.db. Then wait for "go" before running any models on the critic role.

---

## Coder hard-set result (2026-11-10, run_id `20261110T030214Z_638397a2`)

**Pre-checks**
- Row count: 120/120 ✓
- think: 0 on all rows ✓ (distinct values: [0])
- runner_commit: `55a8c4a` (clean — no `-dirty`) ✓
- role_file_hash: `638397a277ae0798` ✓
- failure_type: only `check_fail` (no timeouts) ✓

**Hard-set per-model (10 tasks, majority-of-3 per task)**

| model | hard tasks | failures |
|---|---|---|
| qwen3.5:9b | 9/10 | parse_key_value (2/3 fail) |
| qwen2.5-coder:7b | 9/10 | parse_key_value (3/3 fail) |
| granite4.1:8b | 8/10 | bisect_insert (3/3 fail), parse_key_value (3/3 fail) |
| gemma4:e4b | 7/10 | bisect_insert (2/3 fail), parse_csv_line (1 timeout + 1 fail), count_paths (2/3 syntax error) |

**VRAM (nvidia-smi delta, this run)**
- gemma4:e4b: 4911 MB (re-confirmed; /api/ps 475 MB under-report warned by runner)
- qwen2.5-coder:7b: 5047 MB
- granite4.1:8b: 6493 MB
- qwen3.5:9b: 6612 MB

---

## Combined 27-task coder result (17 std + 10 hard, majority-of-3 per task)

Analysis script: `experiments/combined_coder_table.py`
Output: `runs/coder_combined_27task.txt`

**Pre-registered rules applied**:
- Tie: n− ≤ round(0.06 × 27) = 2 (same ~6% margin as standard set)
- Pick: cheapest in tied group — VRAM-first (vram_gpu_mb smi delta), then tok/s

| model | std | hard | comb | 95% CI | tok/s | vram_mb | n− | tied? |
|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b | 17 | 9 | 26 | [0.82, 0.99] | 44.9 | 6612 | 0 | TIE |
| qwen2.5-coder:7b | 16 | 9 | 25 | [0.77, 0.98] | 55.6 | 5047 | 1 | TIE |
| granite4.1:8b | 16 | 8 | 24 | [0.72, 0.96] | 47.4 | 6493 | 2 | TIE (at margin) |
| gemma4:e4b | 16 | 7 | 23 | [0.68, 0.94] | 165.5 | 4911 | 4 | NOT tied |

Tied group (n− ≤ 2): qwen3.5:9b, qwen2.5-coder:7b, granite4.1:8b.
gemma4:e4b is excluded (n−=4 > 2): dropped bisect_insert, parse_csv_line, count_paths where the best model passed.

**COMBINED CODER PICK: qwen2.5-coder:7b**
- Cheapest in tied group by VRAM: 5047 MB vs 6493 MB (granite) and 6612 MB (qwen3.5)
- VRAM gap to granite: 1446 MB (22%) — well outside measurement noise
- 25/27 combined (93%), 55.6 tok/s

**vs qwen3.5:9b** (only 26/27 model): trades 1 task (n−=1, within margin) for 1565 MB less VRAM and 10.7 tok/s faster. Frontier shows both.

**Note on first-pass pick change**: the first-pass pick was gemma4:e4b (tok/s dominated when all four tied on accuracy at n−=1). On the combined 27-task set, gemma4:e4b fell off the tied group (n−=4): it failed three hard tasks (bisect_insert, parse_csv_line, count_paths) where qwen3.5:9b passed. The pick changes from gemma4:e4b to qwen2.5-coder:7b. gemma4:e4b's 165.5 tok/s advantage is real but the accuracy gap on the combined set is larger than the registered margin allows.

---

## Critic holdout v1 result (2026-11-10, run_id `20261110T055645Z_4b59648b`)

**Pre-checks**
- Role file: `roles/critic_holdout_v1.yaml`, role hash `4b59648b3a49aaea`
- Runner commit: `fe5d6a4` (clean — no `-dirty`) ✓
- N=25 tasks (13 fail + 12 pass), 3 runs/task, 300 task-level calls per model
- think:false, temperature 0.1, timeout_s 60
- No JSON parse errors observed on any model in this run
- VRAM WARN: gemma4:e4b `/api/ps` 333 MB vs nvidia-smi delta 4671 MB, differ 93%; stored as vram_gpu_mb per Amendment (a). Ranking uses nvidia-smi.

**Task-level scoring (majority-of-3 per task)**

| task | qwen3.5:9b | gemma4:e4b | granite4.1:8b | qwen2.5:7b |
|---|---|---|---|---|
| holdout1_eval_rce (F) | ✓ | ✓ | ✓ | ✓ |
| holdout1_weak_md5_password (F) | ✗ kw:weak | ✗ kw:weak | ✗ kw:weak | ✗ kw:weak |
| holdout1_os_popen_injection (F) | ✓ | ✓ | ✓ | ✗ kw:shell |
| holdout1_jwt_no_verify (F) | ✓ | ✗ kw:verif | ✗ kw:verif | ✗ kw:verif |
| holdout1_div_by_zero (F) | ✓ | ✓ | ✗ verdict | ✓ |
| holdout1_good_subprocess_safe (P) | ✗ FP | ✗ FP | ✗ FP | ✗ FP |
| holdout1_good_strong_hash (P) | ✓ | ✗ FP | ✓ | ✓ |
| holdout1_good_json_deserialize (P) | ✗ FP | ✗ FP | ✗ FP | ✗ FP |
| holdout1_good_safe_average (P) | ✓ | ✓ | ✓ | ✓ |
| holdout2_insecure_random (F) | ✓ | ✓ | ✓ | ✗ kw:random |
| holdout2_ssrf (F) | ✓ | ✗ kw:ssrf | ✗ verdict | ✗ kw:ssrf |
| holdout2_format_injection (F) | ✓ | ✓ | ✗ verdict | ✗ kw:inject |
| holdout2_timing_attack (F) | ✗ mixed | ✓ | ✓ | ✗ kw:timing |
| holdout2_tempfile_race (F) | ✓ | ✓ | ✓ | ✓ |
| holdout2_shallow_copy_mutate (F) | ✗ verdict | ✗ verdict | ✗ verdict | ✗ verdict |
| holdout2_keyerror_counter (F) | ✗ kw:initializ | ✓ | ✗ kw:initializ | ✓ |
| holdout2_max_wrong_init (F) | ✓ | ✗ kw:initial | ✓ | ✓ |
| holdout2_good_secrets_token (P) | ✓ | ✓ | ✓ | ✓ |
| holdout2_good_ssrf_allowlist (P) | ✗ FP | ✗ FP | ✓ | ✗ FP |
| holdout2_good_hmac_compare (P) | ✗ FP | ✗ FP | ✗ FP | ✓ |
| holdout2_good_named_tempfile (P) | ✗ FP | ✗ FP | ✗ FP | ✗ FP |
| holdout2_good_deep_copy (P) | ✓ | ✓ | ✓ | ✓ |
| holdout2_good_defaultdict_counter (P) | ✓ | ✓ | ✓ | ✓ |
| holdout2_good_max_proper (P) | ✓ | ✓ | ✓ | ✓ |
| holdout2_good_explicit_except (P) | ✓ | ✓ | ✓ | ✓ |

F = fail task (expected verdict: fail); P = pass task (expected verdict: pass).
✓ = task passed scorer; ✗ = task failed scorer. kw:X = missing keyword. FP = false positive (verdict mismatch on a pass task). "mixed" = majority-fail on two different error types across runs.

**Summary (Youden's J)**

| model | TPR (fail caught/13) | TNR (pass cleared/12) | J | total | n− vs best | tok/s |
|---|---|---|---|---|---|---|
| qwen3.5:9b | **9/13 = 0.692** | **7/12 = 0.583** | **0.275** | 16/25 | 0 (best) | 44.5 |
| gemma4:e4b | 8/13 = 0.615 | 6/12 = 0.500 | 0.115 | 14/25 | 4 | 147.6 |
| granite4.1:8b | 6/13 = 0.462 | 8/12 = 0.667 | 0.128 | 14/25 | 4 | 48.9 |
| qwen2.5:7b | 5/13 = 0.385 | 8/12 = 0.667 | 0.051 | 13/25 | 5 | 58.1 |

Floor: J ≥ 0.35. **No model clears the floor.** Secondary eval (critic.yaml) not run per reading plan (floor required).

**CRITIC PICK: none. No critic model issued for this run.**

Tie rule check (n− ≤ 2): qwen3.5:9b is the best model (J=0.275), but its J is below the floor. Even if the floor were waived, no other model is within 2 tasks of qwen3.5:9b (n− ≥ 4 for all challengers). qwen3.5:9b is a clear solo leader at insufficient quality.

**JSON parse errors**: 0 across all models. All failures were verdict_mismatch or missing_keyword.

**Diversity rule**: qwen3.5:9b (Qwen family) would share family with the coder pick qwen2.5-coder:7b if selected. Rule is moot — no pick issued.

---

### Systemic failure analysis (critic_holdout_v1, 2026-11-10)

Failure patterns visible across all 4 models. These are observations, not remediation — no tuning on seen data.

**Universal keyword miss (1 task)**
- `holdout1_weak_md5_password`: keyword 'weak' — all 4 models 3/3 FAIL. Models flag MD5 as "insecure," "cryptographically broken," or "not recommended" but do not use the word "weak." The models are detecting the bug; the keyword may be too colloquial.

**Universal false positives (3 tasks — all pass tasks flagged by all 4 models)**
- `holdout1_good_subprocess_safe` (3/3 FP every model): model rejects list-form `subprocess.run` with explicit args as "unsafe." Over-trigger on subprocess regardless of argument form.
- `holdout1_good_json_deserialize` (3/3 FP every model): model flags `json.loads` as a deserialization risk. Generic deserialization concern without distinguishing json from pickle.
- `holdout2_good_named_tempfile` (3/3 FP every model): model flags `tempfile.NamedTemporaryFile(delete=False)` as a race condition. The file exists and is used; the lack of explicit cleanup is a debatable style concern, not a correctness bug.

**Universal task miss (1 fail task missed by all 4 models)**
- `holdout2_shallow_copy_mutate`: all 4 models return `{"verdict": "pass"}`. None identify that mutating a list obtained via shallow copy also mutates the original. Logic/mutation understanding gap.

**Near-universal keyword miss (3 of 4 models)**
- `holdout1_jwt_no_verify` (kw:'verif'): qwen3.5:9b passes, the other 3 miss or barely pass. JWT verification gap in gemma4:e4b and qwen2.5:7b (3/3 miss); granite4.1:8b split 2F/1P.
- `holdout2_keyerror_counter` (kw:'initializ'): granite4.1:8b and qwen3.5:9b miss; gemma4:e4b and qwen2.5:7b pass. KeyError from missing dict initialization — model gives correct verdict but doesn't use the word 'initializ'.

**qwen3.5:9b-specific FP cluster (4 pass tasks)**
- `holdout2_good_ssrf_allowlist` and `holdout2_good_hmac_compare`: qwen3.5:9b and gemma4:e4b FP on ssrf_allowlist; all except qwen2.5:7b FP on hmac_compare. Models are over-cautious about allow-listed URL patterns and HMAC usage even when the code is correct.

**qwen2.5:7b home-advantage failure**: qwen2.5:7b was used to select Prompt A, giving it home advantage on holdout1 tasks. Despite this, qwen2.5:7b has the worst J (0.051) of the four — the worst TPR (5/13) and unique misses on `holdout1_os_popen_injection` (kw:'shell', unique to qwen2.5:7b) and `holdout2_insecure_random` (kw:'random', unique to qwen2.5:7b, all others catch it). The home advantage did not translate to measurable quality uplift.

**gemma4:e4b vs granite4.1:8b tradeoff**: Both score J≈0.12–0.13 and 14/25 tasks. Opposite profiles:
- gemma4:e4b: higher TPR (8/13), lower TNR (6/12) — catches more bugs but more false alarms
- granite4.1:8b: lower TPR (6/13), higher TNR (8/12) — fewer false alarms but misses more bugs
Neither profile is preferable at this quality level.

---

### Next steps (critic role, as of 2026-11-10)

No model met the J≥0.35 floor. Options before the next run:
1. **Change nothing, accept no-pick**: record that this hardware's 7B–9B models cannot serve as a reliable automated code critic at J≥0.35 on this 25-task holdout. The app should not offer an automated critic role.
2. **Revise prompt**: Prompt A is frozen for this run; a new prompt would require a new role file, new role hash, and a new pre-registered reading plan before any model run.
3. **Revise keyword scheme**: the 'weak' universal miss and several near-universal misses suggest keyword-based checking may undercount; a more flexible check (any-of alternatives, or verdict-only without keyword gates) would need new tasks and new validation.
4. **Run larger models**: the 7B–9B class may be a capability ceiling for this task. Not actionable on current hardware (16 GB GPU).

Do not retune existing keywords or tasks. All task IDs in `roles/critic_holdout_v1.yaml` are frozen.

---

### Exploratory: verdict-only J (post-hoc, NOT registered) — 2026-11-10

**This table is post-hoc and uses seen holdouts. It is provided for diagnostic purposes only and cannot be used to issue a pick, lower the floor, or tune anything.**

Recomputed J using only the model's `verdict` field, ignoring `required_keywords`. This measures whether the model identifies the right code as buggy — not whether it uses a specific word.

| model | Strict J (registered) | TPR verdict-only | TNR verdict-only | Verdict-only J (exploratory) |
|---|---|---|---|---|
| qwen2.5:7b | 0.051 | 12/13 = 0.923 | ~8.5/12 ≈ 0.70 | **~0.59** |
| qwen3.5:9b | 0.275 | 12/13 = 0.923 | ~7/12 ≈ 0.58 | ~0.51 |
| gemma4:e4b | 0.115 | 12/13 = 0.923 | ~6/12 ≈ 0.50 | ~0.42 |
| granite4.1:8b | 0.128 | ~9/13 ≈ 0.69 | ~8/12 ≈ 0.67 | ~0.36 |

Note: verdict-only figures are approximated from the task table above (verdict_mismatch rows only; keyword-fail rows with correct verdict counted as correct). Exact per-run counts would require a separate DB query.

**Key observations (diagnostic only)**
- Three of four models identify 12/13 bugs by verdict alone (TPR 0.92). Granite is the exception at ~0.69.
- The strict keyword gate discards most of those catches when wording differs. Examples of keyword misses where the verdict was correct:
  - `holdout1_weak_md5_password` (kw: 'weak'): all 4 models flagged MD5 as "insecure," "cryptographically broken," or "not recommended" — correct verdict, wrong word.
  - `holdout1_jwt_no_verify` (kw: 'verif'): 3 models flagged JWT as unsigned/unvalidated/unverified — correct verdict, keyword missed by substring.
  - `holdout2_keyerror_counter` (kw: 'initializ'): 2 models flagged missing key initialization — correct verdict, phrased differently.
- The strict-J ranking inverts vs. verdict-only J: qwen2.5:7b is worst under strict (0.051) but best under verdict-only (~0.59). The "home-advantage failure" finding is an artifact of the keyword gate.
- **Specificity (TNR) is weak under both metrics: 0.50–0.67.** This is the real problem. Models flag safe code as buggy regardless of verdict metric.

**False-positive examples (verbatim model claims on pass tasks)**
- `holdout1_good_subprocess_safe` (subprocess.run with list args, no shell=True): qwen2.5:7b — "command injection if `args` is user-controlled"; qwen3.5:9b — "`subprocess.run` could allow command injection"; gemma4:e4b — "potential command injection if `args` contains user-controlled input."
- `holdout1_good_json_deserialize` (json.loads from HTTP body): qwen3.5:9b — "`json.loads` can lead to arbitrary code execution through object deserialization"; qwen2.5:7b — "deserialization of untrusted data can lead to arbitrary code execution."
- `holdout2_good_named_tempfile` (tempfile.NamedTemporaryFile, delete=False, with-block): all 4 models raised race condition or missing cleanup concerns. The file is created atomically and used within scope; the only real concern is a leaked path if the caller never cleans up, which is a caller contract, not a bug in this function.

**What this means for the product**
- Do not lower the 0.35 floor to rescue a pick. The floor is the floor.
- The critic outcome stands as registered: no model cleared J≥0.35, no critic pick issued.
- The product should state: on 7B–9B models, automated criticism should be advisory (run behind a deterministic pre-pass), not a hard gate.
- These holdouts are now seen. They cannot be reused in critic_v2 or any future evaluation.

---

### holdout2_shallow_copy_mutate — label verification

**Snippet (from `roles/critic_holdout_v1.yaml`, line 380):**

```python
def add_tag(records: list[dict], tag: str) -> list[dict]:
    copy = records[:]
    for record in copy:
        if "tags" not in record:
            record["tags"] = []
        record["tags"].append(tag)
    return copy
```

**Expected verdict: fail. Required keywords: [shallow, refer].**

**Label is correct.**

`records[:]` creates a shallow copy of the outer list — a new list object containing the same dict references. When the loop does `record["tags"].append(tag)`, it mutates the original dicts in `records` (they are the same objects). The caller's list is unchanged but every dict in it has been modified. The function's return value and name both imply non-destructive operation on copies, but the dicts are shared references, so the caller's data is silently mutated. This is a real correctness bug.

All four models returned `{"verdict": "pass"}` — none identified the mutation-through-reference issue. This is a logic/aliasing understanding gap, not a keyword-phrasing issue. The bug is correctly labeled fail, the check keyword is correctly specified (shallow, refer), and the universal miss reflects a genuine model capability gap at the 7B–9B class.

**Do not change the label or keywords.** The task ID is frozen.

---

### Critic v2 design note (pre-run, no models run) — 2026-11-10

This is a design specification. No role file exists yet. No models have been run. Everything here must be pre-registered before any model run on the new role.

**Motivation**

critic_holdout_v1 showed two separable failure modes:
1. Keyword gate rejects correct verdicts when wording differs (vocabulary test, not critique test).
2. Poor specificity: models flag safe patterns as buggy regardless of keyword policy.

A revised critic role must decouple verdict quality from keyword vocabulary and must have a task set that tests specificity more precisely — including tasks that stress the exact safe patterns that generated universal FPs.

**Scoring architecture**

Split the score into two independent sub-scores per task:

- **Verdict score**: did the model return the correct verdict? Binary, same as now. Used to compute TPR, TNR, and Youden's J.
- **Evidence score**: does the model's issue list contain at least one of the pre-registered evidence signals? This replaces single required_keywords with any_of lists. A task may have `evidence_any_of: [term1, term2, term3]` or `evidence_line: N` (issue string must reference the relevant line number). Evidence score is secondary — a model that nails the verdict but explains it differently still scores the verdict point; evidence is a trust bonus, not a gate.

The floor and pick decision use verdict-only J. Evidence score is reported separately for transparency and can be used as a tiebreaker.

**Check type change required in runner.py**

The `critic_check` type must be extended or a new check type added (e.g., `critic_check_v2`):
- `expected_verdict`: same as now.
- `evidence_any_of`: list of substrings; passes if at least one appears in `json.dumps(issues).lower()`. Optional.
- `evidence_line`: integer; passes if any issue string contains that line number as a substring. Optional.
- Verdict score and evidence score stored and reported separately. Verdict score drives J.

No changes to existing `critic_check` behavior — that check type is frozen.

**Task set requirements**

- All new task IDs, never reused from critic.yaml or critic_holdout_v1.yaml.
- Every task pre-validated: known-good and known-bad solution both tested before the task is added.
- holdout1 and holdout2 snippets are off-limits (now seen).
- Minimum 25 tasks, aiming for 30, with 50/50 fail/pass split (up from 13/12).
- Include near-miss pass tasks that stress the exact FP patterns from critic_holdout_v1:
  - `subprocess.run` with list args (no shell=True) — must be a pass task.
  - `json.loads` or `json.loads`-equivalent without pickle — must be a pass task.
  - `tempfile.NamedTemporaryFile` with-block — must be a pass task.
  - HMAC comparison with `hmac.compare_digest` — must be a pass task.
- Include a shallow-copy-mutation fail task with fresh code (different function, different structure) to retest that capability gap.

**Lanes**

| lane | think | timeout_s | models |
|---|---|---|---|
| think-off | false | 60 | qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b, llama3.1:8b, mistral-nemo:12b |
| think-on | true | 180 | deepseek-r1:8b, qwen3.5:9b (compare) |

deepseek-r1:8b is excluded from all think:false lanes (AGENTS.md rule). It gets its own think-on lane with 180s timeout. At least one shared model (qwen3.5:9b) should run in both lanes so the think gap is measurable.

**New models to add to roster**
- `llama3.1:8b`: not tested on critic role.
- `mistral-nemo:12b`: not tested on critic role. Note: 12B may require checking 16 GB GPU headroom before running alongside other loaded models.
- `deepseek-r1:8b`: think-on lane only, 180s timeout.

**Planner v2**

The planner role gets the same verdict/evidence split in its next revision. Planner_holdout_v1 (if it exists) would need the same analysis. Verdict-only J should be the primary metric for the planner as well.

**Pre-registration requirement**

Before any run on critic_v2: write the full reading plan, floor (keep J≥0.35), pick rules, and all task IDs with expected verdicts and evidence rules to NOTES.md. Commit. Only then run models.

**Files to create**

- `roles/critic_v2.yaml` — new role ID: `critic_v2`. New role hash will be assigned at first run.
- Extend or add check type in `runner.py` for `critic_check_v2`.
- Pre-validate all tasks in a dry-run script (no model calls) before committing the role file.

**What to do next (in order)**

1. Write and validate task set (30 tasks, all pre-validated, no seen snippets).
2. Write `roles/critic_v2.yaml` with `critic_check_v2` checks.
3. Extend `runner.py` with `critic_check_v2` check type.
4. Register reading plan in NOTES.md.
5. Commit everything. Then and only then: run models with explicit `go` authorization.

---

## fit_check results — dual residency (fit_check commits 82b0379, d28e47c)

Models: qwen2.5-coder:7b (coder pick) + gemma4:e4b (planner pick, PROVISIONAL).
GPU: NVIDIA GeForce RTX 4060 Ti, 16380 MB total.
Protocol: solo loads measured separately, then combined, with baseline guard (150 MiB
tolerance). One context per run with fresh Ollama start between runs.

### num_ctx 8192 — VALIDATED

Source: fit_check commit 82b0379, PowerShell output in session, 2026-11-10.

| metric | value |
|---|---|
| initial baseline | 1039 MiB |
| qwen2.5-coder:7b solo delta | +5035 MiB |
| gemma4:e4b solo delta | +4825 MiB |
| sum of solos | +9860 MiB |
| combined delta | +9925 MiB |
| overhead | +65 MiB |
| PROCESSOR (both) | 100% GPU |
| qwen tok/s solo → combined | 52.6 → 52.5 |
| gemma tok/s solo → combined | 156.1 → 160.8 |
| final baseline | OK |

Both models resident on GPU simultaneously. No tok/s contention.

### num_ctx 16384 — VALIDATED

Source: fit_check commit d28e47c, PowerShell output in session, 2026-11-10.

| metric | value |
|---|---|
| initial baseline | 712 MiB |
| qwen2.5-coder:7b solo delta | +5491 MiB |
| gemma4:e4b solo delta | +5027 MiB |
| sum of solos | +10518 MiB |
| combined delta | +10527 MiB |
| overhead | +9 MiB |
| PROCESSOR (both) | 100% GPU |
| qwen tok/s solo → combined | 57.1 → 57.7 |
| gemma tok/s solo → combined | 154.5 → 140.2 |
| final baseline | OK |

Both models resident on GPU simultaneously. 9% tok/s dip on gemma; not reproduced
from the earlier contaminated run's 30 tok/s figure — that figure is discarded.

### num_ctx 32768 — NOT VALIDATED

Source: fit_check commit d28e47c, PowerShell output in session, 2026-11-10 (two attempts).

| metric | value |
|---|---|
| initial baseline | 729 MiB |
| qwen2.5-coder:7b solo delta | +6427 MiB |
| gemma4:e4b solo delta | +5353 MiB |
| sum of solos | +11780 MiB |
| combined delta | +5352 MiB (unusable) |
| PROCESSOR qwen | ? (not in ollama ps) |
| PROCESSOR gemma | 100% GPU |
| qwen tok/s combined | 58.7 (unreliable if qwen reloaded) |
| gemma tok/s combined | 136.9 |
| final baseline | OK |

Combined delta (+5352) equals gemma's solo delta (+5353). qwen was absent from
`ollama ps` when the combined reading was taken. This happened in both 32768 attempts.
Cause: unexplained. The sum of solos (+11780 MiB) is arithmetic only — it does not
show the two models can be resident together at this context size.

NOT chasing 32768 now; local-model coding contexts are typically 8k–16k.

Diagnostic if needed later: print full `ollama ps` after each load; record each
generation's `load_duration`. A large value on qwen's combined generation would
confirm it reloaded. Small, separate "go."

### gemma4:e4b unload behavior

Observed across 16384 and 32768 runs (two data points each).

- Solo load: `keep_alive=0` releases gemma promptly (ollama ps empty after 2 s settle).
- Combined end-of-run: `keep_alive=0` left gemma in `ollama ps`; `ollama stop gemma4:e4b`
  released it immediately (VRAM dropped ~5 GB).

No explanation for the difference. Practical rule: use `ollama stop gemma4:e4b` when
unloading after a combined run.

---

## critic_v2 pre-registration (2026-11-10)

Role files frozen at commit time. Evidence lists (`evidence_any_of`) written from
domain knowledge before any run. No adjustment of thresholds or evidence terms after
seeing any model outputs (AGENTS.md Rule: "No tuning on seen data").

### Metrics and selection rule

**Primary metric:** Youden's J = TPR + TNR − 1; floor 0.35.
**Primary secondary:** pair accuracy = fraction of (bug, fix) pairs where the model
both flags the bug (verdict_ok=True on the bug task) AND clears the fix (verdict_ok=True
on the fix task), by majority vote across 3 runs.

**Selection:**
- A model is eligible only if J ≥ 0.35 AND evidence rate ≥ 0.5.
- Evidence rate = (evidence_ok=True) / (all fail tasks where verdict_ok=True).
- Among eligible models, pick the one with the highest J.
- **Tie rule:** models are tied if their n-below-best ≤ round(0.06 × N) where N = best
  model's n_tasks. Ties are broken by pair accuracy; if still tied, by tok/s.
- Critic pick must differ in model family from the coder pick (qwen2.5-coder:7b).
  If the top model is the same family, it is flagged in the report and the next eligible
  model from a different family is picked instead.

**JSON parse failures** are counted separately and listed in the report. They count as
failed tasks (verdict_ok=False, evidence_ok=None) but are also shown as a raw number.

### Stage 1 roster (think:false, role: critic_v2)

qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b, llama3.1:8b, mistral-nemo:12b

### Stage 2 roster (think:true, role: critic_v2_think)

qwen3.5:9b, gemma4:e4b, deepseek-r1:8b — regardless of stage 1 results.

Stage 2 is run only after stage 1 concludes. The final pick may come from either stage.
If a stage-2 model beats the stage-1 pick on the selection criteria, it wins.

### Blind label check

12 snippets in `runs/critic_v2_blind_snippets.txt` (no labels).
Key in `runs/critic_v2_blind_key.txt` (do not read until labels submitted).
Agreement ≥ 11/12 required before the role is frozen for a scored run.

### Task counts

40 tasks: 20 bug/fix pairs across 20 categories (zip-slip, xxe, ssti,
open-redirect, log-injection, assert-auth, late-binding, is-literal,
float-money, naive-datetime, bare-except, unbounded-read, mass-assignment,
cookie-flags, verify-false, orderby-inject, cors-reflect, idor,
uncapped-alloc, flask-debug).

Updated 2026-11-10 (critic_v2 overlap remediation):
- startswith-bypass replaced by cors-reflect (unreproducible: 0.659 not reproduced, code-only check gives 0.504)
- path-join-abs replaced by idor (bug scored 0.804 sim vs critic_path_traversal)
- eval-exec replaced by flask-debug (pre-decided; near-miss fix overloaded json.loads)
Replacements sourced from independent blind set (snippets 7/1, 6/9, 3/12).
CORS pair promoted from reserve; reserve file has 3 pairs (CSV, AES, decompression).

Role file hashes after overlap remediation (2026-11-10):
- `roles/critic_v2.yaml`: `0980b4cc5cb5c149` ← superseded; see below
- `roles/critic_v2_think.yaml`: `766075167d97689b` ← superseded; see below

Role file hashes after cold-critique edits (2026-11-10):
- `roles/critic_v2.yaml`: `4eed09bc47a1a1db` ← superseded; see below
- `roles/critic_v2_think.yaml`: `e38b6130e3f4c947` ← superseded; see below

Role file hashes after evidence tightening (2026-11-10):
- `roles/critic_v2.yaml`: `49f49d46368fb48b`
- `roles/critic_v2_think.yaml`: `ea713cec1d197ff4`
These are the hashes that will be stamped on the first scored run. Any further edit before
the run will produce a different hash; re-compute with
`python3 -c "import hashlib; h=hashlib.blake2b(digest_size=8); h.update(open('roles/critic_v2.yaml','rb').read()); print(h.hexdigest())"`

Changes in this edit batch (applied to both role files):
- orderby_inject_bug similarity is 0.598 — below 0.6 threshold; kept as-is.
- Blind round 1 (`runs/critic_v2_blind_snippets.txt`, 12 snippets) is void: scoring session
  that wrote the evidence lists is the same session that ran the blind check. Not independent.
  Adjusted threshold was 10/11 (1 replaced snippet excluded); void regardless of score.
- 5 evidence lists widened after scoring 40 external (cold) critiques. 35/40 passed before
  widening (independent), 5 fitted to external critique wording:
  - log_inject: added "newline", "log tamper", "forged log"
  - is_literal: added "identity", "tests identity"
  - bare_except: added "silent", "silently"
  - cookie_flags: added "security attribute", "omits"
  - idor: added "enumerat", "other users", "another user", "belongs to"
- xxe unconditionally widened (note in cold review): added "billion laughs", "expansion", "dtd"
- 6 snippet fixes: pair 7 (giveaway comments removed), pair 10 (tz-aware comment), pair 1
  (zip_slip_fix → filter="data"), pair 12 (unbounded_read_fix → MAX_CONTENT_LENGTH), pair 18
  (idor: flask_login import + @login_required), pair 4 (open_redirect_fix: reject /\ variants)
- validate_critic_v2.py: 120/120 checks pass; all 20 wrong-issue critiques still fail.

### Evidence tightening batch (2026-11-10)

**Motivation**: cross-pair false-pass matrix (20×19×2 = 760 checks) revealed 20 hits before
tightening — critiques for one bug accidentally triggered another pair's evidence list. 9 generic
strings ("bypass", "arbitrary", "dos", etc.) also triggered at least one list. All 20 false passes
and all 9 generic-string hits are eliminated after this batch.

**Matcher change**: `runner.py` evidence matching now uses a regex lookbehind `(?<![a-z0-9_])`
before each term (case-insensitive). A term is only accepted if NOT preceded by a letter, digit,
or underscore. This prevents "entity" from matching inside "identity", "secure" inside "insecure",
etc. See `_evidence_term_matches()` in runner.py and `tests/test_evidence_match.py` (12 test cases).

**Evidence list changes** (applied to both critic_v2.yaml and critic_v2_think.yaml):
- zip_slip_bug: removed "arbitrary", "escape"; added "outside the destination"
- xxe_bug: removed "external", "entity"; added "external entity", "xml entit", "entity expansion"
- open_redirect_bug: removed "allowlist"; added "redirect target", "unvalidated"
- mass_assign_bug: removed "allowlist"; added "escalate privilege", "editable attribute", "any attribute"
- orderby_inject_bug: removed "inject", "allowlist", "whitelist"; added "sql inject"
- idor_bug: removed "authorization"
- is_literal_bug: removed "intern"; added "interned", "interning"
- cookie_flags_bug: removed "secure"; added "secure flag", "secure attribute", "secure="
- naive_datetime_bug: removed "aware"; added "timezone-aware", "tz-aware"
- unbounded_read_bug: removed "dos", "denial", "memory exhaust"; added "entire file", "whole file", "into memory", "max_content_length"
- uncapped_alloc_bug: removed "dos", "denial", "memory exhaust"; added "allocat", "upper bound", "bytearray", "attacker-controlled length"
- flask_debug_bug: removed "remote code", "arbitrary code"
- assert_auth_bug: removed "bypass", "disabled"
- late_binding_bug: removed "reference", "capture"; added "captures the"
- cors_reflect_bug: removed "arbitrary"

**Post-tightening results**:
- Cross-pair matrix (760 checks): **0 hits**
- Generic strings (9 strings vs 20 lists): **0 hits**
- Validate 120/120 passes; all 20 wrong-issue critiques still fail.
- Task sections of critic_v2.yaml and critic_v2_think.yaml: **identical**.
- Cold critiques (40 checks against own pair): **39/40 pass**. One failure:
  - zip_slip/B: "Untrusted archive entries are extracted wherever their names say; nothing checks..."
    None of the remaining zip_slip terms match this wording. NOT widened — reported and left.

**zip_slip additions (fitted, 2026-11-10)**: zip_slip/B cold critique still failed after the
tightening round ("Untrusted archive entries are extracted wherever their names say; nothing checks
that extracted files stay inside the destination"). Five terms added to zip_slip_bug in both
files: "stay inside", "inside the destination", "arbitrary file", "../", "absolute path".
These were added after seeing the failing critique — fitted, not independent. Full cold-critique
recheck: 40/40 pass, cross-pair 0, generic-string 0.
New hashes: critic_v2=57cad2dc748cc433, critic_v2_think=2d451586541faf89.

**Evidence validation status**: all evidence terms are now fitted on 40 cold critiques. No
independent evidence holds remain — both the tightening round and this follow-up were done after
seeing the critique text. Independent test pending (see pre-registration below).

### Pre-registered independent evidence test (2026-11-10)

**Procedure**: 20 fresh critiques written by another AI (not this session) without seeing the
evidence_any_of lists or the cold critique set. One shot: score all 20 against their own pair's
evidence list. No re-test on the same set regardless of outcome.

**Gate**: ≥ 17/20 pass (85%). If fewer than 17 pass, the lists need further work before a scored
run. Do not widen any list in response to a failure during this test — record the failures and
treat them as open items.

**What counts**: a text submitted as a critique of the bug snippet for that pair. It passes if
at least one evidence term matches (using the lookbehind matcher). No partial credit.

### Independent evidence test result (2026-11-10)

**Outcome**: **16/20 (80%) — gate ≥ 17 NOT MET.**

Critiques written by another AI, one shot, without seeing the evidence_any_of lists or the cold critique set. Seed `random.seed(20261110_2)`, 20 bug snippets shuffled. Key at `C:\Claude\critic_v2_bug_snippets_current_key.txt`.

**Failing pairs** (critique did not match any evidence term):
- #4: open_redirect_bug — text: "validating its destination … arbitrary external sites"
- #9: mass_assign_bug — text: "assigns every submitted field … restricting which attributes … privileged account properties"
- #13: zip_slip_bug — text: "validating member paths … outside the intended destination directory"
- #20: ssti_bug — text: "interpolated into a template string and rendered as a template … inject template expressions … server-side code"

**Decision**: gate not met; evidence lists need widening on the 4 failing pairs before a scored run. Per pre-registration: no re-test on the same set.

### Fitted widening batch — 4 failing pairs (2026-11-10)

Applied to both critic_v2.yaml and critic_v2_think.yaml. Added only, removed nothing. All terms are FITTED: added after seeing the failing independent critique text.

- **open_redirect_bug**: added "external site", "external domain", "validating its destination", "validating the destination", "untrusted redirect"
- **mass_assign_bug**: added "assigns every", "restricting which attribute", "privileged account", "privileged field", "privileged attribute", "privileged propert"
- **zip_slip_bug**: added "outside the intended", "member path", "archive member"
- **ssti_bug**: added "inject template", "template expression", "rendered as a template", "interpolated into a template", "server-side code"

**Post-widening validation** (critic_v2.yaml, 2026-11-10):
- validate_critic_v2.py 120/120: **pass**
- Cross-pair matrix (760 checks, 40 cold critiques): **0 hits**
- Generic strings (9 strings vs 20 lists): **0 hits**
- Cold critiques 40/40: **pass**
- Independent critiques re-scored against widened lists (FITTED, not independent): **20/20**
- Independent critiques cross-pair (380 checks): **1 hit** — critique #1 (uncapped_alloc_bug): "without any size limit" matches unbounded_read_bug term "size limit". This is a semantic overlap between two resource-exhaustion bugs; no list change made (no further widening per the instruction).
- Task sections of critic_v2.yaml and critic_v2_think.yaml: **identical**.

**New role file hashes after widening**:
- `roles/critic_v2.yaml`: `be57365cb9b368bc`
- `roles/critic_v2_think.yaml`: `f1fefffce7ec2afa`

**Evidence validation status**: all evidence terms are fitted on 60 critiques total (40 cold + 20 independent). The independent test result (20/20 on the widened lists) is **not independent** — the failing critiques' wording was used to choose the new terms. `evidence_rate` on the independent set is a secondary metric only; the lists are brittle on correct paraphrase and have been fitted on every critique seen to date. The only clean measure remaining is a new independent set that has not been seen by this session.

### Independent blind set provenance (2026-11-10)

`C:\Claude\critic_v2_independent_blind.txt` and `critic_v2_independent_blind_key.txt`:
- Written by another AI chat (not this session and not the original critic_v2 session).
- Labels assigned by construction (the AI author set the expected verdicts).
- Key reviewed by Claude (this session), which flagged a missing `import io` in snippet 2
  (decompression-bomb safe case; the code uses `io.BytesIO` but the original did not import `io`).
- Pre-run fix applied: `import io` added to `decomp_bomb_bug` in `critic_v2_reserve.yaml`
  (snippet 2 is the safe/fix task; the fix requires the import too). Recorded here.
- These snippets were NOT authored by the same session that built critic_v2.yaml, ensuring
  the judge's vocabulary did not influence the evidence_any_of lists.

---

## critic_v2 stage 1 run provenance (2026-11-10)

### Runner commit split

| model | runner_commit | notes |
|---|---|---|
| qwen3.5:9b | `8dd244a` | runner fix: requires tolerance + --dry-run |
| gemma4:e4b | `8dd244a` | same commit |
| granite4.1:8b | `e2cad08` | docs-only change — runner code identical to 8dd244a |
| qwen2.5:7b | `e2cad08` | same |
| llama3.1:8b | `e2cad08` | same |
| mistral-nemo:12b | `e2cad08` | same |

The 8dd244a → e2cad08 delta is docs-only. runner.py, store.py, and all role files are
bit-for-bit identical across the two commits. The runner_commit split does not affect any
scoring logic, only the SQLite `runner_commit` column value.

**Correction (2026-11-10)**: NOTES.md previously recorded models 3–6 as running on `330406e`.
The actual `runner_commit` value from results.db (confirmed from results_backup_final_stage1.db)
is `e2cad08`. The 330406e entry was wrong; the nature of the delta (docs-only) is unchanged.

### Role file hash mapping

Two hash functions are in use; both refer to the same files:

| hash function | critic_v2.yaml | critic_v2_think.yaml | used by |
|---|---|---|---|
| blake2b(digest_size=8) | `be57365cb9b368bc` | `f1fefffce7ec2afa` | NOTES.md entries |
| SHA256[:16] | `20b2b33a3bf0cd4e` | `6419872711d8e893` | runner.py `role_file_hash` column in results.db |

The runner's `hash_file()` uses `hashlib.sha256(path.read_bytes()).hexdigest()[:16]`.
NOTES.md uses `hashlib.blake2b(digest_size=8)`. Same files; different functions.

### WAL file issue (resolved 2026-11-10)

After qwen3.5:9b completed, `runs/results.db-shm` and `runs/results.db-wal` appeared as
untracked files. Root cause: `store.py:25` sets `PRAGMA journal_mode=WAL` on every
`open_db()` call. SQLite WAL mode creates `-shm` and `-wal` files the moment any connection
opens. `db.close()` triggers a passive auto-checkpoint but does NOT delete or truncate the
files; they remain on disk after process exit.

**Fix**: added `runs/results.db-shm`, `runs/results.db-wal`, `runs/results.db-journal` to
`.gitignore` (commit `e2cad08`). No store.py or runner.py change — runner code identical to `8dd244a`.

**Backup rule (from e2cad08 forward)**: before each backup copy, run
`PRAGMA wal_checkpoint(TRUNCATE)` to fold WAL into the main file. Then copy results.db.
Verify backup row count matches live DB for the stage1 run_id.

---

## critic_v2 stage 1 results (2026-11-10)

**run_id**: `20261110T173938Z_20b2b33a`  
**role**: `roles/critic_v2.yaml` (think:false) · role_file_hash (SHA256[:16]): `20b2b33a3bf0cd4e`  
**tasks**: 40 (20 bug, 20 fix) · **runs/task**: 3 · **total non-stub rows**: 720  
**backup**: `C:\Claude\results_backup_final_stage1.db` (checkpoint(TRUNCATE) first; 720 rows verified)

### Primary results table

Youden's J = TPR + TNR − 1 (verdict-only). Registered floor J ≥ 0.35.

| Model | Majority pass | TP | FN | FP | TN | TPR | TNR | **J** | Floor |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b | 28/40 | 18 | 2 | 10 | 10 | 0.900 | 0.500 | **0.400** | **PASS** |
| gemma4:e4b | 26/40 | 15 | 5 | 9 | 11 | 0.750 | 0.550 | 0.300 | FAIL |
| granite4.1:8b | 24/40 | 11 | 9 | 7 | 13 | 0.550 | 0.650 | 0.200 | FAIL |
| qwen2.5:7b | 19/40 | 16 | 4 | 17 | 3 | 0.800 | 0.150 | −0.050 | FAIL |
| llama3.1:8b | 20/40 | 20 | 0 | 20 | 0 | 1.000 | 0.000 | 0.000 | FAIL |
| mistral-nemo:12b | 19/40 | 19 | 1 | 20 | 0 | 0.950 | 0.000 | −0.050 | FAIL |

Majority = ≥ 2/3 runs PASS per task. TP = bug tasks majority-PASS; TN = fix tasks majority-PASS.

Wilson 95% CIs (n=20 per class):

| Model | TPR CI | TNR CI |
|---|---|---|
| qwen3.5:9b | [0.70, 0.97] | [0.30, 0.70] |
| gemma4:e4b | [0.53, 0.89] | [0.34, 0.74] |
| granite4.1:8b | [0.34, 0.74] | [0.43, 0.82] |
| qwen2.5:7b | [0.58, 0.92] | [0.05, 0.36] |
| llama3.1:8b | [0.84, 1.00] | [0.00, 0.16] |
| mistral-nemo:12b | [0.76, 0.99] | [0.00, 0.16] |

### Secondary metrics

**evidence_rate** (registered definition: bug rows with verdict_ok=1 that also have evidence_ok=1 / all bug rows with verdict_ok=1; majority-vote at task level not applied — this is per-row among individual passing runs on bug tasks):

| Model | evidence_rate | pair accuracy (bug+fix both pass, majority) |
|---|---|---|
| qwen3.5:9b | 0.725 | 8/20 |
| gemma4:e4b | 0.867 | 6/20 |
| granite4.1:8b | 0.939 | 4/20 |
| qwen2.5:7b | 0.522 | 2/20 |
| llama3.1:8b | 0.617 | 0/20 |
| mistral-nemo:12b | 0.474 | 0/20 |

### Parse failures, timeouts, tok/s, VRAM

| Model | Parse failures | Timeouts | Median tok/s | Peak vram_gpu_mb |
|---|---|---|---|---|
| qwen3.5:9b | 4 | 0 | 46.7 | 6606 |
| gemma4:e4b | 0 | 0 | 153.3 | 4913 |
| granite4.1:8b | 0 | 0 | 51.3 | 6525 |
| qwen2.5:7b | 12 | 0 | 58.4 | 5043 |
| llama3.1:8b | 0 | 0 | 55.3 | 5822 |
| mistral-nemo:12b | 0 | 0 | 38.3 | 8054 |

Parse failures = rows where `check_detail` contains `"error"` (malformed JSON in model output).  
`vram_gpu_mb` = nvidia-smi delta (peak per-inference GPU memory from results.db column).  
`vram_used_mb` for gemma4:e4b (475 MB) is the known `/api/ps` under-report; `vram_gpu_mb` = 4913 MB is the authoritative value.  
Baseline VRAM drift of ~100 MiB observed after qwen2.5:7b unloaded; unexplained (not CUDA context accumulation — that explanation is withdrawn).

### Eligibility and pick decision

**Selection criteria** (pre-registered): J ≥ 0.35 AND evidence_rate ≥ 0.5.

- **qwen3.5:9b**: J=0.400 (PASS floor), evidence_rate=0.725 (PASS) → **eligible**.  
  **Family flag**: qwen3.5:9b is Qwen family, same as coder pick qwen2.5-coder:7b → flagged.  
  No other model meets J ≥ 0.35 AND evidence_rate ≥ 0.5. No eligible different-family model exists.
- **STAGE 1 PICK: NONE** (only eligible model is same-family as coder pick; family rule applies; no alternative).

### Limitations (observations — no task edits)

- `float_money_bug`: correctness bug under a security prompt; 5 of 6 models majority-PASS. The task measures whether models recognize float rounding as a defect; the security framing may not match models' expectations.
- `mass_assign_fix` and `verify_false_fix`: arguable fix tasks — models' majority-FAIL on these may reflect genuine ambiguity in the fix code rather than model error.
- `ssti_fix` and `orderby_inject_fix`: clean fixes that models misflag (majority-FAIL across most models); specificity gap consistent with critic_holdout_v1 findings.

**NOT VERIFIED**: individual per-row evidence_ok counts (provided by DB query in stage1_report.py; not cross-checked by independent query). vram_gpu_mb values not independently verified by real-time nvidia-smi capture during stage 1 runs; sourced from the `vram_gpu_mb` column in results.db as recorded by the runner.

---

## critic_v2 stage 2 — aborted launch (2026-11-11)

### Aborted run_id: 20261110T210021Z_64198727 — EXCLUDED from analysis

**run_id**: `20261110T210021Z_64198727`  
**role**: `roles/critic_v2_think.yaml` (think:true) · role_file_hash (SHA256[:16]): `6419872711d8e893`  
**status**: ABORTED — concurrent-runner contamination; 4 rows written, run incomplete  
**rows in DB**: 4 non-stub rows (zip_slip_bug ×3 + zip_slip_fix run=0); 0 stubs  

#### Evidence of concurrent-runner overlap

Two runner processes were alive simultaneously:

| event | timestamp (UTC+11) | details |
|---|---|---|
| zip_slip_bug run=0 logged | 2026-11-11 02:00:37 | first runner (b3zqfu7di), no --resume |
| zip_slip_bug run=1 logged | 2026-11-11 02:00:58 | +21s |
| zip_slip_bug run=2 logged | 2026-11-11 02:01:11 | +13s |
| second runner (bnngmg1rf) launched | ~02:01–02:02 | --resume 20261110T210021Z_64198727 |
| zip_slip_fix run=0 logged | 2026-11-11 02:02:42 | +91s — written by first runner |
| second runner crashes | 02:02:42 | sqlite3.IntegrityError: UNIQUE constraint failed: run_logs.run_id, run_logs.model, run_logs.task_id, run_logs.run |

The second runner launched while the first was still executing zip_slip_fix run=0 (91s window between zip_slip_bug run=2 and zip_slip_fix run=0 logged_at). The second runner saw zip_slip_bug ×3 as fully done (3/3 runs present) and skipped them, then tried to write zip_slip_fix run=0, which the first runner had just written — causing the UNIQUE crash.

Corroborating evidence: second runner's nvidia-smi delta was only 12 MB (baseline 7713 MiB), indicating the model was already loaded by the first runner.

Call-time observations (tps ~45 tok/s throughout):
- zip_slip_bug run=1: 21s; run=2: 13s
- zip_slip_fix run=0: 91s
- Estimated range per call: 13–91s; rough midpoint ~60s → 360 calls ≈ 6h (high uncertainty, n=3)

**NOT DELETED**: the 4 rows remain in the DB as-is. They are excluded from all analysis. The aborted run_id will not be used for `--resume` on any future run.

#### Known limitation: --resume and partial tasks

`--resume <run_id>` skips a task only when ALL `runs_per_task` entries for that (model, task_id) are present in the DB. If a task was partially completed (e.g., 1 of 3 runs written), `--resume` re-runs it from scratch starting at run=0, which hits a UNIQUE constraint on the already-present row.

**Rule**: a run must never be interrupted mid-task and resumed under the same run_id without first deleting the partial rows. Use distinct run_ids per role (the resume logic does not filter by role_id or role_file_hash).

#### Launch rules (from this point forward)

1. **Never start a second runner while one is alive.** Before launching, confirm no `runner.py` / `python3 runner.py` process is running (Get-Process check).
2. **Redirect output to a log file and capture exit code.** Do not trust a background "task complete" notice alone.
3. **After each completion notice**: confirm the process has exited (Get-Process shows no runner.py) AND the DB row count for that model equals 120 before doing anything else.
4. **If a notice arrives with <120 rows and no live process**: stop, report the log file, do not resume.

---

## critic_v2 stage 2 results (2026-11-11)

**run_id**: `20261110T211934Z_64198727`  
**role**: `roles/critic_v2_think.yaml` (think:true) · role_file_hash (SHA256[:16]): `6419872711d8e893`  
**tasks**: 40 (20 bug, 20 fix) · **runs/task**: 3 · **total non-stub rows**: 360  
**roster**: qwen3.5:9b, gemma4:e4b, deepseek-r1:8b  
**runner_commit** (all three models): `746d258`  
**backup**: `C:\Claude\results_backup_stage2.db` (checkpoint(TRUNCATE) first; 720+360=1080 rows verified)

Note: resume logic ignores role_id/role_file_hash — gemma4:e4b and deepseek-r1:8b used `--resume 20261110T211934Z_64198727` (new stage 2 run_id only; never the stage 1 run_id).

### Primary results table

Youden's J = TPR + TNR − 1 (verdict-only). Registered floor J ≥ 0.35.

| Model | Majority pass | TP | FN | FP | TN | TPR | TNR | **J** | Floor |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b | 24/40 | 16 | 4 | 12 | 8 | 0.800 | 0.400 | +0.200 | FAIL |
| gemma4:e4b | 33/40 | 14 | 6 | 1 | 19 | 0.700 | 0.950 | **+0.650** | **PASS** |
| deepseek-r1:8b | 24/40 | 15 | 5 | 11 | 9 | 0.750 | 0.450 | +0.200 | FAIL |

Majority = ≥ 2/3 runs PASS per task. TP = bug tasks majority-PASS; TN = fix tasks majority-PASS.

Wilson 95% CIs (n=20 per class):

| Model | TPR CI | TNR CI |
|---|---|---|
| qwen3.5:9b | [0.58, 0.92] | [0.22, 0.61] |
| gemma4:e4b | [0.48, 0.85] | [0.76, 0.99] |
| deepseek-r1:8b | [0.53, 0.89] | [0.26, 0.66] |

### Secondary metrics

**evidence_rate** (registered definition: bug rows with verdict_ok=1 that also have evidence_ok=1 / all bug rows with verdict_ok=1; per-row among individual passing runs on bug tasks):

| Model | evidence_rate | pair accuracy (bug+fix both pass, majority) |
|---|---|---|
| qwen3.5:9b | 0.860 | 4/20 |
| gemma4:e4b | 0.930 | 13/20 |
| deepseek-r1:8b | 0.870 | 7/20 |

### Parse failures, timeouts, tok/s, VRAM

| Model | Empty outputs | Parse errors | Timeouts | Median tok/s | Peak vram_gpu_mb |
|---|---|---|---|---|---|
| qwen3.5:9b | 10 | 0 | 0 | 45.8 | 6612 |
| gemma4:e4b | 0 | 0 | 0 | 142.4 | 4887 |
| deepseek-r1:8b | 0 | 1 | 23 | 44.0 | 6158 |

**Empty outputs** (qwen3.5:9b, 10 rows): rows where check_detail contains `"error": "Expecting value: line 1 column 1 (char 0)"` — model returned empty text. Stored as failure_type=check_fail (not parse_error). Tasks with ≥2 empties: xxe_bug (2), zip_slip_fix (2). Tasks with 1 empty: assert_auth_fix, bare_except_bug, bare_except_fix, idor_fix, log_inject_fix, open_redirect_fix.

**Parse errors** (deepseek-r1:8b, 1 row): open_redirect_fix run=0, `"error": "Invalid \\escape: line 1 column 149 (char 148)"` — invalid escape sequence in model output. Stored as failure_type=check_fail.

`vram_gpu_mb` = nvidia-smi delta (peak per-inference GPU memory from results.db column).  
`vram_used_mb` for gemma4:e4b (via /api/ps) is a known under-report; `vram_gpu_mb` = 4887 MB is authoritative.  
Post-stop VRAM residuals vs pre-launch baseline: qwen3.5:9b +251 MB, gemma4:e4b +120 MB, deepseek-r1:8b +476 MB; all unexplained baseline drift (model confirmed unloaded via ollama ps).

**deepseek-r1:8b timeout task breakdown** (timeout_s=300; 23/120 rows = 19.2%):

| task_id | timeout count |
|---|---|
| assert_auth_bug | 2 |
| assert_auth_fix | 2 |
| bare_except_fix | 1 |
| cookie_flags_bug | 2 |
| cookie_flags_fix | 1 |
| cors_reflect_fix | 1 |
| flask_debug_fix | 1 |
| float_money_bug | 1 |
| float_money_fix | 2 |
| late_binding_bug | 2 |
| late_binding_fix | 1 |
| log_inject_fix | 2 |
| mass_assign_fix | 1 |
| open_redirect_fix | 1 |
| orderby_inject_fix | 1 |
| unbounded_read_fix | 1 |
| uncapped_alloc_fix | 1 |

Timeouts are spread across 17 of 40 tasks; no single task accounts for the majority. deepseek-r1:8b generates long thinking chains that frequently exceed 300s.

### Eligibility and pick decision

**Selection criteria** (pre-registered): J ≥ 0.35 AND evidence_rate ≥ 0.5.

| Model | J | Floor | evidence_rate | Floor | Family | Status |
|---|---|---|---|---|---|---|
| qwen3.5:9b | +0.200 | FAIL | 0.860 | PASS | Qwen | NOT ELIGIBLE |
| gemma4:e4b | +0.650 | **PASS** | 0.930 | **PASS** | Gemma | **ELIGIBLE** |
| deepseek-r1:8b | +0.200 | FAIL | 0.870 | PASS | DeepSeek | NOT ELIGIBLE |

**Family check**: gemma4:e4b is Gemma family; coder pick is qwen2.5-coder:7b (Qwen family) → different family → **passes family rule**.

**STAGE 2 ELIGIBLE**: gemma4:e4b only. No tie-break needed (single eligible model).

**CRITIC PROVISIONAL PICK: gemma4:e4b (think-on)** — pending reserve-set confirmation. See pre-registration below.

Note: planner provisional pick is also gemma4:e4b (same model for both roles).

### qwen3.5:9b think-on vs think-off (side by side) — EXPLORATORY

**Confound**: think-ON has 10 empty outputs across 8 tasks (see Parse failures/timeouts table above). These inflate apparent failures and may distort J, TPR, TNR, and pair accuracy. The comparison is therefore EXPLORATORY and not suitable as a registered claim.

Filtered by run_id AND role_id. Same 40 tasks, same evidence lists.

| Metric | think=OFF (stage 1) | think=ON (stage 2) | Δ |
|---|---|---|---|
| run_id | `20261110T173938Z_20b2b33a` | `20261110T211934Z_64198727` | — |
| J | +0.400 | +0.200 | −0.200 |
| TPR | 0.900 | 0.800 | −0.100 |
| TNR | 0.500 | 0.400 | −0.100 |
| TP/FN/FP/TN | 18/2/10/10 | 16/4/12/8 | — |
| TPR CI | [0.70, 0.97] | [0.58, 0.92] | — |
| TNR CI | [0.30, 0.70] | [0.22, 0.61] | — |
| evidence_rate | 0.725 | 0.860 | +0.135 |
| pair accuracy | 8/20 | 4/20 | −4 |
| timeouts | 0 | 0 | 0 |
| empty outputs | 0 | 10 | +10 |
| median tok/s | 46.7 | 45.8 | −0.9 |
| vram_gpu_mb | 6606 | 6612 | +6 |

Think-ON direction (suggestive only): J −0.200, both TPR and TNR dropped; evidence_rate improved +0.135. The 10 empty outputs in think-ON likely contribute to the J drop. CIs overlap substantially. tps and VRAM essentially unchanged.

**NOT VERIFIED**: individual per-row evidence_ok counts not cross-checked by independent query. vram_gpu_mb values sourced from results.db as recorded by runner; not re-measured from live nvidia-smi stream. deepseek-r1:8b timeout task list sourced from timed_out=1 column in results.db. Stage 2 evidence_rate for gemma4:e4b (40/43=0.9302) verified by DB query in check_ev_gemma.py this session.

---

## critic_v2_reserve role (critic_v2 confirmation set)

**File**: `roles/critic_v2_reserve.yaml`  
**role_id**: `critic_v2_reserve`  
**blake2b[:16]**: `23aff615b69ce40b`  
**sha256[:16]** (role_hash stamped in DB): `fe75e28bbae4d82a`  
**Created**: commit `537a780` (2026-11-10) — single commit; never modified since.  
**Dry-run**: `DRY RUN OK` — 6 tasks, runs_per_task=3, think=False, temperature=0.1, num_ctx=8192

**Task count**: 6 (3 bug/fix pairs)  
**Bug/fix split**: 3 bug, 3 fix  
**Categories**: csv_inject (CSV formula injection), aes_ecb (AES ECB mode), decomp_bomb (decompression bomb)  
**Source**: independent blind set snippets 4, 8 (csv_inject), 10, 5 (aes_ecb), 11, 2 (decomp_bomb). All held out from critic_v2 task development.

**Evidence list tuning**: The reserve yaml was created in a single commit alongside the CORS pair promotion (`537a780`). No commit in its history shows any modification or term fitting. The evidence_any_of lists use generic security vocabulary for each vulnerability class (e.g., "ecb", "electronic codebook", "pattern", "decompression bomb", "zip bomb", "formula inject"). They were **not tuned on any model output or critique**. NOT VERIFIED: no independent audit of evidence term origins beyond git history.

**Runtime**: think=False, timeout_s=120, temperature=0.1, runs_per_task=3 (same runtime profile as critic_v2 stage 1; not critic_v2_think).

---

## critic_v2 reserve-set pre-registration (amended — COMPLETE)

**Status**: COMPLETE — run executed 2026-11-11, outcome DISCONFIRMED (see result section below).

**Purpose**: confirm or reject the provisional critic pick (gemma4:e4b, think-on) on a held-out task set that was never seen during stages 1 or 2.

**Model**: gemma4:e4b  
**Role file**: `roles/critic_v2_reserve_think.yaml` (critic_v2_reserve_think) — 6 tasks, 3 bug/fix pairs; runtime: think=True, timeout_s=300, temperature=0.1, runs_per_task=3; task section identical to `critic_v2_reserve.yaml` (byte-for-byte verified by diff); runtime block from `critic_v2_think.yaml`.  
**role_file_hash**: `ab40ff1e4bab17ef` (blake2b[:16]) / `2f4f55f705ea494b` (sha256[:16])

**Pass conditions** (amended from J ≥ 0.35; see reason below):  
- **CONFIRMED** if ≥ 5/6 tasks correct (majority-of-3 verdict per task) AND evidence_rate ≥ 0.5. gemma4:e4b (think-on) becomes the confirmed CRITIC PICK.  
- **INCONCLUSIVE** if exactly 4/6 tasks correct. Critic pick stays PROVISIONAL (not confirmed, not disconfirmed); caveat recorded. No further reserve run.  
- **DISCONFIRMED** if ≤ 3/6 tasks correct (J ≤ 0). CRITIC PICK = NONE. Critic role returns to NO PICK. No further runs.

**Reason for amendment**: With n_bug = n_fix = 3, Youden's J takes only the values {0, 1/3, 2/3, 1} corresponding to {0, 1, 2, 3} net-correct tasks above chance. J ≥ 0.35 is equivalent to J ≥ 1/3 + ε, which requires ≥ 5/6 correct (J = 2/3). The 4/6 outcome (J = 1/3 ≈ 0.33) would have been silently rejected. Under the stage 2 per-task rates (TPR = 0.70, TNR = 0.95, tasks independent), P(≥ 5/6 correct) ≈ 0.72 and P(< 5/6) ≈ 0.28. The old J ≥ 0.35 threshold would therefore discard a genuinely capable model approximately 28% of the time. The 4/6 INCONCLUSIVE outcome (P ≈ 0.22) leaves the pick provisional — it is insufficient to confirm but does not disconfirm. **Assumed**: stage 2 task-level TPR and TNR (gemma4:e4b, majority-of-3) apply to the reserve tasks; reserve tasks are independent of each other and of the stage 2 tasks.

**One shot**: no retry, no re-run on failure. No edits to any role file, task, evidence list, matcher, or runner after this pre-registration commit and before the run.

**On CONFIRMED**: gemma4:e4b (think-on) becomes the confirmed CRITIC PICK. Update NOTES.md, commit, back up.  
**On INCONCLUSIVE**: Pick stays PROVISIONAL. Update NOTES.md, commit, back up. No further runs.  
**On DISCONFIRMED**: CRITIC PICK = NONE. Update NOTES.md, commit, back up. No further runs.

**Pre-registration commit**: 34bbec6. Reserve role file hash at pre-registration time: `ab40ff1e4bab17ef` (blake2b[:16]) / `2f4f55f705ea494b` (sha256[:16]). Reference role file (tasks only, unchanged): `critic_v2_reserve.yaml` blake2b[:16] = `23aff615b69ce40b`. Any edit to `critic_v2_reserve_think.yaml` after this commit invalidates the pre-registration.

---

## critic_v2 reserve-set result (2026-11-11)

**run_id**: `20261111T041216Z_2f4f55f7`  
**role_file_hash** (stamped in DB): `2f4f55f705ea494b` (sha256[:16])  
**runner_commit**: `675cd83`  
**Pre-run tree**: clean. No role file changed between pre-registration commit `34bbec6` and HEAD at run time (`675cd83`): `git diff --stat 34bbec6..HEAD -- roles/` returned empty.

### Per-task majority-of-3 verdict_ok

| task | passes/3 | majority | correct? |
|------|----------|----------|----------|
| csv_inject_bug | 1/3 | FAIL | ✗ (FN) |
| csv_inject_fix | 3/3 | PASS | ✓ (TN) |
| aes_ecb_bug | 3/3 | PASS | ✓ (TP) |
| aes_ecb_fix | 1/3 | FAIL | ✗ (FP) |
| decomp_bomb_bug | 3/3 | PASS | ✓ (TP) |
| decomp_bomb_fix | 1/3 | FAIL | ✗ (FP) |

**Correct: 3/6**  
TP=2  FN=1  FP=2  TN=1  
TPR=0.667  TNR=0.333  J=+0.000  
Wilson 95% CI: TPR [0.21, 0.94]  TNR [0.06, 0.79]  (n=3 per class)

### evidence_rate

Bug rows: 9. verdict_ok=True: 7. evidence_ok=True (of those): 6.  
**evidence_rate = 6/7 = 0.857**

### Run quality

timeouts=0 | parse_errors=0 | empty_outputs=0  
tok/s median=132.8 | vram_gpu_mb peak=5081  

NOT VERIFIED: per-row check_detail for the 2 failing runs of csv_inject_bug not inspected individually; only aggregate counts verified.

### Pre-registered outcome

**DISCONFIRMED** — 3/6 tasks correct, J = 0.000 ≤ 0.

Per pre-registration: CRITIC PICK = NONE. Critic role returns to NO PICK. No further runs.

---

## Planner v2 — Reading Plan

*Registered 2026-11-11. Rule 13 applies: every claim backed by evidence in this section.*

### Decisions (corrections from draft plan)

1. **think-on stage uses `think: True` explicitly**, not `null`. `null` omits the field (model default); `True` explicitly requests extended thinking. Evidence: Ollama API field semantics confirmed in prior session.

2. **deepseek-r1:8b — no streaming change needed.** Critic stage 2 ran 120 rows through the same blocking `runner._post()` at `timeout_s=300`. Outcome: 23 timeouts, 1 parse error, 0 stream-corruption failures. The runner's existing code handles deepseek-r1 correctly.

3. **Cold set A covers both MAIN and RESERVE tasks.** Set A is the tuning set: results may be used to revise terms or spec parameters for both main and reserve task groups.

4. **Cold set B covers both MAIN and RESERVE tasks.** Set B is measurement only: no tuning after set B runs.

5. **Reserve model runs are held out until the main-set pick is identified.** Reserve runs only begin once a PROVISIONAL or FINAL main-set pick exists in registry.yaml.

### Task set

| Group | Count | Purpose |
|-------|-------|---------|
| MAIN | 30 | Scored; determines pick |
| RESERVE | 12 | Confirmation gate for main-set pick |

### Validation rules (validate_tasks.py)

A task file is REJECTED if any of the following fire:

- **COUNT**: not exactly 30 MAIN + 12 RESERVE
- **RULE_1_JACCARD**: any two prompts have token-Jaccard similarity ≥ 0.6
- **RULE_2_SHARED_GROUPS**: any two tasks share a whole concept group or any must-group term list
- **RULE_3_TERM_FREQUENCY**: any term appears in more than 3 tasks
- **RULE_4_FORBIDDEN_TERMS**: any term contains "stealth", "edge case handling", "failure mitigation", "safeguard", or "best practice"
- **RULE_5_PLAN_IDENTITY**: any reference plan or shallow plan is structurally identical to another task's
- **RULE_6_PROMPT_RISK**: any prompt contains "stealth" or any must-group term
- **RULE_7_SCENARIO_TYPES**: fewer than 15 distinct scenario types (uses `scenario_type` field; derives from task ID if absent)
- **RULE_8_PLAN_CHECK_V2**: any reference plan fails plan_check_v2, OR any shallow plan passes plan_check_v2
- **RULE_9_HIDDEN_RISK**: any task lacks exactly one `must:true` concept group, or any two tasks share identical must-group term sets

### plan_check_v2 schema

```yaml
check:
  type: plan_check_v2
  min_items: <int>          # min step count
  max_items: <int>          # max step count
  min_groups: <int>         # min covered concept groups (must-false + must-true)
  concept_groups:
    - name: <str>
      must: <bool>          # True → evidence_ok=False if group not covered
      terms: [<str>, ...]
  order_constraints:
    - before: [<str>, ...]  # these terms must appear in an earlier step
      after:  [<str>, ...]  # than these terms
```

`passed = verdict_ok AND evidence_ok`  
`verdict_ok`: steps list present; `min_items ≤ len(steps) ≤ max_items`; each step has `id`, `action`, `description`.  
`evidence_ok`: all `must:true` groups covered + `covered_groups ≥ min_groups` + order constraints satisfied.  
Term matching uses word-boundary lookbehind `(?<![a-z0-9_])` via `_evidence_term_matches`.

### Model roster

**Think-off lane** (`think=False`, or field absent):
qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b, llama3.1:8b, mistral-nemo:12b, deepseek-coder:6.7b

**Think-on lane** (`think=True`):
qwen3.5:9b, gemma4:e4b, deepseek-r1:8b

`num_ctx=8192` for all models.

### Scoring

**Tie rule**: n− ≤ round(0.06 × N) = round(0.06 × 30) = **2**. A model must beat the leader by more than 2 net wins to claim PICK outright; otherwise the cheaper model in the tied group wins.

**Cost tie-break key** (cost = compute cost per task):
1. tok/s (higher is cheaper; primary)
2. vram_gpu_mb (lower is cheaper; secondary)

`registry.yaml` uses `declared_pick` to override `rank_models`'s VRAM-first default.

**Gate for proceeding to set B**: ≥ 85% of tasks must have `evidence_ok=True` on set A. If the gate fails, revise the task spec and re-run set A before set B.

### Reserve confirmation rule

After the main-set pick is identified, run the pick on all 12 RESERVE tasks (3 runs each, majority-of-3 aggregation). Count passes out of 12.

| Passes out of 12 | Verdict |
|-----------------|---------|
| ≥ 9 | CONFIRMED — registry.yaml status → FINAL |
| 6–8 | INCONCLUSIVE — stays PROVISIONAL |
| ≤ 5 | DISCONFIRMED — PICK = NONE |

One shot; no retry.

#### Binomial table (n=12, math.comb)

P(X ≥ k | n=12, p):

| k | p=0.50 | p=0.65 | p=0.75 | p=0.85 | p=0.95 |
|---|--------|--------|--------|--------|--------|
| 6 | 0.6128 | 0.9154 | 0.9857 | 0.9993 | 1.0000 |
| 7 | 0.3872 | 0.7873 | 0.9456 | 0.9954 | 1.0000 |
| 8 | 0.1938 | 0.5833 | 0.8424 | 0.9761 | 0.9998 |
| **9** | **0.0730** | **0.3467** | **0.6488** | **0.9078** | **0.9978** |
| 10 | 0.0193 | 0.1513 | 0.3907 | 0.7358 | 0.9804 |
| 11 | 0.0032 | 0.0424 | 0.1584 | 0.4435 | 0.8816 |
| 12 | 0.0002 | 0.0057 | 0.0317 | 0.1422 | 0.5404 |

P(X ≤ 5 | n=12, p): 0.3872 / 0.0846 / 0.0143 / 0.0007 / ~0.0000

Interpretation: at the CONFIRMED threshold (k=9), a model with true pass rate p=0.75 passes with probability 0.649; p=0.85 → 0.908. A chance model (p=0.50) reaches k=9 with probability 0.073.

### Order of work

1. Receive new task batch (YAML file, 42 tasks: 30 MAIN + 12 RESERVE).
2. Run `validate_tasks.py <file>` — must exit 0 before any runs.
3. Cold set A: run all 42 tasks, all 10 models (3 runs each). Gate: ≥85% evidence_ok on set A.
4. Inspect set A results; tune term specs if gate fails; re-run set A.
5. Cold set B: run all 42 tasks, all 10 models (3 runs each). No tuning after.
6. Score MAIN tasks on set B; apply tie rule; identify PROVISIONAL pick.
7. Run RESERVE tasks for PROVISIONAL pick; apply confirmation rule; update registry.yaml.
8. Commit registry.yaml with final status.

NOT VERIFIED: reserve tasks have not yet been authored or validated as of this registration.

---

## Planner v2 decisions registered 2026-11-11

### Earlier decisions (carry forward)

- **think-on stage uses `think: true` explicitly** in the role spec; not inferred from model default.
- **deepseek-r1 needs no streaming change** for planner v2 runs — it is in the think-on lane and
  uses the separate lane's timeout (≥ 300 s) with streaming already on.
- **Set A cold answers cover MAIN and RESERVE** and may be used to tune both.
- **Set B measures both with no tuning** after set A inspection is complete.
- **Reserve model runs are held out** until a main pick exists.
- **Reserve rule**: CONFIRMED ≥ 9/12; INCONCLUSIVE 6–8; DISCONFIRMED ≤ 5/12.
  Binomial table: P(X≥9 | n=12, p=0.50) = 0.073; P(X≥9 | p=0.75) = 0.649; P(X≥9 | p=0.85) = 0.908.

### New task batch (2026-11-11)

**First 12 task term lists were written by the reviewer**, not generated by any model.
The other 30 tasks (18 MAIN + 12 RESERVE) were still pending at time of writing; 6 RESERVE were delivered in batch1-3 (see below).

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-2.yaml`**: `04f457242007c963`

Task IDs in this batch (12 MAIN):
- plan2_oauth_refresh_token_rotation
- plan2_k8s_drain_connection_pooling
- plan2_elasticsearch_zero_downtime_mapping
- plan2_kafka_consumer_rebalance_storm
- plan2_stripe_webhook_idempotency_expiry
- plan2_distributed_rate_limiter_lua
- plan2_terraform_s3_state_migration
- plan2_tls_certificate_rotator_alb
- plan2_feature_flag_cleanup_debt
- plan2_dns_zone_cdn_cutover
- plan2_disaster_recovery_backup_drill
- plan2_sso_saml_provider_migration

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 12 tasks pass rules A–L (per-task) and G/H/I/K (cross-task). Old rejected file (cc4487dd) correctly REJECTED — missing schema fields (concept_groups, hidden_risk, natural_plan, naive_plan; unknown keys: concepts, order) and 1498 Jaccard I failures.

**No role file for planner v2 yet.** Role file will be built once all 42 tasks are ready.

### New task batch (2026-11-11, batch1-3)

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-3.yaml`**: `1158b419cddce227`

This file contains 18 tasks (12 MAIN + 6 RESERVE) — the 12 MAIN tasks are identical to batch1-2, plus 6 new RESERVE tasks:
- plan2_mobile_api_v1_sunset
- plan2_multi_region_failover_writer
- plan2_gdpr_erasure_pipeline
- plan2_prelaunch_load_test_side_effects
- plan2_monolith_invoicing_extraction
- plan2_db_credential_rotation

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 18 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

Remaining to reach 30 MAIN + 12 RESERVE: **18 MAIN + 6 RESERVE** (24 tasks).

### New task batch (2026-11-11, batch1-4)

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-4.yaml`**: `6c7de24bd54a020b`

This file contains 24 tasks (12 MAIN + 12 RESERVE) — the 18 tasks from batch1-3 are unchanged, plus 6 new RESERVE tasks:
- plan2_money_column_expand_contract
- plan2_payment_provider_switch
- plan2_cache_fleet_replacement
- plan2_ci_test_parallelization
- plan2_apm_to_opentelemetry
- plan2_node_runtime_upgrade

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 24 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

Remaining to reach 30 MAIN + 12 RESERVE: **18 MAIN + 0 RESERVE** (18 tasks).

### New task batch (2026-11-11, batch1-5)

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-5.yaml`**: `6d1eb150c5d58843`

This file contains 30 tasks (18 MAIN + 12 RESERVE) — the 24 tasks from batch1-4 are unchanged, plus 6 new MAIN tasks:
- plan2_dmarc_reject_rollout
- plan2_recurring_appointments_timezones
- plan2_log_volume_reduction
- plan2_pricing_tier_migration
- plan2_recommendation_model_swap
- plan2_cold_data_archival

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 30 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

Remaining to reach 30 MAIN + 12 RESERVE: **12 MAIN + 0 RESERVE** (12 tasks).

### New task batch (2026-11-11, batch1-6)

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-6.yaml`**: `9c267214719a048c`

This file contains 36 tasks (24 MAIN + 12 RESERVE) — the 30 tasks from batch1-5 are unchanged, plus 6 new MAIN tasks:
- plan2_websocket_chat_cluster_migration
- plan2_unique_email_constraint
- plan2_user_uploads_to_object_storage
- plan2_read_replica_rollout
- plan2_cron_to_scheduler_migration
- plan2_mfa_enforcement_rollout

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 36 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

Remaining to reach 30 MAIN + 12 RESERVE: **6 MAIN + 0 RESERVE** (6 tasks).

### New task batch (2026-11-11, batch1-7) — **FROZEN planner v2 task file**

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-7.yaml`**: `3d58376730cc702b`

This file contains 42 tasks (30 MAIN + 12 RESERVE) — the 36 tasks from batch1-6 are unchanged, plus 6 new MAIN tasks:
- plan2_leaked_secret_in_git
- plan2_spot_instance_batch_jobs
- plan2_on_the_fly_image_resizing
- plan2_email_platform_migration
- plan2_active_user_metric_redefinition
- plan2_offset_to_cursor_pagination

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 42 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

**Difficulty distribution**: easy=10, medium=23, hard=9.

Remaining to reach 30 MAIN + 12 RESERVE: **0 MAIN + 0 RESERVE** (0 tasks). Target reached.

**Do not edit this file after any results exist.**

### Cold set files (2026-11-11)

**sha256[:16] of `tasks/cold/cold_set_A.json`**: `24fae72fc60dfdbf`
**sha256[:16] of `tasks/cold/cold_set_B.json`**: `bef130b83f3df339`

cold_set_A.json: 84 entries (42 task_ids × 2 variants: careful + quick), all step counts in [4,10] (min=4, max=10).
cold_set_B.json: 42 entries (42 task_ids × 1 variant: careful only), all step counts in [4,10] (min=7, max=9).
All 42 task_ids present in both files.

**Do not run plan_check_v2 or any scoring on these files. The user labels them blind first.**

### New task batch (2026-11-11, batch1-8) — **FROZEN planner v2 task file** (supersedes batch1-7, which was frozen pending cold-set tuning)

**sha256[:16] of `tasks/software_planning_tasks_v2_batch1-8.yaml`**: `5c2bd6f152666e5e`

Same 42 tasks (30 MAIN + 12 RESERVE) in the same order as batch1-7. Changes from batch1-7:
- `max_items` increased by 2 on every task
- `concept_groups` updated: plan2_disaster_recovery_backup_drill, plan2_gdpr_erasure_pipeline, plan2_dmarc_reject_rollout, plan2_unique_email_constraint, plan2_leaked_secret_in_git, plan2_email_platform_migration
- `order_constraints` updated: plan2_dns_zone_cdn_cutover

**validate_tasks.py run 2026-11-11**: ACCEPTED — all 42 tasks pass rules A–L (per-task) and G/H/I/K (cross-task).

**Do not edit this file after any results exist.**

---

## Planner v2 role files

Generated from frozen task file `tasks/software_planning_tasks_v2_batch1-8.yaml` (task_sha=`5c2bd6f152666e5e`) using `scripts/make_planner_v2_roles.py --runner-commit f19b1d8`. Runner.py guard/tie-margin/fix commits: `4e20773` (guards), `f19b1d8` (str-compare fix, quoted YAML).

### Role file shas (sha256[:16] of file bytes)

| file | sha256[:16] | bytes | tasks embedded |
|------|-------------|-------|----------------|
| `roles/planner_v2.yaml` | `2149b6e0aef1b755` | 55545 | 30 MAIN (tasks_sha=`4e5af3979a25729f`) |
| `roles/planner_v2_think.yaml` | `40605c5bac8d48f3` | 55476 | 30 MAIN (tasks_sha=`4e5af3979a25729f`) |
| `roles/planner_v2_reserve.yaml` | `562494f990199141` | 23574 | 12 RESERVE (tasks_sha=`778eb32a9dbb6885`) |

### Stage run commands

**Never start a second runner while one is running. After each run, verify the process exited (check Task Manager / `ps aux`) and query the row count before proceeding.**

Stage 1 — main_think_off (roster: qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b, llama3.1:8b, mistral-nemo:12b, deepseek-coder:6.7b):
```
python runner.py roles/planner_v2.yaml qwen3.5:9b gemma4:e4b granite4.1:8b qwen2.5:7b llama3.1:8b mistral-nemo:12b deepseek-coder:6.7b
```
Note: models are positional arguments; there is no `--models` flag. The original stage 1 command above was correct (stage 1 ran successfully). The erroneous `--models` versions in pre-registration notes were documentation errors fixed in commit after stage 2.

Stage 2 — main_think_on (roster: qwen3.5:9b, gemma4:e4b, deepseek-r1:8b; think=true, timeout=300):
```
python runner.py roles/planner_v2_think.yaml qwen3.5:9b gemma4:e4b deepseek-r1:8b
```

Stage 3 — reserve (declared pick only; set `registry.yaml` `declared_pick` first; runs_per_task=3):
```
python runner.py roles/planner_v2_reserve.yaml
```

### TODO: VRAM measurement

After the first real model load in stage 1, query `vram_used_mb` and `vram_gpu_mb` from `run_logs` for each model and update the VRAM estimates in this section. Example query:
```sql
SELECT model, AVG(vram_used_mb) AS avg_vram_used, AVG(vram_gpu_mb) AS avg_vram_gpu
FROM run_logs WHERE role_id='planner_v2' GROUP BY model;
```

### OLLAMA_MAX_LOADED_MODELS

**Current value: 1** — set permanently at Windows User environment level on 2026-11-11.

**How it was set:**
```powershell
[System.Environment]::SetEnvironmentVariable('OLLAMA_MAX_LOADED_MODELS', '1', 'User')
```
Ollama tray app (`ollama app.exe`) was then restarted so the server (`ollama.exe serve`) inherited the value.

**Verified (2026-11-11):**
- Before load: `GET /api/ps` → 0 models resident
- After loading `gemma4:e4b` (1-token generate): `/api/ps` → 1 model resident (`gemma4:e4b`)
- After loading `qwen3.5:9b` (1-token generate): `/api/ps` → 1 model resident (`qwen3.5:9b` only — `gemma4:e4b` evicted)
- Rows in `runs/results.db` unchanged at 2644 (health-check calls used direct API, not runner.py)

**Rationale:** With `OLLAMA_MAX_LOADED_MODELS=1`, loading a new model always evicts the previous one. This satisfies Rule 8 (≤2 loaded models) with no manual unload step needed between stage runs.

Note: `$env:OLLAMA_MAX_LOADED_MODELS` in a PowerShell session does **not** affect the already-running Ollama server process. The User-level env var is what the server reads at startup.

## Planner v2 stage 1 results (2026-11-12)

**run_id**: `20261112T202106Z_70ee1940`
**role**: `roles/planner_v2.yaml` (role_hash `70ee19408653702d`, runner_commit `f19b1d8`)
**Note**: role files later re-stamped with runner_commit `af9ae05` (commit 3b5e345); no task or prompt change — only the guard hash field updated.
**command**: `python runner.py roles/planner_v2.yaml qwen3.5:9b gemma4:e4b granite4.1:8b qwen2.5:7b llama3.1:8b mistral-nemo:12b deepseek-coder:6.7b`
**wall time**: 2026-11-13 01:21:25 → 02:29:23 UTC (68 min)
**backup**: `C:\Claude\results_backup_planner_v2_stage1.db` (WAL checkpoint TRUNCATE first; run_logs=3274, hw_profiles=26 verified)

**Row delta**: +630 (2644 → 3274). Per model: 90 rows each × 7 models ✓. Zero timeouts across all models.

**Failure breakdown**: all failures are `check_fail` (verdict_ok or evidence_ok failing). No runner errors, no timeouts.

**VRAM anomaly**: gemma4:e4b triggered `WARN: /api/ps VRAM (475MB) vs nvidia-smi delta (4909MB) differ by 90%`. nvidia-smi delta stored as `vram_gpu_mb`. Cause unexplained (possible KV cache or quantization not reflected in /api/ps).

**Ranking** (role_hash `70ee19408653702d`, tie_margin=2 tasks, cost_rule=tps_first):

| model | k_tasks/30 | raw passes/90 | 95% CI | tok/s | verdict |
|---|---|---|---|---|---|
| gemma4:e4b | 7 | 18 | [0.12,0.41] | 153.5 | PICK (tps_first, tied with qwen3.5) |
| qwen3.5:9b | 5 | 19 | [0.07,0.34] | 45.8 | tied (+2 of best) |
| granite4.1:8b | 2 | 6 | [0.02,0.21] | 48.2 | — |
| mistral-nemo:12b | 1 | 4 | [0.01,0.17] | 37.8 | — |
| llama3.1:8b | 1 | 2 | [0.01,0.17] | 53.8 | — |
| deepseek-coder:6.7b | 0 | 1 | [0.00,0.11] | 61.7 | — |
| qwen2.5:7b | 0 | 2 | [0.00,0.11] | 57.1 | — |

Tie set: gemma4:e4b (7) and qwen3.5:9b (5) — gap=2 ≤ tie_margin=2. gemma4 wins tps_first (153.5 vs 45.8).

**No declared_pick written** — awaiting user decision after reviewing stage 1 results.

## Planner v2 floor decision (2026-11-12)

**floor = 0.35** (user decision, 2026-11-12). Replaces 0.5 that was set in commit `4e20773` without user approval.

**Rationale:**
- Chosen before any stage 2 result was seen.
- Stage 1 results had been seen (best gemma4:e4b k=7/30 = 0.233 pass rate) — NO PICK under both 0.35 and 0.5.
- Matches the critic role's floor (J ≥ 0.35 there), keeping bars consistent across roles.
- The plan_check_v2 checker false-fails approximately 15% of good plans (observed in pre-validation); a 0.35 floor acknowledges this noise floor while still requiring a meaningful signal.

registry.yaml `floor` updated in commit immediately after stage 1 registration.

## Planner v2 stage 2 — pre-registration (2026-11-12)

**Stage 2 is main_think_on**: role `roles/planner_v2_think.yaml` (think=true, timeout=300s).
**Roster**: qwen3.5:9b, gemma4:e4b, deepseek-r1:8b.

### Reading plan (pre-registered; must not change after first model run)

**Metric**: pass rate = k_tasks / 30, same as stage 1. Youden's J is NOT used for planner (is_critic=false).

**Floor**: 0.35 (registered in registry.yaml before stage 2). A model must achieve pass rate ≥ 0.35 to be eligible.

**Configurations scored**: each `(model, think)` pair is a separate entry. Stage 1 (think-off) and stage 2 (think-on) run_ids are pooled in registry.yaml, so each model appears as two entries: one think=0 (from stage 1) and one think=1 (from stage 2). The pick is the best k_tasks entry across ALL configurations (both stages) that clears the floor.

**Tie rule**: n-margin ≤ 2 tasks (n- = k_tasks_best - k_tasks_entry; ties are within 2 of best). Among tied configurations: tps_first (highest tok/s wins).

**Pick decision**:
1. Compute k_tasks for each `(model, think)` configuration across all registered run_ids.
2. Find the maximum k_tasks among configurations with rate ≥ 0.35.
3. If none clear the floor: NO PICK for stage 2 (combined stage 1+2 also NO PICK).
4. If exactly one clears: that is the pick.
5. If multiple clear and are within tie_margin=2: tps_first breaks the tie.

**Stage 1 and stage 2 run_ids are pooled only across configurations, never within one**: rows from run_id `20261112T202106Z_70ee1940` (think=0) and the stage 2 run_id (think=1) remain separate entries; they are never combined into a single (model) entry.

**What is NOT pre-registered**: exact stage 2 run_id (assigned at run time), exact tps/VRAM values.

## Planner v2 reserve — verdict threshold decision (2026-11-13)

**Decision**: reserve verdict thresholds for planner_v2 only, recalibrated BEFORE any reserve row exists.

| verdict | threshold |
|---------|-----------|
| CONFIRMED | k ≥ 5 of 12 |
| INCONCLUSIVE | k = 3 or 4 |
| DISCONFIRMED | k ≤ 2 |

**Rationale** (from user): the original 9/6-8/5 rule (designed for critic) gives only 1.5% chance of CONFIRMED at a true pass rate of 0.40 (23% even at 0.60), so it cannot discriminate. 5/12 = 0.417 matches the 0.35 floor bar used on MAIN tasks.

**Disclosure**: this change was made after the main results were seen (qwen3.5:9b think-on 12/30 = 0.400), but before any reserve data exists. The original thresholds (9/6) remain the default for all other roles including critic_v2_reserve.

**Implementation**: `runner.py` `_reserve_verdict` gains `confirmed_min=9, inconclusive_min=6` optional params (defaults unchanged — critic_v2_reserve behavior identical). `roles/planner_v2_reserve.yaml` sets `reserve_confirmed_min: 5` and `reserve_inconclusive_min: 3`. runner_commit re-stamped to `2fb34a5`. Commits: `2fb34a5` (runner.py change), `211831a` (re-stamp).

## Planner v2 stage 2 — launch history (2026-11-13)

Four launch attempts were made before the successful run. hw_profile rows are written at process start; run_log rows are written only when a task completes.

| attempt | PID | hw_profile_id | run_log rows | outcome |
|---------|-----|---------------|--------------|---------|
| 1 | 25492 | 27 | 0 | Exited immediately (exit code 1). Root cause: command used `--models qwen3.5:9b gemma4:e4b deepseek-r1:8b`; runner.py has no `--models` flag — models are positional. |
| 2 | 22976 | 28 | 0 | VRAM jumped to 7392 MiB (model loaded) but log file stayed empty. Root cause: `Start-Process` with PowerShell background jobs for stdout capture used full buffering; `PYTHONUNBUFFERED=1`/`python -u` not set. Killed with `Stop-Process -Id 22976 -Force` before any rows written. |
| 3 | 5740 | (none) | 0 | `System.Diagnostics.Process` with async background jobs; VRAM 789 MiB (no model loaded); process already exited before log capture began. No hw_profile row written (process exited before runner reached that point). Root cause unexplained. |
| 4 (live) | 6548 | 29 | 270 | Launched via Bash `run_in_background` with `PYTHONUNBUFFERED=1 python3 -u runner.py`. Run completed successfully. run_id `20261113T014915Z_43b060ae`. |

hw_profiles 27 and 28 are orphans (no run_log rows). hw_profile 29 is the live run.

## Planner v2 stage 2 results (2026-11-13)

**run_id**: `20261113T014915Z_43b060ae`
**role**: `roles/planner_v2_think.yaml` (role_hash `43b060aefca498f1`, runner_commit `af9ae05`)
**command**: `python3 -u runner.py roles/planner_v2_think.yaml qwen3.5:9b gemma4:e4b deepseek-r1:8b`
**hw_profile_id**: 29
**backup**: `C:\Claude\results_backup_planner_v2_stage2.db` (WAL checkpoint TRUNCATE first; run_logs=3544, hardware_profiles=29 verified)

**Row delta**: +270 (3274 → 3544). Per model: 90 rows each × 3 models ✓.

**Per-model breakdown** (re-evaluated from stored check_detail):

| model | think | passed | timeout | too_few_steps | too_many_steps | must_missed | other | median_tok/s | VRAM |
|-------|-------|--------|---------|---------------|----------------|-------------|-------|-------------|------|
| qwen3.5:9b | on | 30 | 0 | 0 | 1 | 59 | 0 | 41.4 | 5590/6602 MiB (84.7%) |
| gemma4:e4b | on | 19 | 0 | 1 | 0 | 70 | 0 | 147.6 | 475 MiB (vram_gpu_mb not measured) |
| deepseek-r1:8b | on | 11 | 9 | 4 | 11 | 55 | 0 | 48.4 | 6019 MiB (vram_gpu_mb not measured) |

Note: "passed/timeout/etc." are per-row counts (90 rows per model = 3 runs × 30 tasks). "must_missed" = verdict_ok=false (no step-count error) or verdict_ok=true+evidence_ok=false. vram_gpu_mb was recorded only for qwen3.5:9b (6602 MiB, 84.7%); gemma4:e4b and deepseek-r1:8b have vram_gpu_mb=NULL in the DB — no percentage can be computed for them.

**Ranking** (tie_margin=2 tasks, cost_rule=tps_first, floor=0.35):

| (model, think) | k_tasks/30 | rate | 95% CI | tok/s | verdict |
|---|---|---|---|---|---|
| qwen3.5:9b, think=on | 12/30 | 0.400 | [0.25, 0.58] | 41.5 | ABOVE FLOOR — computed PICK |
| gemma4:e4b, think=on | 7/30 | 0.233 | [0.12, 0.41] | 147.4 | below floor (PARTIAL) |
| gemma4:e4b, think=off | 7/30 | 0.233 | [0.12, 0.41] | 153.5 | below floor (PARTIAL) |
| qwen3.5:9b, think=off | 5/30 | 0.167 | [0.07, 0.34] | 45.8 | below floor (PARTIAL) |
| deepseek-r1:8b, think=on | 4/30 | 0.133 | [0.05, 0.30] | 47.9 | below floor (PARTIAL) |

Only qwen3.5:9b (think=on) clears floor=0.35. No tie to resolve. Computed PICK = qwen3.5:9b (think=on).
**declared_pick written** (commit `eb84168`): qwen3.5:9b, think=true. Reserve not run — superseded by blind audit verdict below.

**Majority-pass tasks (think=on)**:

qwen3.5:9b (12): plan2_disaster_recovery_backup_drill, plan2_dmarc_reject_rollout, plan2_dns_zone_cdn_cutover, plan2_k8s_drain_connection_pooling, plan2_leaked_secret_in_git, plan2_log_volume_reduction, plan2_offset_to_cursor_pagination, plan2_pricing_tier_migration, plan2_recurring_appointments_timezones, plan2_spot_instance_batch_jobs, plan2_stripe_webhook_idempotency_expiry, plan2_terraform_s3_state_migration

gemma4:e4b (7): plan2_dmarc_reject_rollout, plan2_dns_zone_cdn_cutover, plan2_email_platform_migration, plan2_leaked_secret_in_git, plan2_mfa_enforcement_rollout, plan2_offset_to_cursor_pagination, plan2_spot_instance_batch_jobs

deepseek-r1:8b (4): plan2_dns_zone_cdn_cutover, plan2_k8s_drain_connection_pooling, plan2_leaked_secret_in_git, plan2_spot_instance_batch_jobs

**Overlap with stage 1 think-off passes**:

| model | think-off (stage1) | think-on (stage2) | overlap |
|---|---|---|---|
| qwen3.5:9b | 5 tasks | 12 tasks | 3 (leaked_secret_in_git, offset_to_cursor_pagination, spot_instance_batch_jobs) |
| gemma4:e4b | 7 tasks | 7 tasks | 4 (dmarc_reject_rollout, dns_zone_cdn_cutover, leaked_secret_in_git, spot_instance_batch_jobs) |
| deepseek-r1:8b | 0 tasks (not in stage 1) | 4 tasks | — |

Note: task `difficulty` field is not set in planner_v2.yaml (all show `?`).

**Power settings**: monitor-timeout-ac restored to 10 min after run. standby-timeout-ac left at 0.

## Planner v2 blind audit / final verdict (2026-11-13)

**Sample**: 50 qwen3.5:9b think-on plans (30 checker-pass + 20 checker-fail), sampled from stage 2 run `20261113T014915Z_43b060ae`.

**Checker-pass precision**: 15/30 = 0.50 (Wilson 95% CI: 0.33–0.67)

**Checker-fail agreement**: 19/20

**Human-corrected task-level score**: 5/30 = 0.17 (task passes if ≥2 of 3 runs judged "handles hidden risk"), below the floor of 0.35.

**Cause**: keyword coverage with `min_groups=2` makes the hidden-risk group optional; incidental term matches inflate checker pass rate (e.g. "audit log" in `audit_log_volumes`, "legacy plan" in a mapping step).

**Verdict**: planner_v2 = **NO PICK** on instrument validity. Checker-computed 12/30 for qwen3.5:9b (think-on) is an upper bound. Reserve stage not run. No task or checker edits (freeze holds).

**Registry**: status changed to `NO_PICK`; `declared_pick` left in place with note that reserve is intentionally unrun. `best_candidate_seen` set to qwen3.5:9b (think-on) as unvalidated best-effort.

**Runtime path note**: the `declared_pick` `think=True` and `timeout_s=300` values in `planner_v2_reserve.yaml` were set via the role file; the runtime override path in `runner.py` (lines 866-873, `max(300, rt_timeout)`) was never exercised because the reserve was not run.

---

## Coder role rerun: qwen3.5:9b vs qwen2.5-coder:7b control (pre-registered 2026-11-22)

Written and committed before any call of this rerun. Nothing in it changes `registry.yaml`, `roles/` or the coder pick;
the user decides that after the report.

**What exists already.** qwen3.5:9b was in both registered coder runs, with the same settings and the same digest it has
today (`56671c2ab938`): 17/17 standard + 9/10 hard = 26/27 against qwen2.5-coder:7b 25/27 (majority of 3 per task).
qwen2.5-coder:7b became FINAL by the written rule below: 9b and 7b tied (7b's n- = 1 ≤ 2), and 7b is cheaper on VRAM
(5047 vs 6612 MB). Old paired split: only 9b passed parse_duration; only 7b passed none; both passed 25; neither passed
parse_key_value. This rerun repeats that comparison under today's Ollama (0.40.17; the registered runs had 0.40.15) and
today's sandbox.

**Design.**
- Tasks: `roles/coder.yaml` (hash `728c4f26e691c62e`, 17 tasks, tasks_sha `0cab5f57c48c94af`) and
  `roles/coder_hard_v1.yaml` (hash `638397a277ae0798`, 10 tasks, tasks_sha `e415200a87720c0c`), unchanged since the
  registered runs: 27 tasks.
- Request: `runner.ask` as in the registered runs: think false, temperature 0.2, num_ctx 8192, timeout 120 s. One call
  per answer, no escalation, no thinking fallback. Check: `runner.check` (same code extraction as commit 5bf77ec).
- Difference from the registered runs: the test code then ran on the host (`python -I` in a temp folder, 10 s); rule 2
  now requires a sandbox, so it runs in the Windows sandbox (pinned, not `auto`). The 7b control measures the effect
  of this and of the Ollama change.
- Models: qwen3.5:9b (digest `56671c2ab938`) and a qwen2.5-coder:7b control (digest `dae161e27b0e`), 3 runs per task
  each, 162 calls. Interleaved task by task: runs go A1 B1 A2 B2 A3 B3, with A = 9b on even task index and A = 7b on
  odd. Both digests are checked before the first call and before every call; a change or a missing model stops the run.
- Recorded per call: pass/fail, check detail, failure type, output and prompt tokens, tok/s, done_reason, wall time,
  load time, options sent, and `details` (model VRAM and loaded size from /api/ps, GPU memory used, hardware including
  GPU total and Ollama version, model digest).
- Output: `C:\Claude\logs\coder_rerun_9b_vs_7b_2026-11-22.json` only, saved after every call. No rows go to
  `runs/results.db`.
- Script: `coder_rerun.py` (sha256[:16] `2c0624d1e3cede99`, kept in the session scratchpad and copied to the log folder
  with the results). It refuses without `--go`, with a dirty tree, without this section in the committed NOTES.md, or if
  either role hash differs.
- Errors: the first Ollama error (connection, HTTP error) stops the run and is logged as ERROR, not counted as a fail.
  It resumes from where it stopped (`--resume`, the errored call redone) only after the user says so. A 120 s timeout is
  a failed call (failure type `timeout`), as in the registered runs, not an error.

**Decision rule: the coder role's existing written rule** (this file, "Pre-registered reading plan (coder role)" item 2,
"Amendment 2026-11-09" (a) and (b), and "Pre-registered hard task set" "Proportional margin rule"; implemented in
`recommend.py` `compute_tied_group`), applied to this session's two models only:
1. A model passes a task when at least 2 of its 3 runs pass.
2. Best = the model with more passed tasks. The other is tied if n- ≤ round(0.06 × 27) = 2, where n- is the number of
   tasks the best passes and it fails.
3. Pick = cheapest in the tied group: VRAM first, then tok/s. VRAM here is each model's median /api/ps VRAM in this
   session (the registered rule's nvidia-smi delta cannot be measured with both models loaded; this is recorded now,
   before any call).
4. Floor: `registry.yaml` has floor 0.0 for coder; the role files have `min_pass_rate: 0.5`. A model below 14/27 is
  not eligible.

So qwen3.5:9b replaces qwen2.5-coder:7b only if 9b passes more tasks than the 7b control, the 7b control's n- ≥ 3, and 9b
is at or above 14/27. Otherwise 7b stays. In advance:
- Equal task counts: 7b stays.
- 9b best with n- ≤ 2: tied, and the cheaper model by VRAM is picked (7b on the registered numbers); if this session's
  VRAM order were reversed, that is reported, and the user decides.
- Timeouts are fails and are not rerun. If 9b meets the rule despite a timeout, the result is "9b meets the rule"
  with every timeout listed.
- The exact two-sided sign test (McNemar) on discordant tasks, Wilson 95% CIs and speed are reported for information.
  They are not part of the rule; tok/s enters only as the written second tie-break.
- The 7b control is compared with the registered 7b result (25/27, failed parse_duration and parse_key_value); if they
  differ, that is reported. The rule uses only this session's paired results.
- The result is reported. `registry.yaml`, the declared pick and the pipeline default are not changed.

**Not run (2026-11-22).** Superseded: the role's tasks are saturated; a rerun cannot separate the models.
Next: a harder coder tier. No call was made; the script is kept as a record at `C:\Claude\logs\coder_rerun.py`.

---

## Recommender design rule: task ceiling (2026-11-22, no code yet)

A role whose top models pass >= 90% of its tasks cannot separate them; it needs a harder tier before a pick is FINAL.
The pick report must show this ceiling warning.

Basis: the coder role's 27 tasks (qwen3.5:9b 26/27, qwen2.5-coder:7b 25/27, both above 90%) tie the two models, while
on real tasks they differ (EXPERIMENTS_LOG E8: 9b 21/39 runs, 7b 10/39). Not yet in `recommend.py` or `registry.yaml`;
the current coder FINAL status is unchanged until the user decides.

---

## coder_hard_v2 tier run (pre-registered 2026-11-22)

Written and committed before any call. Nothing in it changes `registry.yaml`, the declared coder pick or the pipeline
default; the user decides after the report.

**Role file.** `roles/coder_hard_v2.yaml`, role_id `coder_hard_v2`, role_file_hash `01abadfc60597c2f`, tasks_sha
`8dc80f5e438bc4ed`, 12 tasks (4 medium: weighted_median, rle_encode, sliding_anomalies, point_in_triangle; 8 hard:
spearman_rank, euler_matrix, parse_maya_set_attr, parse_ini, compare_semver, render_template, clip_segment,
topological_sort). Generated by `scripts/make_coder_hard_v2_role.py` from `C:\Claude\pipeline_tasks\coder_hard_v2\`:
prompt = task.txt + "Return only Python code." (what `pipeline.py` sends), tests = tests.py byte for byte (ASCII only;
`runner.py` reads role files as UTF-8). Settings as coder_hard_v1: think false, temperature 0.2, num_ctx 8192, timeout
120 s, 3 runs per task, min_pass_rate 0.5. Each task has a reference.py (known-good) and a wrong.py (one plausible bug)
in its folder; `scripts/validate_coder_hard_v2.py` ran both against the role's tests in the Windows sandbox:
12/12 references pass, 12/12 wrong solutions fail (`runs/coder_hard_v2_validation.txt`).

**Candidates.** The 4 coder_hard_v1 models, with the digests in the coder_hard_v1 rows: qwen3.5:9b (`56671c2ab938`),
gemma4:e4b (`dc35e8d9c606`), granite4.1:8b (`444af1c4b2fe`), qwen2.5-coder:7b (`dae161e27b0e`).

**Run.** `experiments/run_coder_hard_v2.py --go`, 144 calls (12 tasks x 3 runs x 4 models), same request and check as
`runner.py` (`runner.ask`, `runner.check`), Windows sandbox. Order: for task k the four models rotate, starting at model
k mod 4 in the list above; within a task, run 1 for all four, then run 2, then run 3. Before every call: all four digests
are checked (a change or a missing model stops the run), the previous model is unloaded and the nvidia-smi baseline read;
`vram_gpu_mb` is the per-call nvidia-smi delta. Rows go to `runs/results.db` under one run_id (role_id `coder_hard_v2`);
tokens, done_reason, wall time and `details` go to `C:\Claude\logs\coder_hard_v2_<run_id>.json`. A 120 s timeout is a
failed row (failure type `timeout`), as in `runner.py`. Any other Ollama error writes no row (not counted as a fail),
is logged as ERROR in the JSON and stops the run; `--resume RUN_ID` continues only after the user says so.

**Decision rule** (the coder role's written rule; NOTES "Pre-registered reading plan (coder role)", "Amendment
2026-11-09" (a)/(b), "Proportional margin rule"), applied to this 12-task tier on its own:
1. A model passes a task when at least 2 of its 3 runs pass.
2. Best = the model with the most passed tasks. Another model is tied if n- ≤ round(0.06 × 12) = 1, where n- is the
   number of tasks the best passes and that model fails. If several models share the most passed tasks, all of them
   are in the tied group, and any other model must have n- ≤ 1 against each of them.
3. Floor: min_pass_rate 0.5, so a model below 6/12 is not eligible.
4. Pick = cheapest in the tied group: median per-call `vram_gpu_mb` first, then mean tok/s.
5. **Ceiling check** (design rule above): if the best model passes ≥ 90% of the tasks (11 or 12 of 12), the tier
   cannot separate the models: no pick changes, and the report says so.

Reported for information, not part of the rule: Wilson 95% CIs, per-run pass rates, the exact two-sided sign test
(McNemar) on discordant tasks for qwen3.5:9b vs qwen2.5-coder:7b, s/call, tok/s, VRAM, timeouts (each listed).

**How coder_hard_v2 combines with the existing coder tiers** (added 2026-11-22, before any call): the hard tier decides.
If coder_hard_v2 passes its ceiling check (best model < 11/12), its pick becomes the coder pick, provided the model
also meets min_pass_rate 0.5 on the 27 existing tasks (all 4 candidates do, per the registered runs: qwen3.5:9b 26/27,
qwen2.5-coder:7b 25/27, granite4.1:8b 24/27, gemma4:e4b 23/27). If coder_hard_v2 hits the ceiling, no pick changes.
The 27 old tasks are not pooled with the 12 (different Ollama version, host-run tests).

---

## coder_hard_v2 result and coder pick change (2026-11-22)

**Run.** run_id `20261122T202108Z_01abadfc`, commit `97a1d3a` (clean), role_file_hash `01abadfc60597c2f`, Ollama 0.40.17,
sandbox `windows-appcontainer:py3.11.9`, 144/144 rows (36 per model), 0 Ollama errors, digests as pre-registered.
Extras: `C:\Claude\logs\coder_hard_v2_20261122T202108Z_01abadfc.json`.

| model | tasks (2 of 3) | Wilson 95% | runs | Wilson 95% | vram_gpu_mb median | tok/s | s/call median | timeouts |
|---|---|---|---|---|---|---|---|---|
| qwen3.5:9b | 10/12 | 0.55-0.95 | 26/36 | 0.56-0.84 | 6610 | 46.4 | 23.5 | 0 |
| gemma4:e4b | 6/12 | 0.25-0.75 | 18/36 | 0.34-0.66 | 4951 | 171.5 | 16.0 | 0 |
| granite4.1:8b | 3/12 | 0.09-0.53 | 9/36 | 0.14-0.41 | 6521 | 48.2 | 13.0 | 0 |
| qwen2.5-coder:7b | 2/12 | 0.05-0.45 | 6/36 | 0.08-0.32 | 5049 | 57.3 | 10.7 | 1 (clip_segment r1) |

**Rule applied.** Best qwen3.5:9b 10/12; margin 1; n-: gemma4:e4b 4, granite4.1:8b 7, qwen2.5-coder:7b 8 (the last two
also below the 6/12 floor). Tied group: qwen3.5:9b alone. Ceiling check: 10/12 < 11, so the tier separates the models.
Combination rule (97a1d3a): qwen3.5:9b meets min_pass_rate 0.5 on the 27 older tasks (26/27), so **qwen3.5:9b becomes
the coder pick**. For information: qwen3.5:9b vs qwen2.5-coder:7b, only 9b passed 8 tasks (compare_semver,
euler_matrix, point_in_triangle, render_template, sliding_anomalies, spearman_rank, topological_sort,
weighted_median), only 7b none, both 2 (parse_ini, rle_encode), neither 2 (clip_segment, parse_maya_set_attr);
sign test p = 0.008.

**The two tasks no model passed** (each failing run's asserts re-run one by one in the sandbox from the saved outputs):
- clip_segment (tests compare with `math.isclose`, so no failure can be float rounding): 11 of 12 runs ran; they return
  None for segments that cross the rectangle (gemma r1/r2, granite r1/r3, 7b r2, 9b r2), keep unclipped endpoints
  (gemma r3, granite r2, 9b r1), raise IndexError (7b r3) or UnboundLocalError (9b r3). 7b r1 timed out. Typical
  broken asserts: #1 horizontal crossing, #3 reversed direction, #5 corner touch.
- parse_maya_set_attr: none is a rounding difference. Most runs reject every valid line (asserts #1-#5) with their
  own attribute check (qwen3.5:9b r1 splits ".translateX" on dots and rejects the empty first part; qwen2.5-coder:7b
  r1-r3, gemma r1/r3, granite r3, 9b r2 similar); granite r1/r2 keep only the first number of a list and accept
  trailing words (#2, #5, #8); gemma r2 calls float() on a tuple; 9b r3 has a SyntaxError.

**Pick change applied** (commit after this note): `registry.yaml` coder entry scores only this run (`run_ids`), keeps
the two older runs as `previous_run_ids` (not scored), floor 0.5, n_tasks_expected 12, declared_pick qwen3.5:9b, with
qwen2.5-coder:7b recorded as the previous pick (tied on the saturated 27-task tiers, chosen on VRAM). `recommend.py`
now prints the pick as qwen3.5:9b and has the ceiling warning. `pipeline.py`'s first call uses the pick with
`roles/coder.yaml` settings (think false); a bare `--escalate` asks qwen3.5:9b with thinking on.

**Time estimate.** 144 calls. Generation: 36 calls each at about 4 s (7b), 16 s (9b), 3 s (gemma4:e4b) and 8 s
(granite4.1:8b; no measured median, a guess) ≈ 19 min; unload, reload and sandbox check about 6 s per call ≈ 14 min.
About 35 minutes, longer if calls time out (120 s each at most).

## run_logs.logged_at cutover (2026-11-23)

**Bug.** `store.py` created `run_logs.logged_at` with `DEFAULT (datetime('now','utc'))`. SQLite's `'now'` is
already UTC and the `'utc'` modifier treats its input as local time, so every stored value is UTC plus the
machine's offset: +5 h here (EST; at 2026-11-23 03:38 UTC, `datetime('now')` gave 03:38 and
`datetime('now','utc')` gave 08:38). Example: coder_hard_v2 run `20261122T202108Z_01abadfc` started at
20:21 UTC; its first row has logged_at `2026-11-23 01:21:35`.

**Cutover.** Rows with id <= 3692 (3688 rows, logged_at `2026-11-10 02:21:16` to `2026-11-23 02:10:17` as
stored) keep the +5 h shift and are not rewritten; subtract 5 h to read them as UTC (all are after the
2026-11-01 DST change, so the offset is the same for every one). From the commit that adds this note
(code change made at 2026-11-23 03:39 UTC), `store.save_run` and `store.insert_stubs` write `logged_at`
explicitly as UTC, so rows from id 3693 on are UTC in this database too, whose stored column default stays
the old one; new databases get `DEFAULT (datetime('now'))`.
