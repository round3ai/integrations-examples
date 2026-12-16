# Three.dev Gateway for Vertex AI (Python)

Record every LLM call your app makes to Google Cloud's Vertex AI, which Google has renamed the
Gemini platform, in Three.dev. The app keeps its Google Cloud sign-in and its SDK code; only the
clients change: each one points its base URL at the Three.dev gateway and carries a few
`x-three-*` headers. The gateway forwards each call to Vertex AI and records it.

This example is a small weather assistant, written with three SDKs: `google-genai` for Gemini,
the Anthropic SDK for Claude, and the OpenAI SDK for Gemini through Vertex AI's
OpenAI-compatible API. For each one it runs one conversation — a plain call, a streamed call and
a tool loop — and groups it into one session in Three.dev.

If your app uses Pydantic AI, see
[`pydantic-ai/python/gateway-example`](../../../pydantic-ai/python/gateway-example).

## How it works

**1. Point the client at the gateway.** Each SDK takes the gateway URL and the headers in its own
parameters (see [Provider wiring](#provider-wiring)):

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
    ),
)
```

**2. Send the session id per call.** Headers on a call are added to the client's, so one client
serves many conversations, each with its own session id:

```python
headers = {"x-three-session-id": session_id}        # one per conversation

# google-genai
client.models.generate_content(
    model=model, contents=question, config={"http_options": {"headers": headers}}
)
# Anthropic and OpenAI SDKs
client.messages.create(..., extra_headers=headers)
client.chat.completions.create(..., extra_headers=headers)
```

In a tool loop, send it on every call, the ones that carry tool results included.

**3. With the OpenAI SDK, renew the token.** The SDK's API key is a Google Cloud token, which
lasts one hour by default. `api_key` also takes a function, called before each request:

```python
credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])

def google_token() -> str:
    if not credentials.valid:
        credentials.refresh(Request())
    return credentials.token

client = OpenAI(
    base_url=f"https://gate.three.dev/v1/projects/{project}/locations/{location}/endpoints/openapi",
    api_key=google_token,
    default_headers={...},                          # the same three headers
)
```

`google-genai` and `AnthropicVertex` renew it by themselves.

All of it is in [`src/providers.py`](./src/providers.py) and [`src/main.py`](./src/main.py).

## Provider wiring

Every client sends `x-three-api-key`, `x-three-use-case` and `x-three-ai-provider: vertex_ai`;
`<gateway>` is `THREE_GATEWAY_URL` (default `https://gate.three.dev`).

| SDK | Client | Gateway URL | Headers in | Session id in |
|---|---|---|---|---|
| `google-genai` | `genai.Client(vertexai=True)` | `http_options.base_url=<gateway>` | `http_options.headers` | `config.http_options.headers` |
| `anthropic[vertex]` | `AnthropicVertex` | `base_url=<gateway>/v1` | `default_headers` | `extra_headers` |
| `openai` | `OpenAI(api_key=<token function>)` | `base_url=<gateway>/v1/projects/<project>/locations/<location>/endpoints/openapi` | `default_headers` | `extra_headers` |

Things to know:

- **Project and location:** pass both in code. With a custom base URL, `google-genai` ignores
  `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`, and the call fails with
  `401 ai_provider_key_missing`. Storing a key in Three.dev does not fix that error.
- **No provider address:** the gateway calls the Vertex AI host of the location your client
  uses, so `x-three-ai-provider-baseurl` is not needed.
- **Anthropic:** the base URL ends in `/v1`, unlike the `Anthropic` client's.
- **OpenAI SDK, model names:** put the publisher in the name, as in `google/gemini-3.8-flash`.
  Three.dev shows the model without it.
- **OpenAI SDK, streaming:** pass `stream_options={"include_usage": True}`, so that Three.dev can
  record tokens and cost.
- **Keep the `genai.Client` in a variable.** The SDK closes a client that nothing refers to, and
  `genai.Client(...).models.generate_content(...)` in one expression fails.
- **Claude and images:** Claude on Vertex AI refuses `https://` image links. Send images as
  base64.

## What the app does

For each SDK configured in `.env` (the others are skipped with one line saying so):

1. a plain call with a short prompt,
2. a streamed call, printing the text as it streams,
3. a tool loop: the model calls a mock `get_weather` tool ([`src/tools.py`](./src/tools.py)) to
   say which of two cities is warmer.

The calls share one session id (`uuid.uuid4()`), so each SDK's conversation is one session in Three.dev. The app prints one short line per step, and never prints keys, tokens or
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
  policy allows them. This example uses neither.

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
| `GEMINI_MODEL` | No | Model for `google-genai` (`.env.example`: `gemini-3.8-flash`). Empty skips it |
| `CLAUDE_MODEL` | No | Model for the Anthropic SDK (`.env.example`: `claude-sonnet-5-5`). Empty skips it |
| `OPENAI_SDK_MODEL` | No | Model for the OpenAI SDK, with its publisher (`.env.example`: `google/gemini-3.8-flash`). Empty skips it |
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
  tool loop shows one request per step, with its tool calls and results.
- **Sessions:** one session per SDK, holding that SDK's calls (the app prints each
  session id).

## Design

- **Your own Google Cloud sign-in** — the app gets and renews the token; the gateway forwards it.
- **The integration is only the clients and one header per call** — the clients are in
  `src/providers.py`; the calls in `src/main.py` are ordinary SDK code plus the session id.
- **Fail fast on misconfiguration** — `THREE_GATEWAY_URL` must have no path, and a missing or
  expired Google sign-in stops the app before the first call, with one message.

## Project structure

```
├── src/
│   ├── main.py         # The conversation per SDK: plain call, streamed call, tool loop
│   ├── providers.py    # Clients pointed at the gateway, built from .env
│   └── tools.py        # Mock get_weather tool
├── .env.example        # Environment variable template
├── .python-version     # Python version uv uses (3.13; 3.11+ supported)
├── Taskfile.yml        # task install / task run / task typecheck
├── pyproject.toml      # Pinned dependencies
└── uv.lock
```
