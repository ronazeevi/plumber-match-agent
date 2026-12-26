"""קריאת פוליסת הביטוח: שרברב בהסדר, פרטי או בחירה, וכמה זה עולה ללקוח."""

import base64
import re
from pathlib import Path

from .llm import Claude, ask
from .schema import PartialPay, Policy, PolicyTerms

MAX_BYTES = 10 * 1024 * 1024
IMAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def squash(text: str) -> str:
    return " ".join(text.split())


def contract_block(filename: str, data: bytes) -> dict:
    suffix = Path(filename).suffix.lower()
    if suffix not in (".pdf", ".txt", *IMAGES):
        raise ValueError("סוג קובץ לא נתמך לפוליסה. אפשר pdf, txt, jpg או png.")
    if len(data) > MAX_BYTES:
        raise ValueError("קובץ הפוליסה גדול מ-10MB.")
    if suffix == ".txt":
        source = {"type": "text", "media_type": "text/plain", "data": _decode(data)}
        return {"type": "document", "source": source}
    encoded = base64.standard_b64encode(data).decode("ascii")
    if suffix == ".pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": encoded}}
    return {"type": "image", "source": {"type": "base64", "media_type": IMAGES[suffix], "data": encoded}}


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("לא הצלחתי לקרוא את קובץ הטקסט. שמרו אותו בקידוד UTF-8.") from None


def _percents(clause: str) -> set[int]:
    return {int(n) for n in re.findall(r"(?<![\d.])(\d{1,2})\s*%", clause)} - {0}


def check_terms(terms: PolicyTerms, text: str | None) -> PolicyTerms:
    """בלי סעיף אין תשובה. בקובץ טקסט גם בודקים שהסעיף, ההשתתפות וההחזר באמת כתובים שם."""

    def written(value: str | None) -> bool:
        return bool(squash(value or "")) and (text is None or squash(value) in squash(text))

    if terms.track != "not_stated" and not written(terms.quote):
        return PolicyTerms(
            track="not_stated", explanation="לא נמצא במסמך סעיף שאפשר להסתמך עליו.",
            quote=None, copay_ils=None, refund=None, partial=None, page=None,
        )
    partial = terms.partial
    if partial and not written(partial.clause):
        partial = PartialPay(clause=None, insurer_percent=None)
    elif partial and partial.insurer_percent not in _percents(partial.clause):
        partial = partial.model_copy(update={"insurer_percent": None})
    amounts = {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text or "") if n.strip(",")}
    copay_ok = text is None or terms.copay_ils in amounts
    return terms.model_copy(update={
        "copay_ils": terms.copay_ils if copay_ok else None,
        "refund": terms.refund if written(terms.refund) else None,
        "partial": partial,
    })


def as_policy(terms: PolicyTerms) -> Policy | None:
    """None: הקובץ לא קובע מסלול, ולכן נשארים עם מה שהיה ידוע."""
    if terms.track in ("depends", "not_stated"):
        return None
    return Policy(track=terms.track, copay_ils=terms.copay_ils, refund=terms.refund, partial=terms.partial)


QUESTION = "Which plumber does this policy let the customer use for water damage, and what does the customer pay?"


def read_contract(client: Claude, filename: str, data: bytes) -> PolicyTerms:
    block = contract_block(filename, data)
    terms = ask(client, "contract", [block, {"type": "text", "text": QUESTION}], PolicyTerms)
    text = block["source"]["data"] if block["source"]["type"] == "text" else None
    return check_terms(terms, text)
