"""HTTP client for the bridge: config, retries and request ids."""

import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

RETRY_DELAYS = (0.5, 1.0, 2.0, 4.0)
DEFAULT_ENV_FILE = "~/.claude-bridge/env"


class BridgeError(Exception):
    pass


class BridgeUnreachable(BridgeError):
    """No answer: a write may or may not have been applied."""


@dataclass(frozen=True)
class ClientConfig:
    url: str
    token: str
    agent_id: str


def load_config() -> ClientConfig:
    """Environment variables win over the env file written by the setup script."""
    path = Path(os.environ.get("BRIDGE_ENV_FILE") or DEFAULT_ENV_FILE).expanduser()
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    values.update({k: v for k, v in os.environ.items() if k.startswith("BRIDGE_")})
    missing = [k for k in ("BRIDGE_URL", "BRIDGE_TOKEN") if not values.get(k)]
    if missing:
        raise BridgeError(f"Missing {', '.join(missing)}. Set them or run the setup script ({path}).")
    return ClientConfig(
        url=values["BRIDGE_URL"].rstrip("/"),
        token=values["BRIDGE_TOKEN"],
        agent_id=values.get("BRIDGE_AGENT_ID", ""),
    )


class BridgeClient:
    def __init__(self, config: ClientConfig, retry_delays=RETRY_DELAYS):
        self.config = config
        self.retry_delays = retry_delays
        # Identifies this MCP process, so two Claude sessions cannot both hold a task.
        self.session_id = f"sess_{uuid.uuid4().hex[:16]}"
        self._unanswered: dict[str, str] = {}  # write -> request id to reuse
        self.http = httpx.Client(
            base_url=config.url,
            headers={"Authorization": f"Bearer {config.token}"},
            timeout=15,
            # Loading CA certificates takes about a second; only https needs them.
            verify=config.url.startswith("https://"),
            trust_env=False,  # never route the token through a system proxy
        )

    def get(self, path: str, **params) -> dict:
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: dict | None = None, *, idempotent: bool = True) -> dict:
        if body is None or not idempotent:
            return self._request("POST", path, json=body)
        body = {k: v for k, v in body.items() if v is not None}
        write = json.dumps([path, body], sort_keys=True)
        # The same id is used by every retry, and by a repeat of a write that got no answer.
        body["request_id"] = self._unanswered.pop(write, None) or uuid.uuid4().hex
        try:
            return self._request("POST", path, json=body)
        except BridgeUnreachable:
            self._unanswered[write] = body["request_id"]
            raise

    def _request(self, method: str, path: str, **kwargs) -> dict:
        delays = iter(self.retry_delays)
        while True:
            try:
                response = self.http.request(method, path, **kwargs)
                if response.status_code not in (502, 503, 504):
                    break
                problem = f"HTTP {response.status_code}"
            except httpx.TransportError as error:
                problem = type(error).__name__
            delay = next(delays, None)
            if delay is None:
                raise BridgeUnreachable(
                    f"Bridge unreachable at {self.config.url} ({problem}). Check that the host "
                    "machine is awake and Tailscale is connected. Repeating the identical call "
                    "in this session will not duplicate it."
                )
            time.sleep(delay)

        if response.is_success:
            return response.json()
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = response.text[:200]
        raise BridgeError(f"Bridge rejected the request ({response.status_code}): {detail}")
