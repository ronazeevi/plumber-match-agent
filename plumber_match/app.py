"""שרת האפליקציה: עמוד הצ'אט וה-API שלו."""

import json
import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated

import anthropic
import pydantic
from fastapi import Cookie, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import contract, llm
from .chat import (
    MAX_CHARS, MAX_CHAT_PHOTOS, MAX_PHOTO_BYTES, MAX_PHOTOS, MAX_TURNS, photo_block, photos_in, replay, run_turn, turns,
)
from .errors import AgentError, BudgetError
from .llm import Claude
from .plumbers import load_plumbers
from .prompts import load_prompt
from .store import Chat, Customer, Store, load_customers

log = logging.getLogger("plumber_match")
STATIC = Path(__file__).resolve().parent / "static"
TROUBLE = "משהו השתבש אצלנו ולא הצלחתי לענות. אפשר לנסות שוב, או להתקשר לנציג: *0000 (מספר בדוי)."
CLOSED = "הצ'אט הגיע לתקרת השימוש להיום. אפשר להתקשר לנציג: *0000 (מספר בדוי)."


class SignIn(BaseModel):
    code: str = Field(max_length=40)


def create_app(store: Store | None = None, sdk: Callable[[], object] = llm.sdk) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store = store or Store()
    customers = load_customers()
    plumbers = load_plumbers()
    store.seed_visits(plumbers)
    busy: set[str] = set()
    lock = threading.Lock()

    def customer_of(session: str | None) -> Customer:
        code = store.signed_in(session)
        if code not in customers:
            raise HTTPException(401, "צריך להיכנס מחדש.")
        return customers[code]

    def chat_of(chat_id: str, customer: Customer) -> Chat:
        chat = store.chat(chat_id, customer.code)
        if chat is None:
            raise HTTPException(404, "השיחה לא נמצאה.")
        return chat

    def start(customer: Customer, chat: Chat):
        """תופס את השיחה ופותח הרצה, או מסרב."""
        with lock:
            if chat.id in busy:
                raise HTTPException(409, "עוד עונים להודעה הקודמת.")
            run_id, meter = store.start_run(customer.code)
            if run_id is None:
                raise HTTPException(429, "נשלחו הרבה הודעות בשעה האחרונה. אפשר לנסות שוב בעוד זמן קצר.")
            busy.add(chat.id)
        return run_id, meter

    def finish(chat: Chat, run_id: int, meter) -> None:
        with lock:
            busy.discard(chat.id)
        store.finish_run(run_id, meter)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html")

    @app.post("/api/session")
    def sign_in(body: SignIn, response: Response):
        customer = customers.get(body.code.strip())
        if customer is None:
            raise HTTPException(401, "קוד הלקוח לא מוכר.")
        response.set_cookie("session", store.sign_in(customer.code), httponly=True, samesite="strict")
        return {"city": customer.city}

    @app.post("/api/chats")
    def new_chat(session: str | None = Cookie(None)):
        return {"id": store.new_chat(customer_of(session), load_prompt("chat").version).id}

    @app.get("/api/chats/{chat_id}")
    def old_chat(chat_id: str, session: str | None = Cookie(None)):
        customer = customer_of(session)
        return {"city": customer.city, "events": list(replay(chat_of(chat_id, customer).messages))}

    @app.post("/api/chats/{chat_id}/messages")
    def message(
        chat_id: str,
        text: Annotated[str, Form(max_length=MAX_CHARS)],
        photos: list[UploadFile] | None = None,
        session: str | None = Cookie(None),
    ):
        customer = customer_of(session)
        chat = chat_of(chat_id, customer)
        text, photos = text.strip(), photos or []
        if not text:
            raise HTTPException(422, "ההודעה ריקה.")
        if len(photos) > MAX_PHOTOS or photos_in(chat.messages) + len(photos) > MAX_CHAT_PHOTOS:
            raise HTTPException(422, f"אפשר לצרף עד {MAX_PHOTOS} תמונות להודעה ועד {MAX_CHAT_PHOTOS} לשיחה.")
        try:
            images = [photo_block(photo.file.read(MAX_PHOTO_BYTES + 1)) for photo in photos]
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if turns(chat.messages) >= MAX_TURNS:
            raise HTTPException(409, "השיחה ארוכה מדי. אפשר לפתוח שיחה חדשה.")
        run_id, meter = start(customer, chat)

        def lines() -> Iterator[str]:
            try:
                try:
                    # אחרי ההמתנה לתור, קוראים שוב כדי לא לדרוס הודעה שנשמרה בינתיים.
                    current = chat_of(chat_id, customer)
                    client = Claude(sdk(), meter)
                    for event in run_turn(client, store, customer, current, plumbers, text, images):
                        yield json.dumps(event, ensure_ascii=False) + "\n"
                    yield json.dumps({"type": "done"}) + "\n"
                except BudgetError:
                    yield json.dumps({"type": "error", "text": CLOSED}, ensure_ascii=False) + "\n"
                except (anthropic.AnthropicError, AgentError, pydantic.ValidationError, TypeError) as error:
                    # בלי תוכן השיחה, רק סוג התקלה. TypeError: כך ה-SDK מדווח שאין מפתח.
                    log.error("chat turn failed: %s", type(error).__name__)
                    yield json.dumps({"type": "error", "text": TROUBLE}, ensure_ascii=False) + "\n"
            finally:
                finish(chat, run_id, meter)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/chats/{chat_id}/policy")
    def policy(chat_id: str, file: UploadFile, session: str | None = Cookie(None)):
        customer = customer_of(session)
        chat = chat_of(chat_id, customer)
        data = file.file.read(contract.MAX_BYTES + 1)
        try:
            contract.contract_block(file.filename or "", data)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        run_id, meter = start(customer, chat)
        try:
            terms = contract.read_contract(Claude(sdk(), meter), file.filename or "", data)
        except BudgetError:
            return JSONResponse({"detail": CLOSED}, 503)
        except (anthropic.AnthropicError, AgentError, pydantic.ValidationError, TypeError) as error:
            log.error("policy reading failed: %s", type(error).__name__)
            return JSONResponse({"detail": TROUBLE}, 503)
        finally:
            finish(chat, run_id, meter)
        if known := contract.as_policy(terms):
            store.set_policy(chat, known)
        return terms

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
