"""מבני הנתונים: קלט הכלים של הסוכן, ומה שנקרא מהפוליסה."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Specialty = Literal["fixture_repair", "leak_detection", "pipe_repair", "drain_clearing", "water_heater"]
District = Literal["הצפון", "חיפה", "תל אביב", "המרכז", "ירושלים", "הדרום", "יהודה ושומרון"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindPlumbers(StrictModel):
    """מוצא שרברבים מהרשימה של החברה."""

    specialty: Specialty = Field(description="The skill needed first for this problem")
    district: District = Field(description="The district that contains the home with the problem")


class OpenCase(StrictModel):
    """מעביר פנייה לנציג אנושי."""

    reason: Literal["visit", "coverage", "not_plumbing", "no_plumber", "other"]
    summary: str = Field(description="Two sentences in Hebrew for the representative, without personal details")
    plumber_id: str | None = Field(description="The id of a plumber returned by find_plumbers, for reason visit")


class MeterTest(StrictModel):
    """שתי קריאות של מד המים כשכל הברזים סגורים."""

    kind: Literal["meter_test"]
    start_m3: float = Field(description="First meter reading, in cubic metres")
    end_m3: float = Field(description="Second meter reading, in cubic metres")
    minutes: float = Field(description="Minutes between the readings")


class BillComparison(StrictModel):
    """צריכה בתקופה הנוכחית מול תקופה רגילה באותו אורך."""

    kind: Literal["bills"]
    usual_m3: float = Field(description="Use in a normal billing period, in cubic metres")
    current_m3: float = Field(description="Use in the current period of the same length, in cubic metres")


class CheckWaterUse(StrictModel):
    """מחשב אם צריכת המים מרמזת על נזילה."""

    data: MeterTest | BillComparison


class PartialPay(StrictModel):
    """החברה מציעה שרברב מחוץ להסדר ומשלמת חלק. None בשדה: לא כתוב."""

    clause: str | None = Field(description="The clause that says what share the company pays, copied character for character")
    insurer_percent: int | None = Field(description="The company's share in percent, only if written as a percentage")


class Policy(StrictModel):
    """מה שידוע על המסלול של הלקוח."""

    track: Literal["arrangement", "private", "choice", "unknown"]
    copay_ils: int | None
    refund: str | None
    partial: PartialPay | None = None

    def allows(self, track: str) -> bool:
        """כשהמסלול לא ידוע מציגים רק שרברבים בהסדר."""
        if track == "partial":
            return self.partial is not None
        return track in {"choice": ("arrangement", "private"), "private": ("private",)}.get(self.track, ("arrangement",))


class PolicyTerms(StrictModel):
    """מה שהמודל קרא מקובץ הפוליסה."""

    track: Literal["arrangement", "private", "choice", "depends", "not_stated"]
    explanation: str
    quote: str | None
    copay_ils: int | None
    refund: str | None
    partial: PartialPay | None
    page: int | None
