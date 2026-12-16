"""main.py — a small weather assistant built on Pydantic AI. Every LLM call goes to Vertex AI
through the Three.dev gateway (wired in providers.py) and is recorded there.

For each provider configured in .env, the app runs one conversation: a plain run, a streamed
run and an agent with a tool. They share one session id, sent as x-three-session-id, so each
conversation is one session in Three.dev.
Run with `task run` / `uv run src/main.py`.
"""

import asyncio
import os
import sys
import uuid

from dotenv import load_dotenv
from pydantic_ai import Agent
from pydantic_ai.messages import ToolCallPart

from providers import ProviderTarget, load_providers, session_settings
from tools import get_weather

# Load .env when present. Variables already set in the environment win.
load_dotenv(".env", override=False)

INSTRUCTIONS = "You are a concise weather assistant. Answer in one or two sentences."


def preview(text: str, words: int = 12) -> str:
    """The first words of an answer, for a one-line summary."""
    parts = text.split()
    if not parts:
        return "(no text)"
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


async def run_conversation(target: ProviderTarget) -> None:
    name = target.name

    # One session id per conversation, sent with each run.
    session_id = str(uuid.uuid4())
    settings = session_settings(session_id)
    print(f"\n[{name}] session {session_id}")

    assistant = Agent(target.model, instructions=INSTRUCTIONS)

    # 1. Plain run
    first = await assistant.run(
        "In one sentence, what should I pack for a spring weekend in Paris?",
        model_settings=settings,
    )
    print(f"[{name}] run: {preview(first.output)}")

    # 2. Streamed run, printed as it streams.
    print(f"[{name}] stream: ", end="", flush=True)
    async with assistant.run_stream(
        "Give me one tip for staying cool on a hot day in Madrid.",
        model_settings=settings,
    ) as stream:
        async for text in stream.stream_text(delta=True):
            print(text, end="", flush=True)
    print()

    # 3. Agent — the model calls get_weather for each city, then answers. The run's settings
    #    apply to each of its model calls, so they all carry the session id.
    agent = Agent(target.model, instructions=INSTRUCTIONS, tools=[get_weather])
    result = await agent.run(
        "Which is warmer right now, Paris or Lisbon? Use the weather tool.",
        model_settings=settings,
    )
    tool_calls = sum(isinstance(part, ToolCallPart) for message in result.all_messages() for part in message.parts)
    print(f"[{name}] agent ({tool_calls} tool calls): {preview(result.output)}")


async def main() -> int:
    targets, skipped = load_providers()
    for line in skipped:
        print(f"skipping {line}")
    if not targets:
        print("Nothing to run — set the variables above in .env (see .env.example).", file=sys.stderr)
        return 1

    failed: list[str] = []
    for target in targets:
        try:
            await run_conversation(target)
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
        sys.exit(asyncio.run(main()))
    except Exception as err:
        print(err, file=sys.stderr)
        sys.exit(1)
