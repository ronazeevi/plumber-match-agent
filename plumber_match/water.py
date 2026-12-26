"""צריכת מים. החישוב בקוד, כדי שהמודל לא יטעה במספרים."""

from .schema import BillComparison, MeterTest

UNUSUAL_RISE = 0.30  # החלטה שלנו, עוד לא נמדדה מול מקרים אמיתיים


def check_water_use(data: MeterTest | BillComparison) -> dict:
    """התוצאה היא רמז ולא הוכחה. גם אורחים, גינה או בריכה מעלים צריכה."""
    if isinstance(data, MeterTest):
        if data.minutes <= 0 or data.end_m3 < data.start_m3:
            raise ValueError("The readings do not fit together. Ask the customer to check them.")
        litres = (data.end_m3 - data.start_m3) * 1000
        return {"litres_per_hour": round(litres / data.minutes * 60, 1), "suggests_leak": litres > 0}
    if data.usual_m3 <= 0 or data.current_m3 < 0:
        raise ValueError("The amounts do not fit together. Ask the customer to check them.")
    change = data.current_m3 / data.usual_m3 - 1
    return {"change_percent": round(change * 100), "suggests_leak": change >= UNUSUAL_RISE}
