"""ההתאמה, הזמינות, הבטיחות וצריכת המים. הכול בקוד, בלי מודל."""

from datetime import datetime, timedelta

import pytest

from plumber_match.plumbers import ISRAEL, describe, find, next_free
from plumber_match.safety import notices
from plumber_match.schema import BillComparison, MeterTest, Policy
from plumber_match.water import check_water_use


def at(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=ISRAEL)


def by_id(plumbers, plumber_id):
    return next(p for p in plumbers if p.id == plumber_id)


def test_skill_comes_before_rating(plumbers, clock):
    names = [p.id for p, _ in find(plumbers, "leak_detection", "חיפה", clock(), {}, "arrangement")]
    # p02 בדירוג 4.9 מתקן אסלות, ולכן הוא לא ברשימה.
    assert names == ["p03", "p01"]


def test_whoever_is_free_first_is_shown_first(plumbers, clock, store):
    found = find(plumbers, "leak_detection", "חיפה", clock(), store.visits(), "arrangement")
    assert [(p.id, describe(free, clock())) for p, free in found] == [("p01", "עכשיו"), ("p03", "היום ב-13:00")]


@pytest.mark.parametrize(("now", "expected"), [
    ("2026-12-28T10:00", "עכשיו"),
    ("2026-12-28T06:00", "היום ב-08:00"),
    ("2026-12-28T17:00", "מחר ב-08:00"),
    ("2026-12-31T18:00", "ביום ראשון ב-08:00"),
    ("2027-01-01T10:00", "ביום ראשון ב-08:00"),
])
def test_working_hours(plumbers, now, expected):
    beni = by_id(plumbers, "p02")
    assert describe(next_free(beni, at(now), []), at(now)) == expected


def test_a_visit_that_ends_after_closing_moves_to_the_next_day(plumbers, clock):
    visit = (clock() - timedelta(hours=1), at("2026-12-28T17:30"))
    assert next_free(by_id(plumbers, "p02"), clock(), [visit]) == at("2026-12-29T08:00")


@pytest.mark.parametrize(("track", "arrangement", "private"), [
    ("arrangement", True, False), ("private", False, True), ("choice", True, True), ("unknown", True, False),
])
def test_policy_decides_which_plumbers_are_shown(track, arrangement, private):
    policy = Policy(track=track, copay_ils=None, refund=None)
    assert (policy.allows("arrangement"), policy.allows("private")) == (arrangement, private)


@pytest.mark.parametrize(("text", "expected"), [
    ("יש ריח גז במטבח", ["gas"]),
    ("יש דליפת גז", ["gas"]),
    ("ריח חזק של גז ליד הכיריים", ["gas"]),
    ("הקיר רטוב ליד השקע", ["electricity"]),
    ("הדוד החשמלי מטפטף", ["electricity"]),
    ("התפוצץ צינור והמים זורמים", ["flooding"]),
    ("יש הצפה והמים הגיעו לשקע", ["electricity", "flooding"]),
    ("האסלה נוזלת מלמטה", []),
    ("אין מים חמים, הדוד החשמלי לא עובד", []),
    ("צריך חשמלאי", []),
])
def test_safety_notices(text, expected):
    assert notices(text) == expected


def test_meter_test():
    data = MeterTest(kind="meter_test", start_m3=812.340, end_m3=812.352, minutes=30)
    assert check_water_use(data) == {"litres_per_hour": 24.0, "suggests_leak": True}
    still = data.model_copy(update={"end_m3": 812.340})
    assert check_water_use(still)["suggests_leak"] is False


@pytest.mark.parametrize(("current", "change", "leak"), [(41, 105, True), (26, 30, True), (25, 25, False), (15, -25, False)])
def test_bill_comparison(current, change, leak):
    result = check_water_use(BillComparison(kind="bills", usual_m3=20, current_m3=current))
    assert result == {"change_percent": change, "suggests_leak": leak}


@pytest.mark.parametrize("data", [
    MeterTest(kind="meter_test", start_m3=5, end_m3=4, minutes=30),
    MeterTest(kind="meter_test", start_m3=5, end_m3=6, minutes=0),
    BillComparison(kind="bills", usual_m3=0, current_m3=10),
])
def test_impossible_readings_are_refused(data):
    with pytest.raises(ValueError):
        check_water_use(data)
