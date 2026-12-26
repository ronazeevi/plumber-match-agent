"""החיבור למודל. כל קריאה עוברת כאן, ולכן כל קריאה נספרת."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from .errors import AgentError
from .meter import Meter
from .prompts import load_prompt

MODEL = "claude-opus-5-6"
# אם מסנן הבטיחות עוצר בקשה, ה-API מנסה מודל חלופי באותה קריאה.
FALLBACK = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class Claude:
    sdk: anthropic.Anthropic
    meter: Meter

    def stream(self, **request) -> Iterator:
        """מחזיר קטעי טקסט כשהם מגיעים, ובסוף את ההודעה המלאה."""
        self.meter.check()
        with self.sdk.beta.messages.stream(**request, **FALLBACK) as stream:
            yield from stream.text_stream
            response = stream.get_final_message()
        self.meter.add(response)
        yield response

    def send(self, **request):
        *_, response = self.stream(**request)
        return response


def sdk() -> anthropic.Anthropic:
    # ה-SDK מחכה ומנסה שוב כשמגיעים למגבלת הקצב של Anthropic (429).
    return anthropic.Anthropic(max_retries=4)


def ask(
    client: Claude,
    prompt_name: str,
    request: str | list[dict],
    output: type[T],
    version: str | None = None,
    model: str = MODEL,
) -> T:
    """שאלה אחת עם תשובה במבנה קבוע."""
    prompt = load_prompt(prompt_name, version)
    response = client.send(
        model=model,
        max_tokens=16000,
        system=prompt.text,
        messages=[{"role": "user", "content": request}],
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(output)},
        },
    )
    if response.stop_reason != "end_turn":
        raise AgentError(f"{prompt_name} stopped early: {response.stop_reason}")
    texts = [block.text for block in response.content if block.type == "text"]
    if not texts:
        raise AgentError(f"{prompt_name} came back empty")
    return output.model_validate_json(texts[-1])
