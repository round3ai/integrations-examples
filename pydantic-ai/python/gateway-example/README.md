# Three.dev Gateway for Pydantic AI (Python)

Record every LLM call of an app built on [Pydantic AI](https://pydantic.dev/docs/ai/) in
Three.dev. The app keeps its Google Cloud sign-in and its agents; only the models change: each
one gets a client that points at the Three.dev gateway and carries a few `x-three-*` headers.
The gateway forwards each call to the provider and records it.

This example is a small weather assistant on Google Cloud's Vertex AI, which Google has renamed
the Gemini platform. For Gemini and for Claude it runs one conversation — a plain run, a
streamed run and an agent with a tool — and groups it into one session in Three.dev.

To use Vertex AI with the providers' own SDKs instead, see
[`vertex-ai/python/gateway-example`](../../../vertex-ai/python/gateway-example).

## How it works

**1. Give the model a client that points at the gateway.** `GoogleCloudProvider` takes no
headers, but it takes a ready-made `google-genai` client, which does:

```python
client = genai.Client(
    vertexai=True,
    project=os.environ["GOOGLE_CLOUD_PROJECT"],     # pass both in code, see Things to know
    location=os.environ["GOOGLE_CLOUD_LOCATION"],
    http_options=types.HttpOptions(
        base_url="https://gate.three.dev",
        headers={
            "x-three-api-key": os.environ["THREE_API_KEY"],
            "x-three-use-case": os.environ["USE_CASE_SLUG"],
            "x-three-ai-provider": "vertex_ai",
        },
        timeout=20 * 60 * 1000,                     # what GoogleCloudProvider sets on its own client
    ),
)
model = GoogleModel("gemini-3.8-flash", provider=GoogleCloudProvider(client=client))
```

Claude works the same way, with `AsyncAnthropicVertex` and `AnthropicProvider`.

**2. Send the session id per run.** The run's `extra_headers` are added to the client's headers,
on every model call of the run, the ones that follow a tool call included. One agent can serve
many conversations, each with its own session id:

```python
agent = Agent(model, tools=[get_weather])

await agent.run(question, model_settings={"extra_headers": {"x-three-session-id": session_id}})
```

All of it is in [`src/providers.py`](./src/providers.py) and [`src/main.py`](./src/main.py).

## Provider wiring

Every client sends `x-three-api-key`, `x-three-use-case` and `x-three-ai-provider: vertex_ai`;
`<gateway>` is `THREE_GATEWAY_URL` (default `https://gate.three.dev`).

| Models | Model and provider | Client | Gateway URL | Headers in |
|---|---|---|---|---|
| Gemini | `GoogleModel`, `GoogleCloudProvider(client=...)` | `genai.Client(vertexai=True)` | `http_options.base_url=<gateway>` | `http_options.headers` |
| Claude | `AnthropicModel`, `AnthropicProvider(anthropic_client=...)` | `AsyncAnthropicVertex` | `base_url=<gateway>/v1` | `default_headers` |

Things to know:

- **Headers on the client, not on the agent.** An agent's `model_settings` can hold
  `extra_headers` too, but a run with its own `extra_headers` replaces them. On the client, the
  Three.dev headers stay whatever a run sets.
- **If your app already sets `extra_headers`** on an agent and you add the session id on a run,
  pass your own headers with it, for the same reason.
- **Project and location:** pass both in code. With a custom base URL, `google-genai` ignores
  `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`, and the call fails with
  `401 ai_provider_key_missing`. Storing a key in Three.dev does not fix that error.
- **No provider address:** the gateway calls the Vertex AI host of the location your client
  uses, so `x-three-ai-provider-baseurl` is not needed.
- **Claude and images:** Claude on Vertex AI refuses `https://` image links. Send images as
  base64.

## What the app does

For each provider configured in `.env` (the others are skipped with one line saying so):

1. `agent.run` with a short prompt,
2. `agent.run_stream`, printing the text as it streams,
3. an agent with a mock `get_weather` tool ([`src/tools.py`](./src/tools.py)), asking which of
   two cities is warmer.

The three runs share one session id (`uuid.uuid4()`), so each provider's conversation is one
session in Three.dev. The app prints one short line per run, and never prints keys, tokens or
request headers.

## Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- [Task](https://taskfile.dev) (optional)
- A Three.dev API key (`r3_sk_...`)
- A Google Cloud project with the Vertex AI API (`aiplatform.googleapis.com`) enabled
- A Google Cloud sign-in that can call it, see below

### Google Cloud sign-in

The app uses the Google credentials it finds on the machine
([Application Default Credentials](https://docs.cloud.google.com/docs/authentication/application-default-credentials)).
The gateway forwards the Google Cloud token and Three.dev does not store it, so there is no key
to put in `.env` and no Vertex AI key to add in Three.dev.

- **Your own login:** `gcloud auth application-default login`.
- **A service account:** set `GOOGLE_APPLICATION_CREDENTIALS` to the path of its key file, kept
  outside this repository.

The account needs a role that includes the `aiplatform.endpoints.predict` permission, such as
`roles/aiplatform.user`.

### Claude on Vertex AI

- **Enable it first.** Open the Claude model's card in Model Garden and click **Enable**
  ([Google's steps](https://docs.cloud.google.com/gemini/platform/models/partner-models/claude/use-claude)).
  To run the example without Claude, leave `CLAUDE_MODEL` empty.
- **Your organization may block some features.** In a project that belongs to an organization,
  Google blocks Claude's web search and structured outputs until the
  [`vertexai.allowedPartnerModelFeatures`](https://docs.cloud.google.com/gemini/platform/models/control-model-access)
  policy allows them. This example uses neither. In Pydantic AI, an agent with an `output_type`
  can use structured outputs with Claude; `ToolOutput` asks for the same data through a tool.

## Setup

```bash
cp .env.example .env
# Edit .env: THREE_API_KEY, USE_CASE_SLUG and GOOGLE_CLOUD_PROJECT
```

| Variable | Required | Description |
|---|---|---|
| `THREE_API_KEY` | Yes | Three.dev API key (`r3_sk_...`), sent as `x-three-api-key` |
| `USE_CASE_SLUG` | Yes | Use case slug, sent as `x-three-use-case`. A new slug is created on its first request (up to 20 per organization) |
| `THREE_GATEWAY_URL` | No | Gateway base URL, no path (default: `https://gate.three.dev`) |
| `GOOGLE_CLOUD_PROJECT` | Yes | Google Cloud project id |
| `GOOGLE_CLOUD_LOCATION` | Yes | Vertex AI location (`.env.example`: `global`). The models must be served there |
| `GEMINI_MODEL` | No | Gemini model (`.env.example`: `gemini-3.8-flash`). Empty skips Gemini |
| `CLAUDE_MODEL` | No | Claude model (`.env.example`: `claude-sonnet-5-5`). Empty skips Claude |
| `GOOGLE_APPLICATION_CREDENTIALS` | No | Path of a service account's key file. Leave unset to use your own login |

## Running the example

```bash
task run
```

This installs dependencies, creates `.env` from `.env.example` if needed, and runs the example.
Without Task, use `uv run src/main.py`. `task typecheck` type-checks the code (mypy `--strict`).

## What to verify in Three.dev

Open the use case (`USE_CASE_SLUG`) in Three.dev:

- **Requests:** one request per call, with the provider, model, messages, tokens and cost. The
  agent shows one request per step, with its tool calls and results.
- **Sessions:** one session per provider, holding that provider's calls (the app prints each
  session id).

## Design

- **Your own Google Cloud sign-in** — the SDKs get and renew the token; the gateway forwards it.
- **The integration is only the clients and the session id** — all in `src/providers.py`. The
  agents in `src/main.py` are ordinary Pydantic AI code.
- **Fail fast on misconfiguration** — `THREE_GATEWAY_URL` must have no path, and a missing or
  expired Google sign-in stops the app before the first call, with one message.

## Project structure

```
├── src/
│   ├── main.py         # The conversation per provider: run, streamed run, agent with a tool
│   ├── providers.py    # Models whose clients point at the gateway, built from .env; session id
│   └── tools.py        # Mock get_weather tool
├── .env.example        # Environment variable template
├── .python-version     # Python version uv uses (3.13; 3.11+ supported)
├── Taskfile.yml        # task install / task run / task typecheck
├── pyproject.toml      # Pinned dependencies
└── uv.lock
```
