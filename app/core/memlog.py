"""Where the 512MB goes: log the memory at each phase boundary.

A 1000-page audit was killed by the OOM killer three times (Render: instance
zpsjp Dec 5 11:18, instance plzml Dec 6 01:05, instance vdvd9 Dec 6 01:45, all
"used over 512MB"), and the free plan's dashboard refuses to show memory
("upgrade to view application metrics"). The live curve of the 01:45 run, read
back from these rows: 117.1MB at audit start, 212.0MB with the 1000 pages
loaded, 386.2MB when the text checks finished, 387.2MB once Chromium opened its
first page, then the container died. So the browser never had headroom, and the
first guard could not see it: it read this process's own RSS while Chromium is
a child process in the same container (Fathi, item 81, 2026-12-06).

Two numbers now: `rss_mb()` is this process, `container_mb()` is every process
in the container, Chromium included, which is what the 512MB limit counts.
"""
import gc
import logging
import os

log = logging.getLogger("zuhoor.debug")

# cgroup v2 first, then v1. `anon` is the anonymous (process) memory of the
# whole cgroup: it counts Chromium's pages and leaves out the file cache the
# kernel reclaims on its own, so it is the honest number to guard on.
_CGROUP_V2_STAT = "/sys/fs/cgroup/memory.stat"
_CGROUP_V1_STAT = "/sys/fs/cgroup/memory/memory.stat"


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


def _cgroup_value(path: str, key: str) -> float | None:
    try:
        with open(path) as f:
            for line in f:
                parts = line.split()
                if parts and parts[0] == key:
                    return round(int(parts[1]) / (1024.0 * 1024.0), 1)
    except (OSError, ValueError):
        return None
    return None


def container_mb() -> float | None:
    """Every process in this container in MB (Chromium included), or None.

    cgroup v2 keeps it as `anon` in memory.stat; v1 as `total_rss`. Where
    neither exists (a dev laptop, the test runner) this returns None and the
    caller falls back to this process's RSS.
    """
    mb = _cgroup_value(_CGROUP_V2_STAT, "anon")
    if mb is not None:
        return mb
    return _cgroup_value(_CGROUP_V1_STAT, "total_rss")


_PROC_CGROUP = "/proc/self/cgroup"
_CGROUP_V2_MAX = "/sys/fs/cgroup/memory.max"
_CGROUP_V1_MAX = "/sys/fs/cgroup/memory/memory.limit_in_bytes"
_HUGE = 1 << 60

# Above this the machine is not a small container, and a cap measured for a
# 512MB box would stop work that has room to spare.
GUARD_MACHINE_MAX_MB = 1024.0


def limit_mb() -> float | None:
    """The container's memory limit in MB, or None when there is no limit."""
    for path in (_CGROUP_V2_MAX, _CGROUP_V1_MAX):
        try:
            with open(path) as f:
                raw = f.read().strip()
        except OSError:
            continue
        if raw in ("", "max"):
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        if value >= _HUGE:
            return None
        return round(value / (1024.0 * 1024.0), 1)
    return None


def on_render() -> bool:
    """Is this the Render instance the caps were measured on?

    Render sets RENDER=true for every service. Without it, a cap that assumes
    512MB is a guess about a machine that never said it was small.
    """
    return bool(os.environ.get("RENDER"))


def guard_cap(default_mb: float) -> float | None:
    """The cap a phase should stop at, or None when the guard does not apply.

    The caps (300MB for the browser, 350MB to start an audit) were measured on
    the 512MB Render instance. On a machine with a big limit the same number
    stops work that has gigabytes free - the GitHub runner failed six tests for
    exactly that reason (2026-12-06). An unknown limit keeps the cap: that is
    the Render case, where memory.max is not readable.
    """
    limit = limit_mb()
    if limit is not None and limit > GUARD_MACHINE_MAX_MB:
        return None
    if limit is None and not on_render():
        # A bare machine with no limit: a cap measured on a 512MB box says
        # nothing here (the GitHub runner, and any dev laptop).
        return None
    return default_mb


def in_container() -> bool:
    """Does this process have a cgroup of its own, or the machine's root one?

    On a CI runner the job runs in the root cgroup ("0::/"), so `anon` in
    memory.stat counts every process on the machine - other people's memory
    read as ours. The first CI run saw 438MB of "our" memory that way and
    refused an audit that had gigabytes free (run 47590352655, 2026-12-06). On
    Render the app has its own cgroup, and there the total is the truth.
    """
    try:
        with open(_PROC_CGROUP) as f:
            for line in f:
                parts = line.strip().split(":", 2)
                if len(parts) == 3 and parts[2] not in ("", "/"):
                    return True
    except OSError:
        return False
    return False


def current_mb() -> float | None:
    """The number a memory guard should use: the container when there is one."""
    if in_container():
        mb = container_mb()
        if mb is not None:
            return mb
    return rss_mb()


def gc_now() -> None:
    """Collect what the audit just let go of, before the browser starts."""
    gc.collect()


def trim() -> float | None:
    """Hand the freed heap back to the OS before the browser starts.

    Python keeps freed arenas, so a 1000-page crawl that just dropped 999 pages
    still reads 346.8MB and the guard refuses the browser (run 46, item 88).
    glibc's malloc_trim returns those arenas. Returns the RSS after the trim,
    or None when this libc has no malloc_trim (nothing to do then).
    """
    gc.collect()
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim(0)
    except Exception:  # noqa: BLE001 - musl, macOS, or no libc handle
        return None
    gc.collect()
    return rss_mb()


def note(tag: str, extra: str = "") -> float | None:
    """Record one memory checkpoint. Never raises into the crawl.

    Returns this process's RSS (the number the first version logged); the
    container total goes into the same row as `cg_mb`.
    """
    rss = rss_mb()
    cg = container_mb()
    if rss is None and cg is None:
        return None
    try:
        from app.core.debuglog import record_error
        record_error(RuntimeError("memory"), where="memory",
                     path=str(tag)[:60], method="BG",
                     extra=f"rss_mb={rss} cg_mb={cg} {extra}".strip())
    except Exception:  # noqa: BLE001 - measuring must never break a scan
        log.warning("memory note failed at %s", tag)
    return rss
