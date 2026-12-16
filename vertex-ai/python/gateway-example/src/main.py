"""main.py — a small weather assistant on Vertex AI, with each provider's own SDK. Every LLM
call goes through the Three.dev gateway (wired in providers.py) and is recorded there.

For each SDK configured in .env, the app runs one conversation of three steps: a plain call, a
streamed call and a tool loop. They share one session id, sent as x-three-session-id, so each
conversation is one session in Three.dev.
Run with `task run` / `uv run src/main.py`.
"""

import json
import os
import sys
import uuid

from anthropic import AnthropicVertex
from anthropic.types import MessageParam, ToolParam, ToolResultBlockParam
from dotenv import load_dotenv
from google import genai
from google.genai import types
from openai import OpenAI
from openai.types.chat import ChatCompletionFunctionToolParam, ChatCompletionMessageParam

from providers import ProviderTarget, load_providers
from tools import CITY_SCHEMA, DESCRIPTION, get_weather

# Load .env when present. Variables already set in the environment win.
load_dotenv(".env", override=False)

INSTRUCTIONS = "You are a concise weather assistant. Answer in one or two sentences."
PACK = "In one sentence, what should I pack for a spring weekend in Paris?"
STAY_COOL = "Give me one tip for staying cool on a hot day in Madrid."
COMPARE = "Which is warmer right now, Paris or Lisbon? Use the weather tool."

# Model calls a tool loop may make before the app gives up.
MAX_STEPS = 5
# Claude requires a limit. It covers the model's thinking too.
MAX_TOKENS = 8192


def preview(text: str, words: int = 12) -> str:
    """The first words of an answer, for a one-line summary."""
    parts = text.split()
    if not parts:
        return "(no text)"
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


def gemini_conversation(name: str, client: genai.Client, model: str, session_id: str) -> None:
    # Per-call headers are added to the client's.
    http_options = types.HttpOptions(headers={"x-three-session-id": session_id})
    config = types.GenerateContentConfig(system_instruction=INSTRUCTIONS, http_options=http_options)

    # 1. Plain call
    first = client.models.generate_content(model=model, contents=PACK, config=config)
    print(f"[{name}] generate_content: {preview(first.text or '')}")

    # 2. Streamed call, printed as it streams.
    print(f"[{name}] stream: ", end="", flush=True)
    for chunk in client.models.generate_content_stream(model=model, contents=STAY_COOL, config=config):
        print(chunk.text or "", end="", flush=True)
    print()

    # 3. Tool loop — the model calls get_weather for each city, then answers.
    weather = types.FunctionDeclaration(
        name="get_weather", description=DESCRIPTION, parameters_json_schema=CITY_SCHEMA
    )
    tool_config = types.GenerateContentConfig(
        system_instruction=INSTRUCTIONS,
        http_options=http_options,
        tools=[types.Tool(function_declarations=[weather])],
    )
    contents: list[types.ContentUnion] = [types.Content(role="user", parts=[types.Part(text=COMPARE)])]
    tool_calls = 0
    for _ in range(MAX_STEPS):
        response = client.models.generate_content(model=model, contents=contents, config=tool_config)
        calls = response.function_calls
        if not calls or not response.candidates or not response.candidates[0].content:
            print(f"[{name}] tool loop ({tool_calls} tool calls): {preview(response.text or '')}")
            return
        tool_calls += len(calls)
        # Send the model's whole turn back: it holds the thought signatures Gemini needs.
        contents.append(response.candidates[0].content)
        results = [
            types.FunctionResponse(id=call.id, name=call.name, response=get_weather(**(call.args or {})))
            for call in calls
        ]
        contents.append(types.Content(role="user", parts=[types.Part(function_response=r) for r in results]))
    raise RuntimeError(f"no answer after {MAX_STEPS} model calls")


def claude_conversation(name: str, client: AnthropicVertex, model: str, session_id: str) -> None:
    # Per-call headers are added to the client's.
    headers = {"x-three-session-id": session_id}

    # 1. Plain call
    first = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=INSTRUCTIONS,
        messages=[{"role": "user", "content": PACK}],
        extra_headers=headers,
    )
    print(f"[{name}] messages.create: {preview(''.join(b.text for b in first.content if b.type == 'text'))}")

    # 2. Streamed call, printed as it streams.
    print(f"[{name}] stream: ", end="", flush=True)
    with client.messages.stream(
        model=model,
        max_tokens=MAX_TOKENS,
        system=INSTRUCTIONS,
        messages=[{"role": "user", "content": STAY_COOL}],
        extra_headers=headers,
    ) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)
    print()

    # 3. Tool loop — the model calls get_weather for each city, then answers.
    weather: ToolParam = {"name": "get_weather", "description": DESCRIPTION, "input_schema": CITY_SCHEMA}
    messages: list[MessageParam] = [{"role": "user", "content": COMPARE}]
    tool_calls = 0
    for _ in range(MAX_STEPS):
        message = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=INSTRUCTIONS,
            messages=messages,
            tools=[weather],
            extra_headers=headers,
        )
        calls = [block for block in message.content if block.type == "tool_use"]
        if not calls:
            answer = "".join(block.text for block in message.content if block.type == "text")
            print(f"[{name}] tool loop ({tool_calls} tool calls): {preview(answer)}")
            return
        tool_calls += len(calls)
        messages.append({"role": "assistant", "content": message.content})
        results: list[ToolResultBlockParam] = [
            {"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(get_weather(str(call.input["city"])))}
            for call in calls
        ]
        messages.append({"role": "user", "content": results})
    raise RuntimeError(f"no answer after {MAX_STEPS} model calls")


def openai_conversation(name: str, client: OpenAI, model: str, session_id: str) -> None:
    # Per-call headers are added to the client's.
    headers = {"x-three-session-id": session_id}
    system: ChatCompletionMessageParam = {"role": "system", "content": INSTRUCTIONS}

    # 1. Plain call
    first = client.chat.completions.create(
        model=model,
        messages=[system, {"role": "user", "content": PACK}],
        extra_headers=headers,
    )
    print(f"[{name}] chat.completions: {preview(first.choices[0].message.content or '')}")

    # 2. Streamed call, printed as it streams. Without include_usage, the stream is recorded
    #    without tokens or cost.
    print(f"[{name}] stream: ", end="", flush=True)
    for chunk in client.chat.completions.create(
        model=model,
        messages=[system, {"role": "user", "content": STAY_COOL}],
        stream=True,
        stream_options={"include_usage": True},
        extra_headers=headers,
    ):
        if chunk.choices:
            print(chunk.choices[0].delta.content or "", end="", flush=True)
    print()

    # 3. Tool loop — the model calls get_weather for each city, then answers.
    weather: ChatCompletionFunctionToolParam = {
        "type": "function",
        "function": {"name": "get_weather", "description": DESCRIPTION, "parameters": CITY_SCHEMA},
    }
    messages: list[ChatCompletionMessageParam] = [system, {"role": "user", "content": COMPARE}]
    tool_calls = 0
    for _ in range(MAX_STEPS):
        completion = client.chat.completions.create(
            model=model, messages=messages, tools=[weather], extra_headers=headers
        )
        message = completion.choices[0].message
        calls = [call for call in message.tool_calls or [] if call.type == "function"]
        if not calls:
            print(f"[{name}] tool loop ({tool_calls} tool calls): {preview(message.content or '')}")
            return
        tool_calls += len(calls)
        # Send the model's whole turn back: for Gemini it holds the thought signatures.
        messages.append(message.to_dict())  # type: ignore[arg-type]
        for call in calls:
            result = get_weather(**json.loads(call.function.arguments))
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)})
    raise RuntimeError(f"no answer after {MAX_STEPS} model calls")


def run_conversation(target: ProviderTarget) -> None:
    # One session id per conversation, sent with each call.
    session_id = str(uuid.uuid4())
    print(f"\n[{target.name}] session {session_id}")
    match target.client:
        case genai.Client() as client:
            gemini_conversation(target.name, client, target.model, session_id)
        case AnthropicVertex() as client:
            claude_conversation(target.name, client, target.model, session_id)
        case OpenAI() as client:
            openai_conversation(target.name, client, target.model, session_id)


def main() -> int:
    targets, skipped = load_providers()
    for line in skipped:
        print(f"skipping {line}")
    if not targets:
        print("Nothing to run — set the variables above in .env (see .env.example).", file=sys.stderr)
        return 1

    failed: list[str] = []
    for target in targets:
        try:
            run_conversation(target)
        except Exception as err:
            failed.append(target.name)
            print(f"[{target.name}] failed: {err}", file=sys.stderr)

    # An exit code instead of sys.exit() mid-run, so every provider runs and the output is
    # flushed.
    exit_code = 0
    if failed:
        print(f"\nFailed: {', '.join(failed)}.", file=sys.stderr)
        exit_code = 1
    if len(failed) < len(targets):
        print(
            f'\nDone. In Three.dev, open the use case "{os.environ.get("USE_CASE_SLUG")}": each call '
            "is on its Requests page, and each provider's conversation is one session on its "
            "Sessions page."
        )
    return exit_code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as err:
        print(err, file=sys.stderr)
        sys.exit(1)
