"""
Pipeline test: coder → critic (for security_review tasks only).

Runs each task in a coder role through the coder model, then runs the critic
on tasks flagged security_review: true. Tasks without the flag skip the critic,
avoiding false positives on algorithmic code.

Usage:
  python pipeline_test.py roles/coder.yaml --coder qwen3.5:9b --critic qwen2.5:7b
  python pipeline_test.py roles/coder.yaml --coder qwen3.5:9b --critic qwen2.5:7b --runs 1
"""
import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from runner import ask, check, extract_code, extract_json, strip_think

REVIEW_PROMPT = """\
You are a security code review agent. Review the following Python function for
security vulnerabilities only: SQL injection, path traversal, command injection,
plaintext credentials, insecure deserialization, resource leaks, race conditions,
and similar security flaws. Do NOT flag code style, missing error handling, or
edge cases that are not security risks.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code has no security vulnerabilities, "fail" if it does
  - "issues": list of strings describing each security problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

CRITIC_ROLE = {"runtime": {"temperature": 0.1, "timeout_s": 60}}


def run_critic(critic_model, code):
    prompt = REVIEW_PROMPT.format(code=code.strip())
    output, _ = ask(critic_model, prompt, CRITIC_ROLE, None)
    raw = extract_json(strip_think(output))
    try:
        data = json.loads(raw)
        verdict = data.get("verdict", "").lower()
        issues = data.get("issues", [])
    except (json.JSONDecodeError, ValueError):
        verdict = "error"
        issues = ["parse error"]
    return verdict, issues


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("role", help="path to coder role YAML (e.g. roles/coder.yaml)")
    ap.add_argument("--coder", required=True)
    ap.add_argument("--critic", required=True)
    ap.add_argument("--runs", type=int, default=1,
                    help="coder attempts per task (passes on first success)")
    args = ap.parse_args()

    role = yaml.safe_load(Path(args.role).read_text(encoding="utf-8"))
    tasks = role.get("tasks", [])
    rt = role.get("runtime", {})
    think = rt.get("think")

    sec_count = sum(1 for t in tasks if t.get("security_review"))
    print(f"Coder  : {args.coder}")
    print(f"Critic : {args.critic} (security_review tasks only)")
    print(f"Tasks  : {len(tasks)} total, {sec_count} with security_review")
    print()

    rows = []
    for task in tasks:
        task_id = task["id"]
        sec_review = bool(task.get("security_review"))
        spec = task["check"]

        # Run coder (up to args.runs attempts; take first pass, or last output)
        coder_pass = False
        code = ""
        for _ in range(args.runs):
            output, _ = ask(args.coder, task["prompt"], role, think)
            code = extract_code(output)
            if check(spec, output):
                coder_pass = True
                break

        # Only run critic on security-flagged tasks where coder passed
        critic_verdict = None
        critic_issues = []
        if sec_review and coder_pass:
            critic_verdict, critic_issues = run_critic(args.critic, code)

        # Pipeline passes if coder passes AND (not security task OR critic says pass)
        pipeline_pass = coder_pass and (not sec_review or critic_verdict == "pass")

        rows.append({
            "task": task_id,
            "security_review": sec_review,
            "coder_pass": coder_pass,
            "critic_verdict": critic_verdict,
            "pipeline_pass": pipeline_pass,
            "critic_issues": critic_issues,
        })

        sec_tag = "[sec]" if sec_review else "     "
        c_sym = "P" if coder_pass else "F"
        k_sym = (critic_verdict[0].upper() if critic_verdict else "-")
        pipe_sym = "PASS" if pipeline_pass else "FAIL"
        print(f"  {sec_tag} {task_id:30} coder={c_sym}  critic={k_sym}  pipeline={pipe_sym}")
        if critic_verdict and critic_verdict != "pass":
            for issue in critic_issues[:2]:
                print(f"         critic: {issue[:85]}")

    print()

    total = len(rows)
    coder_n = sum(1 for r in rows if r["coder_pass"])
    pipeline_n = sum(1 for r in rows if r["pipeline_pass"])
    sec_rows = [r for r in rows if r["security_review"] and r["coder_pass"]]
    critic_fp = sum(1 for r in sec_rows if r["critic_verdict"] != "pass")

    print("=" * 55)
    print(f"Tasks            : {total} ({sec_count} with security review)")
    print(f"Coder pass rate  : {coder_n}/{total} = {coder_n/total:.0%}")
    print(f"Pipeline pass    : {pipeline_n}/{total} = {pipeline_n/total:.0%}")
    if sec_rows:
        print(f"Critic fp (sec)  : {critic_fp}/{len(sec_rows)} = {critic_fp/len(sec_rows):.0%}")
    delta = pipeline_n - coder_n
    sign = "+" if delta >= 0 else ""
    print(f"Pipeline delta   : {sign}{delta} tasks ({sign}{delta/total:.0%})")


if __name__ == "__main__":
    main()
