"""Collect one competitor's public marketing evidence with REM.

REM (reverse-engineer-marketing, MIT) is a Node CLI. We call it with
`--no-ai --json`: it prints the evidence bundle to stdout and never calls a
model, so this step needs no API key and costs nothing. Writing the report
with the customer's own provider key is slice 2.

Nothing here touches the customer's site: it only reads public pages, the same
ones a browser reads. The target is only ever a bare public domain: scheme,
path, port, credentials, IPs and localhost are rejected before the CLI runs,
so a pasted http://169.254.169.254/ can never reach it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess

REM_CLI = os.environ.get("REM_CLI", "/opt/rem/dist/cli.js")
REM_NODE = os.environ.get("REM_NODE", "node")
# 120 s is the ceiling Ahmed set for this path only. The measured CLI run is
# 5.4-9.9 s, so the ceiling is a fuse, not the expected wait.
REM_TIMEOUT_S = int(os.environ.get("REM_TIMEOUT_S", "120"))
MAX_BUNDLE_BYTES = 2 * 1024 * 1024  # measured bundles are 22-31 KB; this is a fuse

_DOMAIN_RE = re.compile(
    r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$"
)
_MODEL_KEY_MARKERS = ("ANTHROPIC", "OPENAI", "GEMINI", "GOOGLE_API", "CODEX", "CLAUDE")
_BLOCKED_TLDS = {"local", "internal", "localhost", "test", "invalid", "example", "lan"}


class RemError(Exception):
    """code is a stable machine key; the route maps it to a message."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def normalize_domain(raw: str) -> str:
    """'https://WWW.Coupnk.com/sa/?x=1' -> 'coupnk.com'. Raises RemError."""
    text = (raw or "").strip().lower()
    text = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", text)   # scheme
    text = text.split("/")[0].split("?")[0].split("#")[0]
    text = text.split("@")[-1].split(":")[0]             # credentials, port
    if text.startswith("www."):
        text = text[4:]
    if not _DOMAIN_RE.match(text):
        raise RemError("rem_bad_domain", text[:80])
    if text.rsplit(".", 1)[-1] in _BLOCKED_TLDS:
        raise RemError("rem_bad_domain", text[:80])
    return text


def collect(domain: str, timeout_s: int = REM_TIMEOUT_S) -> dict:
    """Run the collector and return its bundle. Raises RemError."""
    if not os.path.exists(REM_CLI):
        raise RemError("rem_not_installed", REM_CLI)
    cmd = [REM_NODE, REM_CLI, domain, "--no-ai", "--json"]
    # Slice 1 is zero-AI: no model key ever reaches the collector, even if the
    # host environment happens to hold one.
    env = {k: v for k, v in os.environ.items()
           if not any(t in k.upper() for t in _MODEL_KEY_MARKERS)}
    env["REM_CACHE_DIR"] = "/tmp/rem-cache"
    # Say who is fetching: the competitor's logs should show a name, not a
    # browser pretending to be a person.
    env.setdefault(
        "REM_USER_AGENT",
        "ZuhoorBot/1.0 (+https://seo-agent-yq46.onrender.com; competitor teardown)",
    )
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=timeout_s, env=env, cwd="/tmp"
        )
    except subprocess.TimeoutExpired:
        raise RemError("rem_timeout", str(timeout_s))
    except OSError as exc:  # node missing from PATH
        raise RemError("rem_not_installed", str(exc)[:120])

    out = proc.stdout or b""
    if proc.returncode != 0 or not out.strip():
        tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RemError("rem_failed", " | ".join(tail)[:300])
    if len(out) > MAX_BUNDLE_BYTES:
        raise RemError("rem_too_large", str(len(out)))
    try:
        bundle = json.loads(out)
    except json.JSONDecodeError:
        raise RemError("rem_bad_json", "")
    if not isinstance(bundle, dict) or not isinstance(bundle.get("evidence"), list):
        raise RemError("rem_bad_json", "")
    return bundle


def counts(bundle: dict) -> dict:
    """The three numbers the page shows first."""
    return {
        "evidence": len(bundle.get("evidence") or []),
        "unknowns": len(bundle.get("unknowns") or []),
        "channels": len(bundle.get("scorecard") or []),
    }
