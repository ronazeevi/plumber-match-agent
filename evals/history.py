"""שמירת הציונים ב-history.csv, והשוואה לציון הקודם."""

import csv
from pathlib import Path

PATH = Path(__file__).resolve().parent / "history.csv"
FIELDS = ["date", "commit", "suite", "prompt_version", "model", "passed", "total", "pass_rate", "tokens", "usd"]
MAX_DROP = 0.05
MAX_TOKEN_RATIO = 2.0


def baseline(suite: str, path: Path = PATH) -> dict | None:
    """השורה האחרונה של אותו פרומפט. None: עוד לא הייתה הרצה."""
    with path.open(encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["suite"] == suite]
    return rows[-1] if rows else None


def append(row: dict, path: Path = PATH) -> None:
    with path.open("a", encoding="utf-8", newline="") as handle:
        csv.DictWriter(handle, FIELDS, lineterminator="\n").writerow(row)


def regressions(row: dict, before: dict | None) -> list[str]:
    if before is None:
        return []
    problems = []
    old, new = float(before["pass_rate"]), row["pass_rate"]
    if old - new > MAX_DROP + 1e-9:
        problems.append(f"{row['suite']}: הציון ירד מ-{old:.0%} ל-{new:.0%}")
    # משווים טוקנים למקרה, כי מספר החזרות יכול להשתנות.
    old_tokens = int(before["tokens"]) / int(before["total"])
    new_tokens = row["tokens"] / row["total"]
    if old_tokens and new_tokens > MAX_TOKEN_RATIO * old_tokens:
        problems.append(f"{row['suite']}: פי {new_tokens / old_tokens:.1f} טוקנים למקרה")
    return problems
