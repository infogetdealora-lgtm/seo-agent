"""Run the browser phase in a child process of its own.

Measured on the 512MB instance (run 46, 2026-12-06): the audit sits at 332.8MB
of container memory when the text checks finish, so the 300MB guard stops the
browser before it launches and the 17 visual checks are skipped on every
1000-page run. A child process starts from a bare interpreter instead of the
audit's leftovers, so the browser gets its own room; the parent still checks the
guard before spawning, and the child caps itself the same way.

Protocol: one JSON object on stdin, one JSON object on stdout (the last line).
Nothing here may raise into the audit: the parent treats a failed child as
"nothing measured" and marks the visual checks skipped.
"""
import json
import sys
from types import SimpleNamespace


def _settings(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(
        visual_viewports=payload.get("viewports") or "",
        visual_timeout_ms=int(payload.get("timeout_ms") or 20000),
        visual_max_seconds=int(payload.get("max_seconds") or 60),
        visual_max_per_check=int(payload.get("per_check") or 5),
    )


def _pages(payload: dict) -> list:
    out = []
    for p in payload.get("pages") or []:
        url = (p or {}).get("url")
        if not url:
            continue
        out.append(SimpleNamespace(id=(p or {}).get("id"), url=url))
    return out


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        print(json.dumps({"ok": False, "error": "bad payload"}))
        return 2
    pages = _pages(payload)
    if not pages:
        print(json.dumps({"ok": True, "measured": False, "issues": []}))
        return 0
    try:
        from app.core.visual import runner as R
        found = R.run_visual_audit(
            pages,
            settings=_settings(payload),
            max_pages=int(payload.get("max_pages") or 1),
            max_seconds=float(payload.get("max_seconds") or 60),
            guard_mb=payload.get("guard_mb"),
        )
    except Exception as exc:  # noqa: BLE001 - the parent reads this as "nothing measured"
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}))
        return 1
    print(json.dumps({"ok": True, "measured": found is not None,
                      "issues": found or []}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
