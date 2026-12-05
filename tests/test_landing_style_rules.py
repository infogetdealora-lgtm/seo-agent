"""House style: no full stop at the end of a heading, badge or button."""
import re
from pathlib import Path

TPL = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
HEAD = re.compile(r"<h[123][^>]*>(.*?)</h[123]>", re.S)
TAG = re.compile(r"<[^>]+>")
TRAIL = (".", "\u3002")


def _texts(path):
    html = path.read_text(encoding="utf-8", errors="ignore")
    for m in HEAD.finditer(html):
        for chunk in re.findall(r"<span[^>]*>(.*?)</span>", m.group(1), re.S):
            yield TAG.sub("", chunk).strip()
        yield TAG.sub("", m.group(1)).strip()


def test_no_heading_ends_with_a_full_stop():
    bad = []
    for path in sorted(TPL.rglob("*.html")):
        for text in _texts(path):
            if text.endswith(TRAIL):
                bad.append(f"{path.name}: {text[:50]}")
    assert not bad, "heading ends with a full stop: " + "; ".join(bad)
