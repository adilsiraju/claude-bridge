"""Tests run against a real uvicorn process and a temporary database."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from bridge_mcp.client import BridgeClient, ClientConfig
from server.app.admin import main as admin

ROOT = Path(__file__).resolve().parents[1]
MAC, WIN, THIRD = "mac-claude", "windows-claude", "linux-claude"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bridge:
    def __init__(self, tmp_path: Path):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.db = tmp_path / "bridge.db"
        self.log = tmp_path / "server.log"
        self.dir = tmp_path
        self.process = None
        self.env = {
            **os.environ,
            "BRIDGE_DB": str(self.db),
            "BRIDGE_HOST": "127.0.0.1",
            "BRIDGE_PORT": str(self.port),
            "BRIDGE_LOG": str(self.log),
        }
        self.tokens: dict[str, str] = {}

    def start(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "server.app.main"], cwd=ROOT, env=self.env
        )
        for _ in range(200):
            try:
                httpx.get(f"{self.url}/health", timeout=1, trust_env=False, verify=False)
                return
            except httpx.TransportError:
                assert self.process.poll() is None, "server exited during startup"
                time.sleep(0.05)
        raise RuntimeError("server did not start")

    def stop(self) -> None:
        if self.process:
            self.process.terminate()
            self.process.wait(10)
            self.process = None

    def add_agent(self, agent_id: str, *extra: str) -> str:
        env_file = self.dir / f"{agent_id}.env"
        assert admin(["add-agent", agent_id, "--write-env", str(env_file), "--url", self.url, *extra]) == 0
        lines = dict(l.split("=", 1) for l in env_file.read_text().splitlines())
        self.tokens[agent_id] = lines["BRIDGE_TOKEN"]
        return lines["BRIDGE_TOKEN"]

    def client(self, agent_id: str, **kwargs) -> BridgeClient:
        return BridgeClient(ClientConfig(self.url, self.tokens[agent_id], agent_id), **kwargs)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    instance = Bridge(tmp_path)
    monkeypatch.setenv("BRIDGE_DB", str(instance.db))  # for the in-process admin CLI
    instance.add_agent(MAC)
    instance.add_agent(WIN)
    instance.start()
    yield instance
    instance.stop()


@pytest.fixture
def mac(bridge):
    return bridge.client(MAC)


@pytest.fixture
def win(bridge):
    return bridge.client(WIN)
