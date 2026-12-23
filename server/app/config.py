"""Server settings from the environment, with an optional .env in the repo root."""

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    db_path: Path
    host: str
    port: int
    log_path: Path | None


def _dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.split(" #", 1)[0].strip().strip("\"'")
    return values


def _resolve(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def load_settings() -> Settings:
    env = {**_dotenv(REPO_ROOT / ".env"), **os.environ}
    log = env.get("BRIDGE_LOG")
    return Settings(
        db_path=_resolve(env.get("BRIDGE_DB") or "data/bridge.db"),
        host=env.get("BRIDGE_HOST") or "127.0.0.1",
        port=int(env.get("BRIDGE_PORT") or 8787),
        log_path=_resolve(log) if log else None,
    )
