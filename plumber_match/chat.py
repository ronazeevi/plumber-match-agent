"""תור אחד בשיחה: הודעת לקוח נכנסת, אירועים יוצאים לעמוד."""

import base64
import json
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any

import anthropic
import pydantic

from . import plumbers as directory
from .errors import AgentError
from .llm import MODEL, Claude
from .plumbers import Plumber
from .prompts import load_prompt
from .safety import NOTICES, notices
from .schema import CheckWaterUse, FindPlumbers, OpenCase
from .store import Chat, Customer, Store
from .water import check_water_use

MAX_ROUNDS = 5
MAX_TURNS = 20
MAX_CHARS = 2000
MAX_PHOTOS = 3  # להודעה
MAX_CHAT_PHOTOS = 6
MAX_PHOTO_BYTES = 1024 * 1024

Event = dict[str, Any]


def _tool(name: str, description: str, schema: type[pydantic.BaseModel]) -> dict:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": anthropic.transform_schema(schema),
    }


TOOLS = [
    _tool(
        "find_plumbers",
        "Search for plumbers with one specialty in one district. Returns only the tracks that this customer's"
        " policy allows (arrangement, partial, private), up to two plumbers each, soonest free first, with the cost"
        " that is on record. A null track is not part of the policy. Read only.",
        FindPlumbers,
    ),
    _tool(
        "check_water_use",
        "Work out whether water use suggests a leak, from two meter readings taken with every tap closed, or from a"
        " normal billing period and the current one. Use it whenever the customer gives such numbers, in text or in"
        " a photo. Do not calculate yourself.",
        CheckWaterUse,
    ),
    _tool(
        "open_case",
        "Pass this conversation to a human representative and get a case number. Does not book a visit or take"
        " payment. Use reason visit only after the customer agreed to a plumber that find_plumbers returned.",
        OpenCase,
    ),
]


class Turn:
    """הכלים של תור אחד. כל הכללים כאן נאכפים בקוד, גם אם המודל טועה."""

    def __init__(self, store: Store, chat: Chat, plumbers: list[Plumber]):
        self.store, self.chat, self.plumbers = store, chat, plumbers
        self.offered = list(chat.offered)

    def run(self, name: str, args: dict) -> tuple[dict, Event | None, bool]:
        """מחזיר תוצאה למודל, אירוע לעמוד, והאם זו שגיאה."""
        try:
            if name == "find_plumbers":
                result = self.find(FindPlumbers.model_validate(args))
                return result, {"type": "plumbers", **result}, False
            if name == "check_water_use":
                return check_water_use(CheckWaterUse.model_validate(args).data), None, False
            if name == "open_case":
                result = self.open_case(OpenCase.model_validate(args))
                return result, {"type": "case", **result}, False
            raise ValueError(f"unknown tool {name}")
        except ValueError as error:  # כולל ValidationError של pydantic
            return {"error": str(error)}, None, True

    def find(self, args: FindPlumbers) -> dict:
        """מחזיר רק מסלולים שהפוליסה מאפשרת, עם העלות כפי שהיא רשומה אצלנו."""
        policy, now = self.chat.policy, self.store.now()
        visits = self.store.visits()
        result: dict = {"arrangement": None, "partial": None, "private": None}
        if policy.allows("arrangement"):
            found = directory.find(self.plumbers, args.specialty, args.district, now, visits, "arrangement")
            result["arrangement"] = {"copay_ils": policy.copay_ils, "plumbers": self._offer(found, now)}
        if policy.partial:
            found = directory.find(self.plumbers, args.specialty, args.district, now, visits, "partial")
            offers = self._offer(found, now)
            percent = policy.partial.insurer_percent
            for offer in offers:
                price = offer["full_price_ils"]
                offer["customer_pays_ils"] = None if percent is None else price - round(price * percent / 100)
            result["partial"] = {"share_clause": policy.partial.clause, "plumbers": offers}
        if policy.allows("private"):
            found = directory.find(self.plumbers, args.specialty, args.district, now, visits, "private")
            result["private"] = {"refund_clause": policy.refund, "plumbers": self._offer(found, now)}
        return result

    def _offer(self, found: list[tuple[Plumber, datetime]], now: datetime) -> list[dict]:
        self.offered += [p.id for p, _ in found if p.id not in self.offered]
        return [
            {
                "id": p.id, "name": p.name, "skills": p.skills, "rating": p.rating, "raters": p.raters,
                "free": directory.describe(free, now),
            } | ({"full_price_ils": p.full_price} if p.full_price is not None else {})
            for p, free in found
        ]

    def open_case(self, args: OpenCase) -> dict:
        plumber = None
        if args.reason == "visit":
            plumber = next((p for p in self.plumbers if p.id == args.plumber_id), None)
            if plumber is None or plumber.id not in self.offered:
                raise ValueError("This plumber was not offered in this chat. Call find_plumbers first.")
            if not self.chat.policy.allows(plumber.track):
                raise ValueError("The customer's policy does not include this kind of plumber. Call find_plumbers again.")
        number = self.store.open_case(self.chat, args.reason, args.summary, plumber.id if plumber else None)
        return {
            "case_number": number,
            "plumber": plumber.name if plumber else None,
            "track": plumber.track if plumber else None,
        }


def photo_block(data: bytes) -> dict:
    """העמוד מקטין כל תמונה ל-JPEG לפני השליחה, וכך גם נמחק המיקום ששמור בה."""
    if not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("אפשר לצרף רק תמונות JPEG.")
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError("התמונה גדולה מ-1MB.")
    encoded = base64.standard_b64encode(data).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": encoded}}


def user_message(customer: Customer, chat: Chat, text: str, shown: list[str], photos: list[dict]) -> dict:
    """מה שהאפליקציה יודעת והודעת הלקוח בבלוקים נפרדים, כדי שהלקוח לא יוכל להתחזות לאפליקציה."""
    facts = {"city": customer.city, "district": customer.district, "policy": chat.policy.model_dump()}
    context = f"<customer>{json.dumps(facts, ensure_ascii=False)}</customer>"
    context += "".join(f"\n<safety_notice>{NOTICES[name]}</safety_notice>" for name in shown)
    return {
        "role": "user",
        "content": [{"type": "text", "text": context}, {"type": "text", "text": text.replace("<", "‹")}, *photos],
    }


def run_turn(
    client: Claude,
    store: Store,
    customer: Customer,
    chat: Chat,
    plumbers: list[Plumber],
    text: str,
    photos: Sequence[dict] = (),
) -> Iterator[Event]:
    """מזרים אירועים: safety, text, plumbers, case. נשמר רק תור שהסתיים."""
    shown = notices(text)
    for name in shown:
        yield {"type": "safety", "text": NOTICES[name]}

    turn = Turn(store, chat, plumbers)
    new = [user_message(customer, chat, text, shown, list(photos))]
    prompt = load_prompt("chat", chat.prompt_version)
    for _ in range(MAX_ROUNDS):
        response = None
        for part in client.stream(
            model=MODEL,
            max_tokens=16000,
            system=prompt.text,
            tools=TOOLS,
            messages=chat.messages + new,
            output_config={"effort": "medium"},
            cache_control={"type": "ephemeral"},
        ):
            if isinstance(part, str):
                yield {"type": "text", "text": part}
            else:
                response = part
        new.append({"role": "assistant", "content": [block.to_dict() for block in response.content]})
        if response.stop_reason == "end_turn":
            store.save_turn(chat, new, turn.offered)
            return
        if response.stop_reason != "tool_use":
            raise AgentError(f"chat stopped early: {response.stop_reason}")

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            result, event, failed = turn.run(block.name, block.input)
            if event:
                yield event
            results.append({
                "type": "tool_result", "tool_use_id": block.id, "is_error": failed,
                "content": json.dumps(result, ensure_ascii=False),
            })
        new.append({"role": "user", "content": results})
    raise AgentError("chat used too many tool rounds")


def turns(messages: list[dict]) -> int:
    return sum(_is_customer(m) for m in messages)


def photos_in(messages: list[dict]) -> int:
    return sum(_photos(m) for m in messages if _is_customer(m))


def _photos(message: dict) -> int:
    return sum(block["type"] == "image" for block in message["content"])


def _is_customer(message: dict) -> bool:
    return message["role"] == "user" and message["content"][0]["type"] == "text"


EVENTS = {"find_plumbers": "plumbers", "open_case": "case"}


def replay(messages: list[dict]) -> Iterator[Event]:
    """אותם אירועים מתוך שיחה שמורה, כשפותחים את העמוד מחדש."""
    names: dict[str, str] = {}
    for message in messages:
        if _is_customer(message):
            text = message["content"][1]["text"]
            yield {"type": "customer", "text": text, "photos": _photos(message)}
            yield from ({"type": "safety", "text": NOTICES[name]} for name in notices(text))
            continue
        for block in message["content"]:
            if block["type"] == "text":
                yield {"type": "text", "text": block["text"]}
            elif block["type"] == "tool_use":
                names[block["id"]] = block["name"]
            elif block["type"] == "tool_result" and not block["is_error"]:
                kind = EVENTS.get(names[block["tool_use_id"]])
                if kind:
                    yield {"type": kind, **json.loads(block["content"])}
