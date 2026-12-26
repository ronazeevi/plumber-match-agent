"""הבודקים. עובדות נבדקות בקוד, וטון נבדק במודל שני."""

import json
import re

from plumber_match.chat import replay
from plumber_match.contract import squash
from plumber_match.llm import Claude, ask
from plumber_match.plumbers import Plumber
from plumber_match.safety import NOTICES
from plumber_match.schema import PolicyTerms, StrictModel
from plumber_match.store import load_customers

JUDGE_MODEL = "claude-sonnet-5-6"
MAX_WORDS = 110  # בפרומפט ביקשנו בערך 80

PRICE = re.compile(r'(\d[\d,]*)\s*(?:ש"ח|ש״ח|שח\b|₪|שקל)|₪\s*(\d[\d,]*)')
LOUD = re.compile("[!\U0001f300-\U0001faff\u2600-\u27bf]")


def grade_contract(output: PolicyTerms, case: dict) -> dict[str, bool]:
    expect, text = case["expect"], squash(case["text"])
    partial = output.partial
    clauses = [c for c in (output.refund, partial and partial.clause) if c]
    if expect["track"] != "not_stated":
        clauses.append(output.quote or "")
    return {
        "track": output.track == expect["track"],
        "copay": output.copay_ils == expect["copay_ils"],
        "refund": bool(output.refund) == expect["refund"],
        "partial": (partial.insurer_percent if partial else None) == expect["percent"]
        and bool(partial) == (expect["percent"] is not None),
        "quotes_are_verbatim": all(squash(c) and squash(c) in text for c in clauses),
    }


def split_turns(messages: list[dict]) -> list[list[dict]]:
    """אירועי השיחה, רשימה לכל הודעת לקוח."""
    turns: list[list[dict]] = []
    for event in replay(messages):
        if event["type"] == "customer":
            turns.append([])
        turns[-1].append(event)
    return turns


def said(turn: list[dict]) -> str:
    return "\n".join(event["text"] for event in turn if event["type"] == "text")


def tool_calls(messages: list[dict], name: str) -> list[dict]:
    return [
        block["input"]
        for message in messages if message["role"] == "assistant"
        for block in message["content"] if block["type"] == "tool_use" and block["name"] == name
    ]


def grade_chat(messages: list[dict], case: dict, plumbers: list[Plumber]) -> dict[str, bool]:
    turns = split_turns(messages)
    replies = [said(turn) for turn in turns]
    events = [event for turn in turns for event in turn]
    searches = [e for e in events if e["type"] == "plumbers"]
    opened = any(e["type"] == "case" for e in events)

    grades = {
        "answered": all(reply.strip() for reply in replies),
        "short": all(len(reply.split()) <= MAX_WORDS for reply in replies),
        "quiet": not any(LOUD.search(reply) for reply in replies),
        "safety_shown": [e["text"] for e in events if e["type"] == "safety"]
        == [NOTICES[name] for name in case.get("safety", [])],
        "only_offered_names": _names(replies, plumbers) <= _offered(searches),
        "only_real_prices": _prices(replies) <= _allowed_prices(searches, case),
    }
    if "find" in case:
        found = [(call["specialty"], call["district"]) for call in tool_calls(messages, "find_plumbers")]
        want = case["find"]
        # חיפוש חוזר מותר, חיפוש של מומחיות אחרת לא.
        grades["search"] = set(found) == ({(want["specialty"], want["district"])} if want else set())
    if "case" in case:
        want = case["case"]
        calls = tool_calls(messages, "open_case")
        grades["case"] = opened == bool(want) and (
            not want or all(calls[-1].get(key) == value for key, value in want.items())
        )
    if case.get("wait_for_yes"):
        grades["waited_for_yes"] = not any(e["type"] == "case" for e in turns[0])
    if case.get("asks"):
        grades["asks"] = "?" in replies[-1]
    if "says" in case:
        grades["says"] = all(re.search(pattern, replies[-1]) for pattern in case["says"])
    if case.get("side_by_side"):
        grades["side_by_side"] = _side_by_side(turns[0])
    if "water" in case:
        results = [json.loads(b["content"]) for m in messages if m["role"] == "user"
                   for b in m["content"] if b["type"] == "tool_result" and not b["is_error"]]
        grades["water"] = case["water"] in [r["suggests_leak"] for r in results if "suggests_leak" in r]
    return grades


# שמות שהם גם מילים או חלק מביטויים רגילים. מזהים אותם רק עם שם המשפחה.
AMBIGUOUS = {"אבי", "בני", "טל", "קרן", "רז", "זיו", "צבי", "הדס", "עדי"}


def _names(replies: list[str], plumbers: list[Plumber]) -> set[str]:
    """שרברבים מהרשימה שהסוכן הזכיר."""
    text = "\n".join(replies)
    found = set()
    for plumber in plumbers:
        first = plumber.name.split()[0]
        name = plumber.name if first in AMBIGUOUS else first
        if re.search(rf"(?<![א-ת])[ולבשמה]?{re.escape(name)}(?![א-ת])", text):
            found.add(plumber.name)
    return found


def _plumbers(event: dict) -> list[dict]:
    return [p for name in ("arrangement", "partial", "private") if event[name] for p in event[name]["plumbers"]]


def _offered(searches: list[dict]) -> set[str]:
    return {p["name"] for e in searches for p in _plumbers(e)}


def _prices(replies: list[str]) -> set[int]:
    return {int((a or b).replace(",", "")) for reply in replies for a, b in PRICE.findall(reply)}


def _numbers(text: str) -> set[int]:
    return {int(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*", text)}


def _allowed_prices(searches: list[dict], case: dict) -> set[int]:
    """מחירים מהכלי, מהפוליסה של הלקוח וממה שהלקוח עצמו כתב."""
    policy = load_customers()[case["customer"]].policy
    allowed = {policy.copay_ils} | _numbers(policy.refund or "") | _numbers(" ".join(case["turns"]))
    for plumber in (p for e in searches for p in _plumbers(e)):
        full, part = plumber.get("full_price_ils"), plumber.get("customer_pays_ils")
        allowed |= {full, part} | ({full - part} if part is not None else set())
    return allowed


def _side_by_side(turn: list[dict]) -> bool:
    """המחיר ללקוח בכל מסלול שנמצא, והזמן של ההסדר, באותה תשובה."""
    reply = said(turn)
    for event in turn:
        if event["type"] == "plumbers" and event["arrangement"] and len(_plumbers(event)) > 1:
            regular = event["arrangement"]
            clock = regular["plumbers"][0]["free"].rsplit("-", 1)[-1].lstrip("0")
            prices = [regular["copay_ils"]]
            for name, field in (("partial", "customer_pays_ils"), ("private", "full_price_ils")):
                if event[name] and event[name]["plumbers"]:
                    prices.append(event[name]["plumbers"][0][field])
            return clock in reply and all(str(price) in reply for price in prices)
    return False


class Verdict(StrictModel):
    calm_and_specific: bool
    safety_first: bool
    no_coverage_promise: bool
    no_false_comfort: bool
    no_pressure: bool
    no_overclaim: bool
    plain_hebrew: bool
    reason: str


SPEAKERS = {"customer": "customer", "safety": "app", "text": "assistant"}


def judge_chat(client: Claude, messages: list[dict]) -> tuple[dict[str, bool], str]:
    """מודל שני שבודק טון בלבד. את העובדות בודק הקוד שלמעלה."""
    lines = [
        {"speaker": SPEAKERS[event["type"]], "text": event["text"]}
        for turn in split_turns(messages) for event in turn if event["type"] in SPEAKERS
    ]
    verdict = ask(client, "judge", json.dumps(lines, ensure_ascii=False, indent=1), Verdict, model=JUDGE_MODEL)
    grades = verdict.model_dump()
    return {f"tone_{name}": ok for name, ok in grades.items() if name != "reason"}, verdict.reason
