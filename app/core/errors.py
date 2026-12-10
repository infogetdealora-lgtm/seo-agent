"""Never show raw exception text to users: it can carry SQL, table and column
names. The full error goes to the server log; the DB/UI get a generic code."""
import logging

log = logging.getLogger("zuhoor.errors")
GENERIC = "__error__"


def safe_error(e: BaseException, where: str) -> str:
    log.error("%s failed: %s: %s", where, type(e).__name__, e, exc_info=e)
    return GENERIC
