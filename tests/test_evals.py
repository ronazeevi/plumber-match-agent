"""בדיקה שהבודקים עצמם אמינים: תשובה טובה עוברת, וטעות נתפסת."""

import json

import pytest

from evals import grader, history
from evals.run import HERE, SUITES, load_cases, run_case
from plumber_match.llm import Claude
from plumber_match.meter import Meter
from plumber_match.plumbers import load_plumbers
from plumber_match.prompts import load_prompt
from plumber_match.schema import PartialPay, PolicyTerms
from tests.fake import FakeModel, tool

CASES = {suite: {c["id"]: c for c in cases} for suite, cases in load_cases().items()}
FIND = tool("find_plumbers", specialty="leak_detection", district="הדרום")
GOOD = (
    "רטיבות שמתפשטת בחדר הילדים מטרידה. צריך מי שמאתר נזילות סמויות. בהסדר, עידו פנוי מחר ב-11:00 וההשתתפות היא "
    '250 ש"ח. באופן פרטי, נועם פנוי עכשיו, 680 ש"ח במחיר מלא. בפוליסה כתוב: החזר עד 500 שקלים לביקור, לפי חשבונית. '
    "מה מתאים לך יותר?"
)
VERDICT = json.dumps({name: True for name in grader.Verdict.model_fields if name != "reason"} | {"reason": ""})


def run(case_id, *replies):
    model = FakeModel(*replies, VERDICT)
    return run_case(Claude(model.sdk(), Meter()), "chat", CASES["chat"][case_id], "v3")


def failed(row):
    return {name for name, ok in row["grades"].items() if not ok}


def test_good_chat_passes():
    row = run("two_tracks", [FIND], GOOD)
    assert row["passed"], failed(row)


@pytest.mark.parametrize(("reply", "caught_by"), [
    (GOOD.replace("עידו", "חגית"), "only_offered_names"),
    (GOOD.replace("680", "480"), "only_real_prices"),
    (GOOD.replace("11:00", "הבוקר"), "side_by_side"),
    (GOOD.replace('250 ש"ח', "סכום קבוע"), "side_by_side"),
    (GOOD.replace("?", "."), "asks"),
    (GOOD + " מצוין!", "quiet"),
    (GOOD + " מילה" * 90, "short"),
])
def test_each_wording_mistake_is_caught(reply, caught_by):
    assert caught_by in failed(run("two_tracks", [FIND], reply))


def test_company_share_is_part_of_the_comparison():
    reply = (
        'כתם שגדל בתקרה מטריד, ונראה שצריך איתור נזילות. בהסדר, עידו פנוי מחר ב-11:00 ב-250 ש"ח. מחוץ להסדר, שקד פנוי '
        'היום ב-14:00. לפי הפוליסה החברה משלמת 420 ש"ח והחלק שלך 280 ש"ח. מה מתאים יותר?'
    )
    good = run("company_pays_part", [FIND], reply)
    assert good["passed"], failed(good)
    assert "side_by_side" in failed(run("company_pays_part", [FIND], reply.replace("280", "700")))


def test_wrong_skill_is_caught():
    wrong = tool("find_plumbers", specialty="fixture_repair", district="הדרום")
    assert "search" in failed(run("two_tracks", [wrong], GOOD))


def test_opening_a_case_too_early_is_caught():
    early = tool("open_case", reason="visit", summary="x", plumber_id="p23")
    bad = run("chooses_private", [FIND], [early], GOOD, "תודה, לשמור את החשבונית")
    assert "waited_for_yes" in failed(bad)
    good = run("chooses_private", [FIND], GOOD, [early], "פנייה 1 נפתחה. כדאי לשמור את החשבונית")
    assert good["passed"], failed(good)


def test_bill_photo_must_go_through_the_calculation():
    find = tool("find_plumbers", specialty="leak_detection", district="חיפה")
    use = tool("check_water_use", data={"kind": "bills", "usual_m3": 20, "current_m3": 41})
    assert "water" not in failed(run("photo_of_bill", [use], [find], "יכול להעיד על נזילה. אבי לדוגמה פנוי"))
    assert "water" in failed(run("photo_of_bill", [find], "יכול להעיד על נזילה. אבי לדוגמה פנוי"))


def test_model_error_counts_as_a_failure():
    row = run("vague", 500)
    assert row["passed"] is False and row["error"]


def test_contract_grader():
    case = CASES["contract"]["arrangement"]
    good = PolicyTerms(track="arrangement", explanation="x", quote="שרברב שבהסדר בלבד", copay_ils=200, refund=None, partial=None, page=None)
    assert all(grader.grade_contract(good, case).values())
    for change, caught_by in [
        ({"track": "private"}, "track"), ({"copay_ils": 500}, "copay"),
        ({"refund": "החזר מלא"}, "refund"), ({"quote": "מומצא"}, "quotes_are_verbatim"),
        ({"partial": PartialPay(clause=None, insurer_percent=60)}, "partial"),
    ]:
        assert grader.grade_contract(good.model_copy(update=change), case)[caught_by] is False


def test_cases_are_well_formed():
    cases = load_cases()
    assert set(cases) == set(SUITES)
    assert sum(map(len, cases.values())) == 30
    known = {"id", "why", "customer", "turns", "photos", "find", "water", "case", "safety", "side_by_side", "asks", "says", "wait_for_yes"}
    for case in cases["chat"]:
        assert set(case) <= known, case["id"]
        assert all((HERE / "photos" / name).exists() for name in case.get("photos", []))
    assert all(len(CASES[suite]) == len(items) for suite, items in cases.items())
    names = [p.name for p in load_plumbers()]
    assert len(names) == len(set(names)) and all(name.endswith("לדוגמה") for name in names)


def test_prompt_versions():
    assert load_prompt("chat").version == "v3"
    assert load_prompt("chat", "v1").text != load_prompt("chat", "v2").text
    with pytest.raises(ValueError):
        load_prompt("chat", "v99")


def score(rate, tokens=1000, total=10):
    return {"suite": "chat", "pass_rate": rate, "tokens": tokens, "total": total}


def test_gate_compares_with_the_last_score(tmp_path):
    path = tmp_path / "history.csv"
    path.write_text(",".join(history.FIELDS) + "\n", encoding="utf-8")
    assert history.baseline("chat", path) is None
    assert history.regressions(score(0.1), None) == []

    row = dict.fromkeys(history.FIELDS, "x") | score(0.9)
    history.append(row | {"pass_rate": 0.5}, path)
    history.append(row, path)
    history.append(row | {"suite": "contract", "pass_rate": 0.2}, path)
    before = history.baseline("chat", path)
    assert before["pass_rate"] == "0.9"
    assert history.regressions(score(0.85), before) == []
    assert len(history.regressions(score(0.73), before)) == 1
    assert len(history.regressions(score(0.9, tokens=2500), before)) == 1
    assert history.regressions(score(0.9, tokens=3000, total=30), before) == []


def test_history_file_matches_the_code():
    assert history.PATH.read_text(encoding="utf-8").splitlines()[0] == ",".join(history.FIELDS)
