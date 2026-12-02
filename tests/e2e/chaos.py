"""Thin wrapper around the docker CLI used to inject infrastructure failures."""
import os
import subprocess
import time

import requests

DOCKER = os.environ.get("DOCKER_BIN", "docker")


def _run(*args: str) -> str:
    done = subprocess.run([DOCKER, *args], check=True, capture_output=True, text=True, timeout=120)
    return done.stdout.strip()


def replicas() -> list[str]:
    """Container ids of all running API replicas."""
    return [c for c in _run("compose", "ps", "-q", "app").splitlines() if c]


def kill(container_id: str) -> None:       # SIGKILL: no graceful shutdown, like a node crash
    _run("kill", container_id)


def start(container_id: str) -> None:
    _run("start", container_id)


def stop_service(name: str) -> None:
    _run("compose", "stop", name)


def start_service(name: str) -> None:
    _run("compose", "start", name)


def wait_until(predicate, timeout: float = 60, interval: float = 0.5, what: str = "condition") -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if predicate():
                return
        except requests.RequestException:
            pass
        time.sleep(interval)
    raise TimeoutError(f"timed out waiting for {what}")
