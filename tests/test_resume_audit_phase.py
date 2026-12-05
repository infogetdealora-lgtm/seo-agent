from app.core.crawler import job


class R:
    def __init__(self, frontier):
        self.frontier = frontier


def test_marker_detection():
    assert job.in_audit_phase(R([job.AUDIT_MARK]))
    assert not job.in_audit_phase(R([]))
    assert not job.in_audit_phase(R(["https://a.test/x"]))
    assert job.in_audit_phase(R(["https://a.test/x", job.AUDIT_MARK]))
    assert not job.in_audit_phase(None)
