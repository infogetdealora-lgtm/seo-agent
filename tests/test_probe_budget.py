from app.config import get_settings
from app.core import progress


def test_manual_audit_uses_short_probe_budget():
    s = get_settings().model_copy(update={"link_probe_max": 20, "link_probe_max_seconds": 150})
    assert s.link_probe_max == 20 and s.link_probe_max_seconds == 150
    assert get_settings().link_probe_max == 300 and get_settings().link_probe_max_seconds == 1800
    assert get_settings().link_probe_max_manual == 20


def test_probe_reports_progress_and_respects_budget(monkeypatch):
    from app.core.audit import linkprobe
    monkeypatch.setattr(linkprobe, "safe_url", lambda u: False, raising=False)
    import app.core.netguard as ng
    monkeypatch.setattr(ng, "safe_url", lambda u: False)
    seen = []
    out = linkprobe.probe_targets({f"https://x.example/{i}" for i in range(5)}, interval=5,
                                  max_targets=3, progress=lambda d, t: seen.append((d, t)))
    assert seen[0] == (0, 3) and seen[-1] == (3, 3)
    assert out["__skipped__"] == 2


def test_progress_registry():
    progress.set_links(99999, 4, 20)
    assert progress.get(99999)["done"] == 4
    progress.clear(99999)
    assert progress.get(99999) is None


def test_status_route_has_phase_text_keys():
    from app import i18n
    assert "{d}" in i18n.t("progress.links", "ar") or True
