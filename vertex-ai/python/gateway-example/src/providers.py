"""providers.py — one client per SDK, pointed at the Three.dev gateway. This is the whole
integration: the rest of the app is ordinary SDK code.

Each client is built as usual for Vertex AI, with two changes:
  - the base URL: the gateway, with the path that SDK needs (see the table in the README)
  - the headers: x-three-api-key, x-three-use-case and x-three-ai-provider, sent on every
    request made with the client. The session id is sent per call (see main.py).

The app signs in to Google Cloud as usual (Application Default Credentials). The gateway
forwards the Google token to Vertex AI; there is no key to put in .env.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import google.auth
from anthropic import AnthropicVertex
from google import genai
from google.auth.credentials import Credentials
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.genai import types
from openai import OpenAI


@dataclass
class ProviderTarget:
    """One SDK the app uses, with the client and model its conversation uses."""

    # Label printed in the output.
    name: str
    client: genai.Client | AnthropicVertex | OpenAI
    model: str


def env(name: str) -> str | None:
    value = (os.environ.get(name) or "").strip()
    return value or None


def require_env(name: str) -> str:
    value = env(name)
    if not value:
        raise RuntimeError(f"Missing required env var: {name} (see .env.example)")
    return value


# The per-provider paths are appended to this URL, so a path here (e.g. /v1) would produce
# URLs like /v1/v1.
def origin_only(name: str, value: str, example: str) -> str:
    try:
        url = urlsplit(value)
        url.port  # raises ValueError on a malformed port
    except ValueError:
        raise RuntimeError(f"{name} is not a valid URL: {value}") from None
    if url.scheme not in ("http", "https") or not url.hostname:
        raise RuntimeError(f"{name} is not a valid URL: {value}")
    if url.path not in ("", "/") or url.query or url.fragment:
        raise RuntimeError(f"{name} must have no path, e.g. {example} (got {value})")
    return f"{url.scheme}://{url.netloc}"


def google_sign_in() -> Credentials:
    """The machine's Google Cloud credentials. Fails early, with one clear message, when there
    are none or they no longer work."""
    try:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        credentials.refresh(Request())  # type: ignore[no-untyped-call]
    except GoogleAuthError as err:
        # Only the error's type is printed: its text can quote the credentials file.
        fix = (
            "Check the key file that GOOGLE_APPLICATION_CREDENTIALS points to"
            if env("GOOGLE_APPLICATION_CREDENTIALS")
            else "Run `gcloud auth application-default login`, or use a service account"
        )
        raise RuntimeError(
            f"No working Google Cloud sign-in ({type(err).__name__}). {fix} (see the README)."
        ) from None
    return credentials


def google_token(credentials: Credentials) -> Callable[[], str]:
    """A function that returns a valid Google token. A token lasts one hour by default; the
    OpenAI SDK calls this before each request, so an expired one is renewed."""

    def token() -> str:
        if not credentials.valid:
            credentials.refresh(Request())  # type: ignore[no-untyped-call]
        return str(credentials.token)

    return token


def load_providers() -> tuple[list[ProviderTarget], list[str]]:
    """Build the client of every SDK whose settings are in .env."""
    gateway = origin_only(
        "THREE_GATEWAY_URL",
        env("THREE_GATEWAY_URL") or "https://gate.three.dev",
        "https://gate.three.dev",
    )
    headers = {
        "x-three-api-key": require_env("THREE_API_KEY"),
        "x-three-use-case": require_env("USE_CASE_SLUG"),
        "x-three-ai-provider": "vertex_ai",
    }

    # Read here and passed to each client below: with a custom base URL, google-genai ignores
    # GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION.
    project = env("GOOGLE_CLOUD_PROJECT")
    location = env("GOOGLE_CLOUD_LOCATION")
    models = {name: env(name) for name in ("GEMINI_MODEL", "CLAUDE_MODEL", "OPENAI_SDK_MODEL")}

    targets: list[ProviderTarget] = []
    skipped = [
        f"{label} (GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION and {name} not all set)"
        for label, name in (("gemini", "GEMINI_MODEL"), ("claude", "CLAUDE_MODEL"), ("openai-sdk", "OPENAI_SDK_MODEL"))
        if not (project and location and models[name])
    ]
    if not project or not location or not any(models.values()):
        return targets, skipped

    credentials = google_sign_in()

    # Gemini with google-genai — the base URL has no path (the SDK adds /v1beta1/projects/...).
    if gemini_model := models["GEMINI_MODEL"]:
        gemini = genai.Client(
            vertexai=True,
            project=project,
            location=location,
            credentials=credentials,
            http_options=types.HttpOptions(base_url=gateway, headers=headers),
        )
        targets.append(ProviderTarget("gemini", gemini, gemini_model))

    # Claude with the Anthropic SDK — the base URL ends in /v1, unlike the Anthropic client's.
    if claude_model := models["CLAUDE_MODEL"]:
        claude = AnthropicVertex(
            project_id=project,
            region=location,
            credentials=credentials,
            base_url=f"{gateway}/v1",
            default_headers=headers,
        )
        targets.append(ProviderTarget("claude", claude, claude_model))

    # The OpenAI SDK — the base URL holds Vertex AI's whole path, project and location
    # included, and the API key is a Google token that renews itself.
    if openai_model := models["OPENAI_SDK_MODEL"]:
        openai = OpenAI(
            base_url=f"{gateway}/v1/projects/{project}/locations/{location}/endpoints/openapi",
            api_key=google_token(credentials),
            default_headers=headers,
        )
        targets.append(ProviderTarget("openai-sdk", openai, openai_model))

    return targets, skipped
