from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from src.env import Task, TextToSQLEnv
from src.verifier import verify_v1, verify_v2


def load_dotenv(env_path: Path = Path(".env")) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def build_prompt(task: Task) -> str:
    return (
        "You are a SQLite SQL expert. Given the database schema and a business question, "
        "write a single valid SQLite query that answers the question.\n\n"
        "Rules:\n"
        "1. Return ONLY ONE ```sql ... ``` code block containing a single SELECT (or WITH ... SELECT) statement.\n"
        "2. Do NOT include multiple SQL blocks, multiple statements, or any INSERT/UPDATE/DELETE/DROP statements.\n"
        "3. Follow the exact column order, rounding, and ORDER BY rules specified in the question.\n\n"
        f"Schema:\n```sql\n{task.schema_sql}\n```\n\n"
        f"Question:\n{task.question}\n"
    )


def call_gemini(
    api_key: str,
    model: str,
    prompt: str,
    temperature: float,
    max_retries: int = 5,
) -> str:
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": 1024,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    backoff = 5.0
    for attempt in range(1, max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates") or []
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            # Ignore internal thinking parts if present
            texts = [p.get("text", "") for p in parts if not p.get("thought") and "text" in p]
            return "\n".join(texts).strip()
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if e.code in (429, 500, 503) and attempt < max_retries:
                print(f"  [HTTP {e.code}] Rate limit/server busy. Sleeping {backoff:.0f}s (attempt {attempt}/{max_retries})...")
                time.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            raise RuntimeError(f"Gemini API HTTP {e.code}: {err_body}") from e
        except urllib.error.URLError as e:
            if attempt < max_retries:
                print(f"  [Network error] {e}. Sleeping {backoff:.0f}s...")
                time.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            raise

    return ""


def load_existing_keys(output_path: Path) -> set[tuple[int, int]]:
    done: set[tuple[int, int]] = set()
    if not output_path.exists():
        return done
    with output_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            done.add((int(rec["seed"]), int(rec["rollout_idx"])))
    return done


def summarize_file(output_path: Path) -> None:
    records = [
        json.loads(line)
        for line in output_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not records:
        print("No records found.")
        return

    total = len(records)
    v1_pass = sum(1 for r in records if r["v1_passed"])
    v2_pass = sum(1 for r in records if r["v2_passed"])

    by_seed: dict[int, list[bool]] = {}
    by_template: dict[str, list[bool]] = {}
    reasons = Counter(r["v2_reason"] for r in records)

    for r in records:
        by_seed.setdefault(r["seed"], []).append(r["v2_passed"])
        by_template.setdefault(r["template"], []).append(r["v2_passed"])

    n_tasks = len(by_seed)
    all_pass = sum(1 for vals in by_seed.values() if all(vals))
    all_fail = sum(1 for vals in by_seed.values() if not any(vals))
    mixed = n_tasks - all_pass - all_fail

    print("\n================ ROLLOUT SUMMARY ================")
    print(f"File          : {output_path}")
    print(f"Model         : {records[0]['model']} (temp={records[0]['temperature']})")
    print(f"Total rollouts: {total} ({n_tasks} tasks)")
    print(f"Verifier v1   : {v1_pass}/{total} PASS ({100.0 * v1_pass / total:.1f}%)")
    print(f"Verifier v2   : {v2_pass}/{total} PASS ({100.0 * v2_pass / total:.1f}%)")
    print(f"Task breakdown: {mixed} mixed (PASS+FAIL) | {all_pass} all-PASS | {all_fail} all-FAIL")
    print("\nBy template (v2 PASS):")
    for tmpl, vals in sorted(by_template.items()):
        p = sum(vals)
        print(f"  - {tmpl:<32}: {p}/{len(vals)} ({100.0 * p / len(vals):.1f}%)")
    print("\nVerifier v2 reasons:")
    for reason, cnt in reasons.most_common():
        print(f"  - {reason:<26}: {cnt}")
    print("=================================================")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Generate SQL rollouts using Gemini API.")
    parser.add_argument(
        "--model",
        default=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        help="Gemini model ID",
    )
    parser.add_argument("--start-seed", type=int, default=0)
    parser.add_argument("--num-tasks", type=int, default=8)
    parser.add_argument("--rollouts", type=int, default=4, help="Number of rollouts k per task")
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--sleep", type=float, default=2.5, help="Seconds to wait between API calls")
    parser.add_argument("--output", default="data/pilot_rollouts.jsonl")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or "THAY_KEY" in api_key:
        raise SystemExit("ERROR: Missing GEMINI_API_KEY in .env or environment variable.")

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    done = load_existing_keys(output_path)

    env = TextToSQLEnv()
    total_target = args.num_tasks * args.rollouts
    print(
        f"Running {args.num_tasks} tasks (seeds {args.start_seed}..{args.start_seed + args.num_tasks - 1}) "
        f"x {args.rollouts} rollouts = {total_target} total | model={args.model} | temp={args.temperature}"
    )
    if done:
        print(f"Resuming: {len(done)} rollouts already saved in {output_path}.")

    with output_path.open("a", encoding="utf-8") as fout:
        for seed in range(args.start_seed, args.start_seed + args.num_tasks):
            task = env.reset(seed)
            prompt = build_prompt(task)
            for k in range(args.rollouts):
                if (seed, k) in done:
                    continue
                t0 = time.time()
                raw_output = call_gemini(api_key, args.model, prompt, args.temperature)
                latency = round(time.time() - t0, 2)

                r1 = verify_v1(env, task, raw_output)
                r2 = verify_v2(env, task, raw_output)

                record: dict[str, Any] = {
                    "seed": seed,
                    "rollout_idx": k,
                    "template": task.template,
                    "difficulty": task.difficulty,
                    "model": args.model,
                    "temperature": args.temperature,
                    "question": task.question,
                    "raw_output": raw_output,
                    "extracted_sql": r2.extracted_sql,
                    "latency_sec": latency,
                    "v1_passed": r1.passed,
                    "v1_reason": r1.reason,
                    "v2_passed": r2.passed,
                    "v2_reason": r2.reason,
                    "v2_detail": r2.detail,
                }
                fout.write(json.dumps(record, ensure_ascii=False) + "\n")
                fout.flush()

                status = "PASS" if r2.passed else f"FAIL ({r2.reason})"
                print(f"[seed={seed:02d} k={k}] {task.template:<30} -> {status} ({latency}s)")

                if args.sleep > 0:
                    time.sleep(args.sleep)

    summarize_file(output_path)


if __name__ == "__main__":
    main()