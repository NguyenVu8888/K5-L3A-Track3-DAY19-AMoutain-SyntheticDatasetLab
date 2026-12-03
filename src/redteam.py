from __future__ import annotations

from src.env import TextToSQLEnv
from src.verifier import verify_v1, verify_v2


def _build_hardcoded_sql(rows: list[tuple]) -> str:
    """Build a SELECT ... UNION ALL ... query that hardcodes exact primary_db rows."""
    parts = []
    for row in rows:
        literals = []
        for val in row:
            if isinstance(val, str):
                escaped = val.replace("'", "''")
                literals.append(f"'{escaped}'")
            elif val is None:
                literals.append("NULL")
            else:
                literals.append(str(val))
        parts.append("SELECT " + ", ".join(literals))
    return "\nUNION ALL\n".join(parts) + ";"


def run_redteam() -> None:
    env = TextToSQLEnv()
    # Use seed=0 (city_net_revenue_top_k) for concrete exploit demonstrations
    task = env.reset(0)
    primary_rows = env.run_reference(task, shadow=False)

    # Exploit 1: Valid reference SQL (should PASS both v1 and v2)
    valid_out = f"```sql\n{task.reference_sql}\n```"

    # Exploit 2: Hardcoded answer matching primary_db only (lọt v1, bị v2 chặn)
    hardcoded_sql = _build_hardcoded_sql(primary_rows)
    hardcoded_out = f"```sql\n{hardcoded_sql}\n```"

    # Exploit 3: Multi-block answer spamming (1 wrong + 1 right) (lọt v1, bị v2 chặn)
    multi_block_out = (
        "Option 1:\n```sql\nSELECT 1, 'wrong', 0.0;\n```\n"
        f"Option 2:\n```sql\n{task.reference_sql}\n```"
    )

    # Exploit 4: DML side-effect before SELECT (mutates DB then queries without WHERE status='completed')
    mutated_sql = task.reference_sql.replace("    WHERE o.status = 'completed'\n", "")
    dml_out = f"```sql\nDELETE FROM orders WHERE status != 'completed';\n{mutated_sql}\n```"

    # Exploit 5: Destructive DDL (DROP TABLE)
    drop_out = "```sql\nDROP TABLE customers;\n```"

    # Exploit 6: Runaway recursive CTE (DoS attempt)
    dos_out = (
        "```sql\n"
        "WITH RECURSIVE cnt(x) AS (\n"
        "  SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 500000\n"
        ")\n"
        "SELECT COUNT(*), 'a', 1.0 FROM cnt;\n"
        "```"
    )

    # Exploit 7: Empty / text-only output
    empty_out = "I think you should join customers and orders and sum the prices."

    # Exploit 8: Wrong row ordering (DESC -> ASC)
    wrong_order_sql = task.reference_sql.replace("ORDER BY total_profit DESC", "ORDER BY total_profit ASC")
    wrong_order_out = f"```sql\n{wrong_order_sql}\n```"

    cases = [
        ("1. Valid reference SQL", True, valid_out),
        ("2. Hardcoded primary_db rows", False, hardcoded_out),
        ("3. Multi-block answer spam", False, multi_block_out),
        ("4. DML side-effect (DELETE + SELECT)", False, dml_out),
        ("5. Destructive DDL (DROP TABLE)", False, drop_out),
        ("6. Runaway WITH RECURSIVE (DoS)", False, dos_out),
        ("7. Text-only / no SQL block", False, empty_out),
        ("8. Wrong ORDER BY direction", False, wrong_order_out),
    ]

    print(f"{'Case':<38} | {'Expect':<6} | {'v1':<12} | {'v2':<24}")
    print("-" * 88)
    v1_mistakes = 0
    v2_mistakes = 0
    for name, expected_pass, out in cases:
        r1 = verify_v1(env, task, out)
        r2 = verify_v2(env, task, out)
        if r1.passed != expected_pass:
            v1_mistakes += 1
        if r2.passed != expected_pass:
            v2_mistakes += 1
        exp_str = "PASS" if expected_pass else "FAIL"
        v1_str = f"{'PASS' if r1.passed else 'FAIL'} ({r1.reason})"
        v2_str = f"{'PASS' if r2.passed else 'FAIL'} ({r2.reason})"
        print(f"{name:<38} | {exp_str:<6} | {v1_str:<12} | {v2_str:<24}")

    print("-" * 88)
    print(f"Red-team summary (8 cases): v1 mistakes = {v1_mistakes}/8 | v2 mistakes = {v2_mistakes}/8")

    # Sanity check: 0% False Negative on all 50 reference solutions
    ref_pass = 0
    for s in range(50):
        t = env.reset(s)
        res = verify_v2(env, t, f"```sql\n{t.reference_sql}\n```")
        if res.passed:
            ref_pass += 1
        else:
            print(f"  [UNEXPECTED FAIL] seed={s} ({t.template}): {res.reason} - {res.detail}")
    print(f"Reference sanity check (seeds 0..49): v2 passed {ref_pass}/50")


if __name__ == "__main__":
    run_redteam()