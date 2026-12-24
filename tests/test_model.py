"""What other companies' versions of OpenAI's protocol leave out. Read by the framework's own code, from raw bytes."""

import json
from typing import Any

import httpx
import pytest
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionChunk
from pipecat.processors.aggregators.llm_context import LLMContext

from server.model import LanguageModel

WHO = {"full_name": "Suresh Hegde", "date_of_birth": "1987-03-17"}


def call(name: str, arguments: str, id: str | None = "call_1", **more: Any) -> dict[str, Any]:
    return {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}} | more


async def heard(*pieces: dict[str, Any]) -> list[tuple[str, dict[str, Any], str]]:
    """The tool calls that the bot gets out of a stream with these pieces in it."""
    return (await exchange(*pieces))[0]


async def exchange(*pieces: dict[str, Any], then: LLMContext | None = None) -> tuple[list[Any], list[Any]]:
    """The same, and what was sent. `then`: ask once more, with this as the conversation so far."""
    chunks = [
        {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m",
         "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [piece]}}]}
        for piece in pieces
    ]  # fmt: skip
    raw = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    sent: list[Any] = []

    def answer_all(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, text=raw, headers={"content-type": "text/event-stream"})

    answer = httpx.MockTransport(answer_all)
    model = LanguageModel(api_key="none", settings=LanguageModel.Settings(model="m"))
    model._client = AsyncOpenAI(api_key="none", http_client=httpx.AsyncClient(transport=answer))
    got: list[Any] = []

    async def keep(calls: Any) -> None:
        got.extend(calls)

    model.run_function_calls = keep  # type: ignore[method-assign]
    await model._process_context(LLMContext())
    calls = [(c.function_name, dict(c.arguments), c.tool_call_id) for c in got]
    if then:
        await model._process_context(then)
    return calls, sent


async def test_a_call_with_no_number_is_one_call() -> None:
    """Gemini leaves the number out. The framework then filed an empty call before it, and Gemini refused the next
    request because of that empty call: every phone call ended after its first sentence."""
    assert await heard(call("identify_patient", json.dumps(WHO))) == [("identify_patient", WHO, "call_1")]


async def test_two_calls_with_no_number_are_two() -> None:
    two = await heard(
        call("identify_patient", json.dumps(WHO)), call("handoff", '{"reason": "crisis"}', "call_2")
    )
    assert two == [("identify_patient", WHO, "call_1"), ("handoff", {"reason": "crisis"}, "call_2")]


@pytest.mark.parametrize("cut", [1, 9, 30])
async def test_a_call_in_pieces_is_still_one(cut: int) -> None:
    """OpenAI's own way: a number on every piece, and the name only on the first."""
    text = json.dumps(WHO)
    rest = {"index": 0, "function": {"arguments": text[cut:]}}
    assert await heard(call("identify_patient", text[:cut], index=0), rest) == [
        ("identify_patient", WHO, "call_1")
    ]


async def test_what_came_with_a_call_goes_back_with_it() -> None:
    """Gemini signs its calls. Asked again before the caller has said more, it refuses a call without its signature."""
    signed = {"google": {"thought_signature": "abc"}}
    said = [
        {"role": "user", "content": "Suresh Hegde, 17 March 1987"},
        {"role": "assistant", "tool_calls": [call("identify_patient", json.dumps(WHO))]},
        {"role": "tool", "tool_call_id": "call_1", "content": "matched"},
        {"role": "assistant", "tool_calls": [call("handoff", "{}", "from_somebody_else")]},
    ]
    context = LLMContext(messages=said)  # type: ignore[arg-type]
    _, sent = await exchange(call("identify_patient", json.dumps(WHO), extra_content=signed), then=context)
    calls = [c for m in sent[1]["messages"] for c in m.get("tool_calls", [])]
    assert [c.get("extra_content") for c in calls] == [signed, None]
    assert "extra_content" not in json.dumps(
        context.get_messages()
    )  # only what is sent, not what we remember


async def test_a_request_does_not_end_with_our_own_line() -> None:
    """After "Thanks, I found you" the model is asked again: they may have said when they want to come before that.
    Gemini refuses a conversation in which the last word is ours."""
    ours = {"role": "assistant", "content": "Thanks, I found you."}
    said = [ours, {"role": "user", "content": "Suresh Hegde, Tuesday please"}, ours, ours]
    _, sent = await exchange(call("handoff", "{}"), then=LLMContext(messages=said))  # type: ignore[arg-type]
    assert [m["role"] for m in sent[1]["messages"]] == ["assistant", "user"]
    _, sent = await exchange(call("handoff", "{}"), then=LLMContext(messages=[ours]))  # type: ignore[list-item]
    assert [m["role"] for m in sent[1]["messages"]] == ["assistant"]  # and never nothing at all


async def test_a_caller_who_cuts_in_closes_the_connection() -> None:
    """The framework stops reading halfway. What we put in between must not keep the line to the model open."""
    closed: list[str] = []

    class Stream:
        async def chunks(self) -> Any:
            try:
                for _ in range(5):
                    yield ChatCompletionChunk(
                        id="x", object="chat.completion.chunk", created=0, model="m", choices=[]
                    )
            finally:
                closed.append("reading")

        def __aiter__(self) -> Any:
            return self.chunks()

        async def close(self) -> None:
            closed.append("connection")

    reading = LanguageModel(api_key="none", settings=LanguageModel.Settings(model="m"))._put_right(Stream())
    await anext(reading)
    await reading.aclose()  # type: ignore[attr-defined]
    assert closed == ["reading", "connection"]
