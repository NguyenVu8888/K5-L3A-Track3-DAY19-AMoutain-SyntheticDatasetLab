from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any

from src.env import TextToSQLEnv
from src.verifier import verify_v1, verify_v2


def normalize_sql_for_dedupe(sql: str) -> str:
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    s = re.sub(r"--[^\n]*", " ", s)
    s = re.sub(r"\s+", " ", s).strip().rstrip(";").lower()
    return s


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-verify raw rollouts, filter, dedupe, and compute stats.")
    parser.add_argument("--input", default="data/raw_rollouts.jsonl")
    parser.add_argument("--out-dir", default="data")
    parser.add_argument("--audit-size", type=int, default=20)
    args = parser.parse_args()

    in_path = Path(args.input)
    if not in_path.exists():
        raise SystemExit(f"ERROR: Input file not found: {in_path}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_records = [
        json.loads(line)
        for line in in_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not raw_records:
        raise SystemExit("ERROR: Input file is empty.")

    env = TextToSQLEnv()
    kept_all: list[dict[str, Any]] = []
    kept_deduped: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    rescored: list[dict[str, Any]] = []

    seen_sql_keys: set[tuple[int, str]] = set()
    by_seed: dict[int, list[dict[str, Any]]] = {}
    by_template_total: Counter[str] = Counter()
    by_template_pass: Counter[str] = Counter()
    by_template_deduped: Counter[str] = Counter()
    reasons: Counter[str] = Counter()

    v1_pass_count = 0
    v2_pass_count = 0
    v1_only_pass_count = 0

    for rec in raw_records:
        seed = int(rec["seed"])
        task = env.reset(seed)
        raw_output = rec.get("raw_output", "")

        # Deterministic offline re-verification
        r1 = verify_v1(env, task, raw_output)
        r2 = verify_v2(env, task, raw_output)

        if r1.passed:
            v1_pass_count += 1
        if r2.passed:
            v2_pass_count += 1
        if r1.passed and not r2.passed:
            v1_only_pass_count += 1

        by_template_total[task.template] += 1
        reasons[r2.reason] += 1

        enriched = {
            "seed": seed,
            "rollout_idx": int(rec["rollout_idx"]),
            "template": task.template,
            "difficulty": task.difficulty,
            "model": rec.get("model"),
            "temperature": rec.get("temperature"),
            "question": task.question,
            "sql": r2.extracted_sql,
            "raw_output": raw_output,
            "v1_passed": r1.passed,
            "v1_reason": r1.reason,
            "v2_passed": r2.passed,
            "v2_reason": r2.reason,
            "v2_detail": r2.detail,
        }
        rescored.append(enriched)
        by_seed.setdefault(seed, []).append(enriched)

        if r2.passed:
            by_template_pass[task.template] += 1
            kept_all.append(enriched)
            norm_sql = normalize_sql_for_dedupe(r2.extracted_sql or "")
            key = (seed, norm_sql)
            if key not in seen_sql_keys:
                seen_sql_keys.add(key)
                by_template_deduped[task.template] += 1
                kept_deduped.append({
                    "seed": seed,
                    "rollout_idx": enriched["rollout_idx"],
                    "template": task.template,
                    "difficulty": task.difficulty,
                    "question": task.question,
                    "sql": r2.extracted_sql,
                    "model": enriched["model"],
                    "temperature": enriched["temperature"],
                    "verifier_version": "v2",
                })
        else:
            rejected.append({
                "seed": seed,
                "rollout_idx": enriched["rollout_idx"],
                "template": task.template,
                "difficulty": task.difficulty,
                "question": task.question,
                "v2_reason": r2.reason,
                "v2_detail": r2.detail,
                "extracted_sql": r2.extracted_sql,
                "raw_output": raw_output,
            })

    # Task-level stats & DPO preference pairs
    seeds_sorted = sorted(by_seed.keys())
    tasks_all_pass = 0
    tasks_all_fail = 0
    tasks_mixed = 0
    dpo_pairs: list[dict[str, Any]] = []

    for seed in seeds_sorted:
        items = by_seed[seed]
        passes = [x for x in items if x["v2_passed"]]
        fails = [x for x in items if not x["v2_passed"]]
        if len(passes) == len(items):
            tasks_all_pass += 1
        elif len(passes) == 0:
            tasks_all_fail += 1
        else:
            tasks_mixed += 1
            # Build unique (chosen, rejected) pairs for mixed tasks
            seen_pair = set()
            for p_item in passes:
                for f_item in fails:
                    pk = (
                        normalize_sql_for_dedupe(p_item["sql"] or ""),
                        normalize_sql_for_dedupe(f_item["sql"] or f_item["raw_output"]),
                    )
                    if pk in seen_pair:
                        continue
                    seen_pair.add(pk)
                    dpo_pairs.append({
                        "seed": seed,
                        "template": p_item["template"],
                        "question": p_item["question"],
                        "chosen_sql": p_item["sql"],
                        "rejected_sql": f_item["sql"],
                        "rejected_raw_output": f_item["raw_output"],
                        "rejected_reason": f_item["v2_reason"],
                    })

    # Write output JSONL files
    def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
        with path.open("w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    write_jsonl(out_dir / "dataset_kept.jsonl", kept_deduped)
    write_jsonl(out_dir / "dataset_rejected.jsonl", rejected)
    write_jsonl(out_dir / "dpo_pairs.jsonl", dpo_pairs)

    # Stratified random audit sample (fixed seed=42) for manual human verification
    rng = random.Random(42)
    pass_pool = [x for x in rescored if x["v2_passed"]]
    fail_pool = [x for x in rescored if not x["v2_passed"]]
    rng.shuffle(pass_pool)
    rng.shuffle(fail_pool)
    n_fail_audit = min(len(fail_pool), args.audit_size // 2)
    n_pass_audit = min(len(pass_pool), args.audit_size - n_fail_audit)
    audit_sample = pass_pool[:n_pass_audit] + fail_pool[:n_fail_audit]
    write_jsonl(out_dir / "audit_sample.jsonl", audit_sample)

    total = len(raw_records)
    n_tasks = len(seeds_sorted)
    rollouts_per_task = sorted({len(v) for v in by_seed.values()})

    by_template_stats = {}
    for tmpl in sorted(by_template_total.keys()):
        t_tot = by_template_total[tmpl]
        t_pass = by_template_pass[tmpl]
        by_template_stats[tmpl] = {
            "total_rollouts": t_tot,
            "v2_pass": t_pass,
            "v2_pass_rate": round(t_pass / t_tot, 4),
            "kept_after_dedupe": by_template_deduped[tmpl],
            "rejected": t_tot - t_pass,
        }

    stats = {
        "input_file": str(in_path),
        "model": raw_records[0].get("model"),
        "temperature": raw_records[0].get("temperature"),
        "seed_range": [seeds_sorted[0], seeds_sorted[-1]],
        "num_tasks": n_tasks,
        "rollouts_per_task": rollouts_per_task[0] if len(rollouts_per_task) == 1 else rollouts_per_task,
        "total_rollouts": total,
        "v1_pass_count": v1_pass_count,
        "v1_pass_rate": round(v1_pass_count / total, 4),
        "v2_pass_count": v2_pass_count,
        "v2_pass_rate": round(v2_pass_count / total, 4),
        "v1_only_pass_count": v1_only_pass_count,
        "kept_before_dedupe": len(kept_all),
        "kept_after_dedupe": len(kept_deduped),
        "duplicate_pass_removed": len(kept_all) - len(kept_deduped),
        "rejected_count": len(rejected),
        "dpo_pairs_count": len(dpo_pairs),
        "tasks_with_at_least_1_pass": tasks_all_pass + tasks_mixed,
        "tasks_mixed_pass_fail": tasks_mixed,
        "tasks_all_pass": tasks_all_pass,
        "tasks_all_fail": tasks_all_fail,
        "failure_reasons": dict(reasons.most_common()),
        "by_template": by_template_stats,
        "audit_sample_size": len(audit_sample),
    }

    stats_path = out_dir / "stats.json"
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("\n================ FINAL DATASET STATS ================")
    print(f"Tasks / Rollouts    : {n_tasks} tasks (seeds {seeds_sorted[0]}..{seeds_sorted[-1]}) x {stats['rollouts_per_task']} = {total} rollouts")
    print(f"Model / Temp        : {stats['model']} | temp={stats['temperature']}")
    print(f"Verifier v1 PASS    : {v1_pass_count}/{total} ({100.0 * v1_pass_count / total:.1f}%)")
    print(f"Verifier v2 PASS    : {v2_pass_count}/{total} ({100.0 * v2_pass_count / total:.1f}%)")
    print(f"Kept after dedupe   : {len(kept_deduped)} unique PASS (removed {len(kept_all) - len(kept_deduped)} duplicates)")
    print(f"Rejected (FAIL)     : {len(rejected)} rollouts saved to {out_dir / 'dataset_rejected.jsonl'}")
    print(f"DPO pairs (mixed)   : {len(dpo_pairs)} pairs saved to {out_dir / 'dpo_pairs.jsonl'}")
    print(f"Task breakdown      : {tasks_mixed} mixed | {tasks_all_pass} all-PASS | {tasks_all_fail} all-FAIL")
    print(f"Audit sample        : {len(audit_sample)} samples ({n_pass_audit} PASS + {n_fail_audit} FAIL) -> {out_dir / 'audit_sample.jsonl'}")
    print(f"Stats JSON written  : {stats_path}")
    print("=====================================================")


if __name__ == "__main__":
    main()