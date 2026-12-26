"""מונה טוקנים ודולרים, ותקרת הוצאה. המחירים מהמחירון ב-26.12.2026."""

import threading

from .errors import BudgetError

# דולר למיליון טוקנים: קלט, כתיבה למטמון, קריאה מהמטמון, פלט.
PRICES = {
    "claude-opus-5-6": (4.0, 5.0, 0.20, 20.0),
    "claude-sonnet-5-6": (2.0, 2.5, 0.10, 10.0),
}
# מודל חלופי שלא מופיע כאן נספר לפי מחיר גבוה, כדי לא לספור פחות מדי.
UNKNOWN_MODEL = (5.0, 6.25, 0.50, 25.0)
SEARCH = 0.01


def cost(model: str, usage) -> float:
    price_in, price_write, price_read, price_out = PRICES.get(model, UNKNOWN_MODEL)
    tools = usage.server_tool_use
    return (
        usage.input_tokens * price_in
        + (usage.cache_creation_input_tokens or 0) * price_write
        + (usage.cache_read_input_tokens or 0) * price_read
        + usage.output_tokens * price_out
    ) / 1_000_000 + (tools.web_search_requests * SEARCH if tools else 0)


class Meter:
    """התקרה נבדקת לפני כל קריאה. קריאות שכבר רצות במקביל יכולות לחרוג ממנה מעט."""

    def __init__(self, limit_usd: float | None = None, already_spent: float = 0.0):
        self.limit_usd = limit_usd
        self.already_spent = already_spent
        self.usd = 0.0
        self.tokens_in = 0
        self.tokens_out = 0
        self._lock = threading.Lock()

    @property
    def exhausted(self) -> bool:
        return self.limit_usd is not None and self.already_spent + self.usd >= self.limit_usd

    def check(self) -> None:
        if self.exhausted:
            raise BudgetError(f"הגעת לתקרת ההוצאה (${self.limit_usd:g}). אפשר להמשיך מחר.")

    def add(self, response) -> None:
        usage = response.usage
        with self._lock:
            self.usd += cost(response.model, usage)
            self.tokens_in += (
                usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0)
            )
            self.tokens_out += usage.output_tokens
