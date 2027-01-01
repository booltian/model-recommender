"""
Combined 27-task coder table: 17 standard (run 20261109T212112Z_728c4f26) + 10 hard (run 20261110T030214Z_638397a2)
Roster: qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5-coder:7b
Tie rule: n- <= round(0.06 * N)  -->  N=27: n- <= 2
Cost tie-break: vram_gpu_mb (smi) first, then tok/s  (coder rule, not planner/critic)
"""
import sqlite3, math

db = sqlite3.connect(r'C:\Claude\model-recommender\runs\results.db')
db.row_factory = sqlite3.Row

ROSTER = ['qwen3.5:9b', 'gemma4:e4b', 'granite4.1:8b', 'qwen2.5-coder:7b']
STD_RUN  = '20261109T212112Z_728c4f26'
HARD_RUN = '20261110T030214Z_638397a2'

def majority_pass(passes):
    """Return 1 if majority of a list of 0/1 passed, else 0."""
    return 1 if sum(passes) > len(passes) / 2 else 0

def task_scores(run_id, models):
    """Return {model: {task_id: majority_pass}} for the given run."""
    rows = db.execute(
        'SELECT model, task_id, passed FROM run_logs WHERE run_id=? ORDER BY model, task_id, run',
        (run_id,)).fetchall()
    result = {m: {} for m in models}
    # group by model, task_id
    from collections import defaultdict
    groups = defaultdict(list)
    for r in rows:
        if r['model'] in models:
            groups[(r['model'], r['task_id'])].append(r['passed'])
    for (model, task_id), passes in groups.items():
        result[model][task_id] = majority_pass(passes)
    return result

def avg_tps(run_id, model):
    rows = db.execute('SELECT tps FROM run_logs WHERE run_id=? AND model=? AND tps IS NOT NULL', (run_id, model)).fetchall()
    vals = [r['tps'] for r in rows if r['tps']]
    return sum(vals)/len(vals) if vals else None

def vram(run_id, model):
    r = db.execute('SELECT vram_gpu_mb, model_total_mb, vram_used_mb FROM run_logs WHERE run_id=? AND model=? AND vram_gpu_mb IS NOT NULL LIMIT 1', (run_id, model)).fetchone()
    if r and r['vram_gpu_mb']:
        return r['vram_gpu_mb']
    r2 = db.execute('SELECT model_total_mb FROM run_logs WHERE run_id=? AND model=? AND model_total_mb IS NOT NULL LIMIT 1', (run_id, model)).fetchone()
    if r2 and r2['model_total_mb']:
        return r2['model_total_mb']
    return float('inf')

# --- Standard 17-task scores (use STD_RUN for the 4-model roster) ---
std_scores = task_scores(STD_RUN, ROSTER)
hard_scores = task_scores(HARD_RUN, ROSTER)

# Combined task pass per model
combined = {}
for model in ROSTER:
    std_tasks = std_scores[model]
    hard_tasks = hard_scores[model]
    total = sum(std_tasks.values()) + sum(hard_tasks.values())
    n_tasks = len(std_tasks) + len(hard_tasks)
    combined[model] = {
        'std_pass': sum(std_tasks.values()),
        'std_n': len(std_tasks),
        'hard_pass': sum(hard_tasks.values()),
        'hard_n': len(hard_tasks),
        'total_pass': total,
        'total_n': n_tasks,
    }

# Wilson CI
def wilson_ci(k, n, z=1.96):
    if n == 0: return (0.0, 1.0)
    p = k / n
    denom = 1 + z**2/n
    center = (p + z**2/(2*n)) / denom
    spread = z * math.sqrt(p*(1-p)/n + z**2/(4*n**2)) / denom
    return (max(0, center - spread), min(1, center + spread))

# Find best (highest total_pass; ties broken by VRAM then tok/s)
best_pass = max(c['total_pass'] for c in combined.values())

# Margin rule: n- = tasks where best passes and model fails  (on combined task set)
# Build per-task pass for best model
all_std_tasks = list(next(iter(std_scores.values())).keys())
all_hard_tasks = list(next(iter(hard_scores.values())).keys())

# Find best model for n- calculation (highest pass count; if tie, pick VRAM-first)
best_model_name = None
best_vram = float('inf')
best_tps = -1
for model in ROSTER:
    mp = combined[model]['total_pass']
    mv = vram(HARD_RUN, model)
    mt = avg_tps(HARD_RUN, model) or 0
    if mp > best_pass - 0.1:  # == best_pass
        if best_model_name is None or mv < best_vram or (mv == best_vram and mt > best_tps):
            best_model_name = model
            best_vram = mv
            best_tps = mt

print(f'Best model (by pass count): {best_model_name} ({combined[best_model_name]["total_pass"]}/{combined[best_model_name]["total_n"]})')
print()

# n- for each model
N = 27
margin = round(0.06 * N)  # = 2
print(f'Margin rule: tied if n- <= {margin} (round(0.06 * {N}))')
print()

rows_out = []
for model in ROSTER:
    c = combined[model]
    ci = wilson_ci(c['total_pass'], c['total_n'])
    tps = avg_tps(HARD_RUN, model) or 0
    vr = vram(HARD_RUN, model)

    # n- : tasks where best passes and this model fails (combined)
    n_minus = 0
    for task in all_std_tasks:
        if std_scores[best_model_name].get(task, 0) == 1 and std_scores[model].get(task, 0) == 0:
            n_minus += 1
    for task in all_hard_tasks:
        if hard_scores[best_model_name].get(task, 0) == 1 and hard_scores[model].get(task, 0) == 0:
            n_minus += 1

    tied = (n_minus <= margin)
    rows_out.append((model, c['std_pass'], c['hard_pass'], c['total_pass'], ci, tps, vr, n_minus, tied))

# Sort: total_pass desc, then vram asc, then tps desc
rows_out.sort(key=lambda x: (-x[3], x[6], -x[5]))

print('Combined 27-task table (17 std + 10 hard, majority-of-3 per task)')
print(f'{"model":<25} {"std":>4} {"hard":>4} {"comb":>5}  {"95% CI":<15} {"tok/s":>6}  {"vram_mb":>8}  {"n-":>3}  {"tied?"}')
print('-' * 90)
for (model, sp, hp, tp, ci, tps, vr, nm, tied) in rows_out:
    ci_str = f'[{ci[0]:.2f},{ci[1]:.2f}]'
    tie_str = 'TIE' if tied else 'NOT tied'
    print(f'{model:<25} {sp:>4} {hp:>4} {tp:>5}  {ci_str:<15} {tps:>6.1f}  {vr:>8}  {nm:>3}  {tie_str}')

print()
# Determine PICK from tied group
tied_rows = [(model, sp, hp, tp, ci, tps, vr, nm) for (model, sp, hp, tp, ci, tps, vr, nm, tied) in rows_out if tied]
if tied_rows:
    # sort tied group by vram asc, then tps desc
    tied_rows.sort(key=lambda x: (x[6], -x[5]))
    pick = tied_rows[0]
    print(f'PICK (cheapest in tied group, VRAM-first then tok/s): {pick[0]}')
    print(f'  vram_gpu_mb={pick[6]}  tok/s={pick[5]:.1f}  combined={pick[3]}/27')

db.close()
