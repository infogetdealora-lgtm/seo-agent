"""One error type for every SERP provider.

`serpapi.py` predates this module and keeps its own `SerpApiError`; new
providers raise `SerpError`. The pull pipeline catches both, so a failure is
always a failure whatever answered.
"""


class SerpError(Exception):
    """A failed call, with a kind that says whether waiting can fix it.

    kind="auth"   the key is wrong or revoked: a human has to act
    kind="quota"  the plan is spent for this month: a human has to act
    kind="busy"   rate limited or the provider is unwell: retry later
    kind="other"  anything else, including a malformed answer
    """

    def __init__(self, message: str, kind: str = "other"):
        super().__init__(message)
        self.kind = kind
