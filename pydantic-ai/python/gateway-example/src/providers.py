"""providers.py — one Pydantic AI model per provider, pointed at the Three.dev gateway. This
is the whole integration: the rest of the app is ordinary Pydantic AI code.

Each model gets a client from the provider's own SDK, built with two changes:
  - the base URL: the gateway, with the path that SDK needs (see the table in the README)
  - the headers: x-three-api-key, x-three-use-case and x-three-ai-provider, sent on every
    request made with the client. The session id is sent per run (see session_settings).

The app signs in to Google Cloud as usual (Application Default Credentials). The gateway
forwards the Google token to Vertex AI; there is no key to put in .env.
"""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import google.auth
from anthropic import AsyncAnthropicVertex
from google import genai
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.genai import types
from pydantic_ai import ModelSettings
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google_cloud import GoogleCloudProvider


@dataclass
class ProviderTarget:
    """One provider the app talks to, with the model its conversation uses."""

    # Label printed in the output.
    name: str
    model: Model


def session_settings(session_id: str) -> ModelSettings:
    """The session id, for one agent run: every model call of the run carries it. The client
    adds its own headers to these, so a run only names the session."""
    return ModelSettings(extra_headers={"x-three-session-id": session_id})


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


def check_google_sign_in() -> None:
    """Fail early, with one clear message, when this machine has no working Google Cloud
    sign-in. The SDKs find the same credentials by themselves."""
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


def load_providers() -> tuple[list[ProviderTarget], list[str]]:
    """Build the model of every provider whose settings are in .env."""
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

    targets: list[ProviderTarget] = []
    skipped: list[str] = []

    # Read here and passed to each client below: with a custom base URL, google-genai ignores
    # GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION.
    project = env("GOOGLE_CLOUD_PROJECT")
    location = env("GOOGLE_CLOUD_LOCATION")

    # Gemini — the base URL has no path (google-genai adds /v1beta1/projects/...).
    # GoogleCloudProvider takes no headers, so they go on the google-genai client it is given.
    gemini_model = env("GEMINI_MODEL")
    if project and location and gemini_model:
        gemini_client = genai.Client(
            vertexai=True,
            project=project,
            location=location,
            http_options=types.HttpOptions(
                base_url=gateway,
                headers=headers,
                timeout=20 * 60 * 1000,  # milliseconds; what GoogleCloudProvider sets on its own client
            ),
        )
        gemini = GoogleModel(gemini_model, provider=GoogleCloudProvider(client=gemini_client))
        targets.append(ProviderTarget("gemini", gemini))
    else:
        skipped.append("gemini (GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION and GEMINI_MODEL not all set)")

    # Claude — the base URL ends in /v1, unlike the Anthropic client's.
    claude_model = env("CLAUDE_MODEL")
    if project and location and claude_model:
        claude_client = AsyncAnthropicVertex(
            project_id=project,
            region=location,
            base_url=f"{gateway}/v1",
            default_headers=headers,
        )
        claude = AnthropicModel(claude_model, provider=AnthropicProvider(anthropic_client=claude_client))
        targets.append(ProviderTarget("claude", claude))
    else:
        skipped.append("claude (GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION and CLAUDE_MODEL not all set)")

    if targets:
        check_google_sign_in()
    return targets, skipped
