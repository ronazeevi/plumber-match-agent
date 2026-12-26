"""כל מה שנשמר, ב-SQLite: כניסות, שיחות, פניות לנציג, ביקורים ועלויות."""

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .meter import Meter
from .plumbers import DATA, Plumber
from .schema import Policy

DB = Path(__file__).resolve().parent.parent / "private" / "app.db"
DAILY_USD = 5.0
MESSAGES_PER_HOUR = 30
KEEP_DAYS = 90

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, customer TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, customer TEXT NOT NULL, prompt_version TEXT NOT NULL, created_at TEXT NOT NULL,
    policy TEXT NOT NULL, offered TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS messages (
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
    role TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY (chat_id, seq));
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    reason TEXT NOT NULL, summary TEXT NOT NULL, plumber_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS visits (plumber_id TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, customer TEXT NOT NULL, started_at TEXT NOT NULL,
    tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, usd REAL NOT NULL DEFAULT 0);
"""


@dataclass(frozen=True)
class Customer:
    code: str
    city: str
    district: str
    policy: Policy


@dataclass
class Chat:
    id: str
    customer: str
    prompt_version: str
    policy: Policy
    offered: list[str]
    messages: list[dict]


def load_customers(path: Path = DATA / "customers.yaml") -> dict[str, Customer]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {row["code"]: Customer(**(row | {"policy": Policy(**row["policy"])})) for row in rows}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, path: Path = DB, now=utc_now):
        self.path, self.now = path, now
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
        self.delete_old()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _ago(self, **delta) -> str:
        return (self.now() - timedelta(**delta)).isoformat()

    def delete_old(self) -> None:
        with self._db() as db:
            for table, column in (("sessions", "created_at"), ("chats", "created_at"), ("runs", "started_at")):
                db.execute(f"DELETE FROM {table} WHERE {column} < ?", (self._ago(days=KEEP_DAYS),))

    # כניסות

    def sign_in(self, customer: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token, customer, self.now().isoformat()))
        return token

    def signed_in(self, token: str | None) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT customer FROM sessions WHERE token = ?", (token or "",)).fetchone()
        return row["customer"] if row else None

    # שיחות

    def new_chat(self, customer: Customer, prompt_version: str) -> Chat:
        chat = Chat(secrets.token_urlsafe(12), customer.code, prompt_version, customer.policy, [], [])
        with self._db() as db:
            db.execute(
                "INSERT INTO chats (id, customer, prompt_version, created_at, policy) VALUES (?, ?, ?, ?, ?)",
                (chat.id, chat.customer, prompt_version, self.now().isoformat(), chat.policy.model_dump_json()),
            )
        return chat

    def chat(self, chat_id: str, customer: str) -> Chat | None:
        """שיחה של לקוח אחר לא נמצאת."""
        with self._db() as db:
            row = db.execute("SELECT * FROM chats WHERE id = ? AND customer = ?", (chat_id, customer)).fetchone()
            if row is None:
                return None
            stored = db.execute("SELECT role, content FROM messages WHERE chat_id = ? ORDER BY seq", (chat_id,))
            messages = [{"role": m["role"], "content": json.loads(m["content"])} for m in stored]
        return Chat(row["id"], row["customer"], row["prompt_version"], Policy.model_validate_json(row["policy"]),
                    json.loads(row["offered"]), messages)

    def set_policy(self, chat: Chat, policy: Policy) -> None:
        chat.policy = policy
        with self._db() as db:
            db.execute("UPDATE chats SET policy = ? WHERE id = ?", (policy.model_dump_json(), chat.id))

    def save_turn(self, chat: Chat, new: list[dict], offered: list[str]) -> None:
        """שומר תור שלם בבת אחת: או הכול, או כלום."""
        with self._db() as db:
            first = len(chat.messages)
            db.executemany(
                "INSERT INTO messages VALUES (?, ?, ?, ?)",
                [(chat.id, first + i, m["role"], json.dumps(m["content"], ensure_ascii=False))
                 for i, m in enumerate(new)],
            )
            db.execute("UPDATE chats SET offered = ? WHERE id = ?", (json.dumps(offered), chat.id))
        chat.messages += new
        chat.offered = offered

    def open_case(self, chat: Chat, reason: str, summary: str, plumber_id: str | None) -> int:
        """נשמר מיד, כדי שמספר שהלקוח ראה לא יאבד. אותה פנייה באותה שיחה לא נפתחת פעמיים."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            same = db.execute(
                "SELECT id FROM cases WHERE chat_id = ? AND reason = ? AND plumber_id IS ?",
                (chat.id, reason, plumber_id),
            ).fetchone()
            if same:
                return same["id"]
            return db.execute(
                "INSERT INTO cases (chat_id, reason, summary, plumber_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (chat.id, reason, summary, plumber_id, self.now().isoformat()),
            ).lastrowid

    # זמינות

    def seed_visits(self, plumbers: list[Plumber]) -> None:
        """נתוני הדגמה: מי באמצע ביקור עכשיו. רץ בכל הפעלה, כדי שההדגמה תישאר עדכנית."""
        now = self.now()
        rows = [
            (p.id, (now - timedelta(minutes=30)).isoformat(), (now + timedelta(minutes=p.busy_minutes)).isoformat())
            for p in plumbers if p.busy_minutes
        ]
        with self._db() as db:
            db.execute("DELETE FROM visits")
            db.executemany("INSERT INTO visits VALUES (?, ?, ?)", rows)

    def visits(self) -> dict[str, list[tuple[datetime, datetime]]]:
        result: dict[str, list[tuple[datetime, datetime]]] = {}
        with self._db() as db:
            for row in db.execute("SELECT * FROM visits WHERE ends_at > ?", (self.now().isoformat(),)):
                times = datetime.fromisoformat(row["starts_at"]), datetime.fromisoformat(row["ends_at"])
                result.setdefault(row["plumber_id"], []).append(times)
        return result

    # מגבלות

    def start_run(self, customer: str) -> tuple[int | None, Meter]:
        """פותח הרצה. None: הלקוח עבר את מגבלת ההודעות לשעה."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT COUNT(*) FROM runs WHERE customer = ? AND started_at > ?", (customer, self._ago(hours=1))
            ).fetchone()[0]
            spent = db.execute(
                "SELECT COALESCE(SUM(usd), 0) FROM runs WHERE started_at > ?", (self._ago(days=1),)
            ).fetchone()[0]
            meter = Meter(DAILY_USD, spent)
            if count >= MESSAGES_PER_HOUR:
                return None, meter
            run_id = db.execute(
                "INSERT INTO runs (customer, started_at) VALUES (?, ?)", (customer, self.now().isoformat())
            ).lastrowid
        return run_id, meter

    def finish_run(self, run_id: int, meter: Meter) -> None:
        with self._db() as db:
            db.execute("UPDATE runs SET tokens_in = ?, tokens_out = ?, usd = ? WHERE id = ?",
                       (meter.tokens_in, meter.tokens_out, meter.usd, run_id))
