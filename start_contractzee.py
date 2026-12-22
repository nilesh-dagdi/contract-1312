from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_HOST = "nilesh@vaultstackai"
DEFAULT_SERVICE = "contractzee1308.service"
DEFAULT_REMOTE_PORT = 8096


def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for name in (".env", ".env.example"):
        path = ROOT / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return values


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def pick_port(preferred: int) -> int:
    for port in (preferred, 8096, 18096, 18097, 18098):
        if not port_open(port):
            return port
    raise RuntimeError("No free local port found for the UI tunnel")


def http_json(url: str, timeout: float = 5.0) -> dict:
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ssh(host: str, command: str, timeout: float = 30.0, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
    )


def ensure_remote(host: str, service: str, restart: bool) -> dict:
    active = ssh(host, f"systemctl --user is-active {service}")
    if active.returncode != 0 or restart:
        action = "restart" if restart else "start"
        print(f"starting remote service ({action}) ...")
        started = ssh(host, f"systemctl --user {action} {service}", timeout=60)
        if started.returncode != 0:
            raise RuntimeError(started.stderr.strip() or started.stdout.strip() or "could not start service")
    deadline = time.time() + 90
    last = ""
    health: dict = {}
    while time.time() < deadline:
        result = ssh(host, f"curl -fsS -m 3 http://127.0.0.1:{DEFAULT_REMOTE_PORT}/api/health")
        last = result.stderr or result.stdout
        if result.returncode == 0 and result.stdout.strip():
            health = json.loads(result.stdout)
            break
        time.sleep(2)
    else:
        raise RuntimeError(f"remote API did not become healthy: {last[:400]}")
    if health.get("status") == "degraded":
        print("warning: remote API reports degraded health")
    if not health.get("ollama", {}).get("reachable"):
        raise RuntimeError(
            "remote Ollama is not reachable; start it on vaultstackai manually (sudo is required for the system service)"
        )
    return health


def verify_models(host: str, env: dict[str, str], health: dict) -> tuple[str, str]:
    llm = os.environ.get("LLM_MODEL") or env.get("LLM_MODEL", "")
    vlm = os.environ.get("VLM_MODEL") or env.get("VLM_MODEL", "")
    if not llm or not vlm:
        raise RuntimeError("LLM_MODEL and VLM_MODEL must be set in .env or .env.example")
    result = ssh(host, "curl -fsS -m 5 http://127.0.0.1:11434/api/tags", timeout=20)
    if result.returncode != 0:
        raise RuntimeError(f"could not list remote Ollama models: {result.stderr.strip()}")
    names = {str(m.get("name") or "") for m in json.loads(result.stdout).get("models", [])}
    missing = [m for m in (llm, vlm) if m not in names]
    if missing:
        raise RuntimeError(f"missing Ollama models on vaultstackai: {', '.join(missing)}")
    print(f"models verified: text={llm} vision={vlm}")
    return llm, vlm


def warm_models(host: str, models: tuple[str, str]) -> None:
    llm, vlm = models
    script = f"""
import json, urllib.request
for model in ({llm!r}, {vlm!r}):
    body = json.dumps({{"model": model, "prompt": "Reply OK", "stream": false,
                       "keep_alive": "30m", "options": {{"num_predict": 1}}}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                 headers={{"Content-Type": "application/json"}})
    with urllib.request.urlopen(req, timeout=600) as response:
        response.read()
    print("warmed " + model)
"""
    result = ssh(host, f"python3 - <<'PY'\n{script}\nPY", timeout=660)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "model warm-up failed")
    print(result.stdout.strip())


def start_tunnel(host: str, local_port: int) -> subprocess.Popen:
    command = [
        "ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30", "-L",
        f"127.0.0.1:{local_port}:127.0.0.1:{DEFAULT_REMOTE_PORT}", host,
    ]
    proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            error = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(error.strip() or "SSH tunnel exited")
        if port_open(local_port):
            return proc
        time.sleep(0.4)
    proc.terminate()
    raise RuntimeError("SSH tunnel did not open")


def main() -> int:
    parser = argparse.ArgumentParser(description="Start Contractzee 1308 on vaultstackai and open the UI")
    parser.add_argument("--host", default=os.environ.get("CONTRACTZEE_SSH_HOST", DEFAULT_HOST))
    parser.add_argument("--service", default=os.environ.get("CONTRACTZEE_SERVICE", DEFAULT_SERVICE))
    parser.add_argument("--local-port", type=int, default=int(os.environ.get("CONTRACTZEE_LOCAL_PORT", "0")))
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--no-warm", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    env = load_env()
    print(f"remote host: {args.host}")
    health = ensure_remote(args.host, args.service, args.restart)
    print(f"remote health: {health.get('status')} docs={health.get('stats', {}).get('documents')}")
    models = verify_models(args.host, env, health)
    if not args.no_warm:
        warm_models(args.host, models)

    local_port = pick_port(args.local_port or 18096)
    proc = start_tunnel(args.host, local_port)
    url = f"http://localhost:{local_port}"
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            local_health = http_json(f"{url}/api/health", timeout=3)
            if local_health.get("status"):
                break
        except Exception:
            time.sleep(0.5)
    print(f"Contractzee UI: {url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        while proc.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        print("closing tunnel")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
