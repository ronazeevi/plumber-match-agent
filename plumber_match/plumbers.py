"""רשימת השרברבים, הזמינות שלהם וההתאמה. הכול בקוד, בלי מודל."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

DATA = Path(__file__).resolve().parent.parent / "data"
ISRAEL = ZoneInfo("Asia/Jerusalem")
WORKDAYS = {6, 0, 1, 2, 3}  # ראשון עד חמישי, לפי datetime.weekday
MAX_SHOWN = 2  # מכל מסלול


@dataclass(frozen=True)
class Plumber:
    id: str
    name: str
    districts: tuple[str, ...]
    specialties: tuple[str, ...]
    skills: str
    rating: float
    raters: int
    hours: str
    busy_minutes: int
    track: str
    full_price: int | None


def load_plumbers(path: Path = DATA / "plumbers.yaml") -> list[Plumber]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Plumber(**(r | {"districts": tuple(r["districts"]), "specialties": tuple(r["specialties"])})) for r in rows]


def next_free(plumber: Plumber, now: datetime, visits: list[tuple[datetime, datetime]]) -> datetime:
    """הרגע הראשון שבו השרברב עובד ולא בביקור."""
    moment = now.astimezone(ISRAEL)
    while True:
        opening = _next_open(plumber.hours, moment)
        busy_until = max((end for start, end in visits if start <= opening < end), default=None)
        if busy_until is None:
            return opening
        moment = busy_until.astimezone(ISRAEL)


def _next_open(hours: str, moment: datetime) -> datetime:
    if hours == "24/7":
        return moment
    start, end = (time.fromisoformat(part) for part in hours.split("-"))
    day = moment.date()
    while True:
        if day.weekday() in WORKDAYS:
            opens = datetime.combine(day, start, ISRAEL)
            closes = datetime.combine(day, end, ISRAEL)
            if moment < closes:
                return max(moment, opens)
        day += timedelta(days=1)


def find(
    plumbers: list[Plumber],
    specialty: str,
    district: str,
    now: datetime,
    visits: dict[str, list[tuple[datetime, datetime]]],
    track: str,
) -> list[tuple[Plumber, datetime]]:
    """רק מי שיש לו המומחיות, באזור ובמסלול. הסדר: מי שפנוי קודם, ואז הדירוג."""
    fitting = [p for p in plumbers if p.track == track and specialty in p.specialties and district in p.districts]
    timed = [(p, next_free(p, now, visits.get(p.id, []))) for p in fitting]
    return sorted(timed, key=lambda item: (item[1], -item[0].rating, item[0].id))[:MAX_SHOWN]


def describe(moment: datetime, now: datetime) -> str:
    moment, now = moment.astimezone(ISRAEL), now.astimezone(ISRAEL)
    if moment <= now:
        return "עכשיו"
    days = (moment.date() - now.date()).days
    day = {0: "היום", 1: "מחר"}.get(days, f"ביום {'שני שלישי רביעי חמישי שישי שבת ראשון'.split()[moment.weekday()]}")
    return f"{day} ב-{moment:%H:%M}"
