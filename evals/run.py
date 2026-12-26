"""הרצת ההערכה מול המודל. בתשלום.

python -m evals.run --repeats 3 --record         # הכול, ושמירת הציון ב-history.csv
python -m evals.run chat --versions v1 v2        # השוואת גרסאות של פרומפט אחד
python -m evals.run chat --case gas_smell        # מקרה אחד, בזמן עבודה
python -m evals.run --repeats 3 --gate           # נכשל אם הציון ירד (כך זה רץ ב-GitHub Actions)
"""

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import anthropic
import pydantic
import yaml
from dotenv import load_dotenv

from evals import grader, history
from plumber_match import llm
from plumber_match.chat import photo_block, run_turn
from plumber_match.contract import QUESTION, contract_block
from plumber_match.errors import AgentError, BudgetError
from plumber_match.llm import MODEL, Claude, ask
from plumber_match.meter import Meter
from plumber_match.plumbers import ISRAEL, load_plumbers
from plumber_match.prompts import load_prompt
from plumber_match.schema import PolicyTerms
from plumber_match.store import Store, load_customers

HERE = Path(__file__).resolve().parent
RUN_BUDGET_USD = 8.0
MONDAY_MORNING = "2026-12-28T10:00"


def run_chat(client: Claude, case: dict, version: str) -> dict:
    """שיחה שלמה דרך אותו קוד שהאפליקציה מריצה, עם מסד זמני ושעון קבוע."""
    now = datetime.fromisoformat(MONDAY_MORNING).replace(tzinfo=ISRAEL)
    photos = [photo_block((HERE / "photos" / name).read_bytes()) for name in case.get("photos", [])]
    plumbers = load_plumbers()
    customer = load_customers()[case["customer"]]
    with tempfile.TemporaryDirectory() as folder:
        store = Store(Path(folder) / "eval.db", now=lambda: now)
        store.seed_visits(plumbers)
        chat = store.new_chat(customer, version)
        for text in case["turns"]:
            for _ in run_turn(client, store, customer, chat, plumbers, text, photos):
                pass
            photos = []
    grades = grader.grade_chat(chat.messages, case, plumbers)
    tone, reason = grader.judge_chat(client, chat.messages)
    transcript = [event for turn in grader.split_turns(chat.messages) for event in turn]
    return {"grades": grades | tone, "judge": reason, "output": transcript}


def run_contract(client: Claude, case: dict, version: str) -> dict:
    # בלי check_terms: ההערכה בודקת את המודל עצמו.
    block = contract_block("policy.txt", case["text"].encode())
    output = ask(client, "contract", [block, {"type": "text", "text": QUESTION}], PolicyTerms, version)
    return {"grades": grader.grade_contract(output, case), "output": output.model_dump()}


SUITES = {"chat": run_chat, "contract": run_contract}


def load_cases() -> dict[str, list[dict]]:
    return yaml.safe_load((HERE / "cases.yaml").read_text(encoding="utf-8"))


def run_case(client: Claude, suite: str, case: dict, version: str) -> dict:
    row = {"suite": suite, "case": case["id"], "version": version}
    try:
        result = SUITES[suite](client, case, version)
    except (anthropic.AuthenticationError, BudgetError):
        raise
    except (anthropic.APIError, AgentError, pydantic.ValidationError) as error:
        return row | {"passed": False, "grades": {}, "error": str(error)}
    return row | {"passed": all(result["grades"].values())} | result


def run_suite(client: Claude, suite: str, version: str, repeats: int, only: str | None = None) -> tuple[list[dict], dict]:
    """מחזיר את הפירוט, ושורה אחת ל-history.csv."""
    tokens, usd = client.meter.tokens_in + client.meter.tokens_out, client.meter.usd
    rows = []
    for case in [c for c in load_cases()[suite] if only in (None, c["id"])]:
        for _ in range(repeats):
            row = run_case(client, suite, case, version)
            rows.append(row)
            failed = [name for name, ok in row["grades"].items() if not ok]
            print(suite, version, case["id"], "PASS" if row["passed"] else f"FAIL {row.get('error', failed)}")
    passed = sum(r["passed"] for r in rows)
    return rows, {
        "date": datetime.now(timezone.utc).date().isoformat(),
        "commit": _commit(),
        "suite": suite,
        "prompt_version": version,
        "model": MODEL,
        "passed": passed,
        "total": len(rows),
        "pass_rate": round(passed / len(rows), 4),
        "tokens": client.meter.tokens_in + client.meter.tokens_out - tokens,
        "usd": round(client.meter.usd - usd, 4),
    }


def _commit() -> str:
    done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True)
    return done.stdout.strip() or "unknown"


def summarise(rows: list[dict], scores: list[dict]) -> str:
    lines = ["| פרומפט | גרסה | עברו | לפני | טוקנים | עלות | נכשלו לפי בודק |", "|---|---|---|---|---|---|---|"]
    for score in scores:
        mine = [r for r in rows if (r["suite"], r["version"]) == (score["suite"], score["prompt_version"])]
        failures = Counter(name for r in mine for name, ok in r["grades"].items() if not ok)
        failures["error"] = sum("error" in r for r in mine)
        detail = ", ".join(f"{k}: {v}" for k, v in sorted(failures.items()) if v) or "אין"
        before = history.baseline(score["suite"])
        old = f"{before['passed']}/{before['total']}" if before else "אין עדיין"
        lines.append(
            f"| {score['suite']} | {score['prompt_version']} | {score['passed']}/{score['total']} | {old} "
            f"| {score['tokens']:,} | ${score['usd']:.2f} | {detail} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="הערכת הפרומפטים")
    parser.add_argument("suites", nargs="*", metavar="suite", help=f"מתוך: {', '.join(SUITES)}. ברירת המחדל: הכול")
    parser.add_argument("--versions", nargs="+", help="ברירת המחדל: הגרסה הפעילה")
    parser.add_argument("--case", help="מזהה של מקרה אחד, מתוך suite אחד")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--record", action="store_true", help="הוספת הציון ל-history.csv")
    parser.add_argument("--gate", action="store_true", help="כישלון אם הציון ירד או שהעלות קפצה")
    args = parser.parse_args()
    suites = args.suites or list(SUITES)
    if unknown := set(suites) - set(SUITES):
        parser.error(f"לא מוכר: {', '.join(sorted(unknown))}")
    if args.repeats < 1:
        parser.error("--repeats חייב להיות 1 לפחות")
    if args.versions and (len(suites) > 1 or args.record or args.gate):
        parser.error("--versions משווה גרסאות של פרומפט אחד, בלי --record ובלי --gate")

    if args.case and (len(suites) > 1 or args.record or args.gate):
        parser.error("--case דורש suite אחד, בלי --record ובלי --gate")
    if args.case and args.case not in {c["id"] for c in load_cases()[suites[0]]}:
        parser.error(f"אין מקרה בשם {args.case}")

    load_dotenv()
    client = Claude(llm.sdk(), Meter(RUN_BUDGET_USD))
    rows, scores = [], []
    for suite in suites:
        for version in [load_prompt(suite, v).version for v in args.versions or [None]]:
            details, score = run_suite(client, suite, version, args.repeats, args.case)
            rows += details
            scores.append(score)

    table = summarise(rows, scores)
    problems = [p for score in scores for p in history.regressions(score, history.baseline(score["suite"]))]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = HERE / "results" / f"{stamp}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"model": MODEL, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    out.with_suffix(".md").write_text("\n\n".join([table, *problems]) + "\n", encoding="utf-8")
    print(f"\n{table}\n\nפירוט מלא: {out}")
    if args.record:
        for score in scores:
            history.append(score)
    if args.gate and problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
