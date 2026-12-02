from app.core import pagespeed

FIXTURE = {
    "lighthouseResult": {
        "lighthouseVersion": "12.0.0",
        "categories": {
            "performance": {"score": 0.92},
            "accessibility": {"score": 0.81},
            "best-practices": {"score": 0.75},
            "seo": {"score": 1.0},
        },
        "audits": {
            "first-contentful-paint": {"displayValue": "1.2 s", "numericValue": 1200},
            "largest-contentful-paint": {"displayValue": "2.4 s", "numericValue": 2400},
            "total-blocking-time": {"displayValue": "150 ms", "numericValue": 150},
            "cumulative-layout-shift": {"displayValue": "0.05", "numericValue": 0.05},
            "speed-index": {"displayValue": "3.1 s", "numericValue": 3100},
            "interactive": {"displayValue": "4.0 s", "numericValue": 4000},
        },
    },
    "loadingExperience": {
        "overall_category": "FAST",
        "metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"category": "FAST", "percentile": 1500},
        },
    },
}


class FakeResp:
    def raise_for_status(self):
        pass

    def json(self):
        return FIXTURE


def test_parse_scores_metrics_field(monkeypatch):
    captured = {}

    def fake_get(url, params=None, timeout=None):
        captured["params"] = dict(params)
        return FakeResp()

    monkeypatch.setattr(pagespeed.httpx, "get", fake_get)
    res = pagespeed.run_pagespeed("https://example.com", api_key="KEY123")
    assert res["scores"] == {"performance": 92, "accessibility": 81,
                             "best_practices": 75, "seo": 100}
    assert res["metrics"]["lcp"] == {"display": "2.4 s", "value": 2400}
    assert res["metrics"]["cls"]["value"] == 0.05
    assert res["field"]["overall_category"] == "FAST"
    assert captured["params"]["key"] == "KEY123"
    assert captured["params"]["strategy"] == "mobile"
    assert captured["params"]["url"] == "https://example.com"


def test_keyless_omits_key(monkeypatch):
    captured = {}

    def fake_get(url, params=None, timeout=None):
        captured["params"] = dict(params)
        return FakeResp()

    monkeypatch.setattr(pagespeed.httpx, "get", fake_get)
    pagespeed.run_pagespeed("https://example.com")
    assert "key" not in captured["params"]


def test_api_error_raises(monkeypatch):
    class ErrResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"error": {"message": "API key not valid"}}

    monkeypatch.setattr(pagespeed.httpx, "get", lambda *a, **k: ErrResp())
    try:
        pagespeed.run_pagespeed("https://example.com", api_key="bad")
        assert False, "should have raised"
    except RuntimeError as e:
        assert "API key not valid" in str(e)
