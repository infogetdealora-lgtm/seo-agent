"""Where the 512MB goes: log this process's RSS at each phase boundary.

A 1000-page audit was killed by the OOM killer twice (Render: instance zpsjp
on Dec 5 11:18, instance plzml on Dec 6 01:05, both "used over 512MB"), and the
free plan's dashboard refuses to show memory ("upgrade to view application
metrics"). Measured locally, loading the whole run's 1000 pages costs ~19MB and
the audit path itself ~9MB, so the number has to come from the live process:
one debug_errors row per phase with the RSS in MB (Fathi, item 80, 2026-12-06).
"""
import logging

log = logging.getLogger("zuhoor.debug")


def rss_mb() -> float | None:
    """This process's resident set in MB, or None where /proc is not readable."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except OSError:
        return None
    return None


def note(tag: str, extra: str = "") -> float | None:
    """Record one memory checkpoint. Never raises into the crawl."""
    mb = rss_mb()
    if mb is None:
        return None
    try:
        from app.core.debuglog import record_error
        record_error(RuntimeError("memory"), where="memory",
                     path=str(tag)[:60], method="BG",
                     extra=f"rss_mb={mb} {extra}".strip())
    except Exception:  # noqa: BLE001 - measuring must never break a scan
        log.warning("memory note failed at %s", tag)
    return mb
