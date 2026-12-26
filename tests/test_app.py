"""השרת כולו, כמו שהעמוד פוגש אותו."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from plumber_match.app import create_app
from plumber_match.store import DAILY_USD, KEEP_DAYS, MESSAGES_PER_HOUR
from tests.fake import FakeModel, tool
from tests.test_chat import JPEG
from tests.test_contract import TEXT, terms


@pytest.fixture
def model():
    return FakeModel()


@pytest.fixture
def app(store, model):
    return create_app(store, model.sdk)


def enter(app, code="demo-1001"):
    client = TestClient(app)
    assert client.post("/api/session", json={"code": code}).status_code == 200
    client.chat = client.post("/api/chats").json()["id"]
    return client


@pytest.fixture
def client(app):
    return enter(app)


def say(client, message="האסלה נוזלת", photos=()):
    files = [("photos", ("photo.jpg", p, "image/jpeg")) for p in photos]
    return client.post(f"/api/chats/{client.chat}/messages", data={"text": message}, files=files or None)


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def test_a_whole_conversation_survives_a_reload(client, model):
    model.replies = [[tool("find_plumbers", specialty="fixture_repair", district="חיפה")], "בני פנוי עכשיו"]
    live = events(say(client))
    assert [e["type"] for e in live] == ["plumbers", "text", "done"]
    again = client.get(f"/api/chats/{client.chat}").json()["events"]
    assert again == [{"type": "customer", "text": "האסלה נוזלת", "photos": 0}, *live[:-1]]


def test_page_and_headers(client):
    page = client.get("/")
    assert "הדגמה לימודית" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200


def test_no_entry_without_a_code(app):
    stranger = TestClient(app)
    assert stranger.post("/api/session", json={"code": "nope"}).status_code == 401
    assert stranger.post("/api/chats").status_code == 401


def test_another_customers_chat_is_not_found(app, client):
    other = enter(app, "demo-1002")
    other.chat = client.chat
    assert other.get(f"/api/chats/{client.chat}").status_code == 404
    assert say(other).status_code == 404


def test_model_failure_still_shows_safety_and_a_phone_number(client, model):
    model.replies = [500]
    shown = events(say(client, "יש ריח גז"))
    assert [e["type"] for e in shown] == ["safety", "error"]
    assert "נציג" in shown[1]["text"]
    assert client.get(f"/api/chats/{client.chat}").json()["events"] == []


def test_photo_limits(client, model):
    assert say(client, photos=[JPEG] * 4).status_code == 422
    assert say(client, photos=[b"%PDF"]).status_code == 422
    model.replies = ["א", "ב"]
    events(say(client, photos=[JPEG] * 3))
    events(say(client, photos=[JPEG] * 3))
    assert say(client, photos=[JPEG]).status_code == 422
    assert model.replies == []


@pytest.mark.parametrize("message", ["  ", "א" * 2001])
def test_empty_or_long_messages(client, message):
    assert say(client, message).status_code == 422


def test_uploaded_policy_changes_the_offer_and_is_not_kept(client, model, store):
    model.replies = [terms().model_dump_json(), [tool("find_plumbers", specialty="fixture_repair", district="חיפה")], "הנה"]
    response = client.post(f"/api/chats/{client.chat}/policy", files={"file": ("policy.txt", TEXT.encode())})
    assert response.json()["track"] == "choice"
    found = events(say(client))[0]
    assert (found["arrangement"]["copay_ils"], found["private"]["plumbers"][0]["id"]) == (250, "p24")
    assert "ביטוח לדוגמה בע" .encode() not in store.path.read_bytes()


def test_bad_policy_file_costs_nothing(client, model):
    response = client.post(f"/api/chats/{client.chat}/policy", files={"file": ("policy.exe", b"x")})
    assert response.status_code == 422 and model.requests == []


def test_message_limit_per_hour(client, model, clock):
    model.replies = ["בסדר"] * (MESSAGES_PER_HOUR + 1)
    for i in range(MESSAGES_PER_HOUR):
        if i % 20 == 0:
            client.chat = client.post("/api/chats").json()["id"]
        events(say(client))
    assert say(client).status_code == 429
    clock.value += timedelta(minutes=61)
    events(say(client))


def test_long_chat_is_closed(client, model):
    model.replies = ["בסדר"] * 20
    for _ in range(20):
        events(say(client))
    assert say(client).status_code == 409


def test_daily_budget_stops_everyone(client, model, store):
    run_id, meter = store.start_run("demo-1002")
    meter.usd = DAILY_USD
    store.finish_run(run_id, meter)
    shown = events(say(client))
    assert shown[0]["type"] == "error" and "תקרת השימוש" in shown[0]["text"]
    assert model.requests == []


def test_old_chats_are_deleted(client, model, store, clock):
    model.replies = ["בסדר"]
    events(say(client))
    clock.value += timedelta(days=KEEP_DAYS + 1)
    store.delete_old()
    with store._db() as db:
        left = [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sessions", "chats", "messages", "runs")]
    assert left == [0, 0, 0, 0]


def test_one_answer_at_a_time(app, client, model):
    """הודעה שנייה באותה שיחה נדחית כל עוד הראשונה נענית."""
    second = []
    original = model._answer

    def answer(request):
        second.append(say(client).status_code)
        return original(request)

    model._answer = answer
    model.replies = ["בסדר"]
    events(say(client))
    assert second == [409]
