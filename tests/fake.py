"""SDK אמיתי מול שרת מדומה. אין כאן קריאות למודל ואין עלות."""

import json

import anthropic
import httpx2


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def tool(name: str, **args) -> dict:
    return {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": args}


def _events(blocks: list[dict], stop_reason: str) -> list[dict]:
    message = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1},
    }
    events: list[dict] = [{"type": "message_start", "message": message}]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": block["text"]}
        else:
            start = block | {"input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"], ensure_ascii=False)}
        events += [
            {"type": "content_block_start", "index": index, "content_block": start},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    return events + [
        {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
         "usage": {"output_tokens": 100}},
        {"type": "message_stop"},
    ]


class FakeModel:
    """מחזיר את התשובות לפי הסדר, ושומר את הבקשות שקיבל."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def sdk(self) -> anthropic.Anthropic:
        http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._answer))
        return anthropic.Anthropic(
            api_key="test", base_url="https://api.test.example", http_client=http, max_retries=0
        )

    def _answer(self, request):
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return httpx2.Response(reply, json={"type": "error", "error": {"type": "api_error", "message": "x"}})
        blocks, stop = reply if isinstance(reply, tuple) else (reply, None)
        blocks = [text(blocks)] if isinstance(blocks, str) else blocks
        stop = stop or ("tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn")
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in _events(blocks, stop))
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})
