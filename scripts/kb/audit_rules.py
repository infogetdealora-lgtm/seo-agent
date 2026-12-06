#!/usr/bin/env python3
"""Review of the 296 rules: every number has a named source, and what is tested.

Item 84 (Fathi): «مراجعة الـ196 قاعدة عشان كل رقم له مصدر مسمّى وتيست بيتحقق من
الحساب». This script is that review as a number, not an opinion. It reads the
rule corpus and the check registry and prints, then writes, the four counts:

  1. rules with a named source (source_name + source_url + a quote from it)
  2. rules with no check behind them - declared unmeasured, never counted clean
  3. check ids a rule points at that no longer exist in the registry
  4. checks that a test names

Run: python3 scripts/kb/audit_rules.py
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/rules_audit.db")
os.environ.setdefault("SECRET_KEY", "rules-audit")

# Ids the corpus points at that are features, not audit checks: they cannot be
# in the check registry, and each one says why. Anything else that fails to
# resolve is a stale name and must be fixed, not excused.
NOT_A_CHECK = {
    "aeo_score.llms": "a field of the AEO score (llms.txt readiness), not an issue check",
    "aeo_score.trust": "a field of the AEO score (trust signals), not an issue check",
    "geo.crawlers": "the AI-crawler reach probe, reported on the AEO page",
    "geo.llms_txt": "the llms.txt probe, reported on the AEO page",
    "connectors.bing": "a connection state, not a finding",
    "pagespeed": "the PageSpeed API call behind cwv_* checks, not a check itself",
    "altfix": "the alt-text fix action, not a check",
    "lang_missing": "a report field on the page row, not an issue check",
}


def registry_ids() -> set[str]:
    import app.core.audit.checks  # noqa: F401
    import app.core.visual.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    return set(REGISTRY)


def rules() -> list[dict]:
    return json.loads((ROOT / "docs/knowledge-base/rules.json").read_text())["rules"]


def tests_text() -> str:
    return "\n".join(p.read_text(errors="ignore") for p in (ROOT / "tests").glob("*.py"))


def measure() -> dict:
    rs = rules()
    known = registry_ids()
    body = tests_text()
    sourced = [r for r in rs if r.get("source_name") and r.get("source_url")]
    quoted = [r for r in rs if (r.get("quote") or "").strip()]
    with_check = [r for r in rs if r.get("app_checks")]
    mapped = sorted({c for r in rs for c in (r.get("app_checks") or [])})
    stale = [c for c in mapped if c not in known and c not in NOT_A_CHECK]
    named_in_tests = [c for c in mapped if c in body]
    rules_named = [r["id"] for r in rs if re.search(r"\b" + re.escape(r["id"]) + r"\b", body)]
    return {
        "total": len(rs),
        "sourced": len(sourced),
        "quoted": len(quoted),
        "with_check": len(with_check),
        "without_check": len(rs) - len(with_check),
        "mapped_checks": len(mapped),
        "stale_checks": stale,
        "checks_named_in_tests": len(named_in_tests),
        "rules_named_in_tests": len(rules_named),
    }


def report(m: dict) -> str:
    stale = ", ".join(m["stale_checks"]) or "مفيش"
    return f"""# مراجعة القواعد الـ{m['total']} — المصدر والتيست (البند 84)

الرقم اللي تحت مقاس بـ`python3 scripts/kb/audit_rules.py` على `docs/knowledge-base/rules.json`،
و`tests/test_rules_audit.py` بيمنع أي انحدار فيه.

## 1) المصدر المسمّى
- **{m['sourced']} من {m['total']}** قاعدة لها مصدر مسمّى (`source_name` + `source_url`).
- **{m['quoted']} من {m['total']}** معاها اقتباس حرفي من المصدر (`quote`) — مش تلخيص من الذاكرة.
- القاعدة اللي مصدرها ناقص بتفشل في الـCI، مش بتعدّي بصمت.

## 2) اللي بيتقاس واللي مش بيتقاس
- **{m['with_check']}** قاعدة مربوطة بفحص فعلي (`app_checks`).
- **{m['without_check']}** قاعدة مفيش لها فحص — دي بتتسجل «مش مقاسة» في التقارير، مش «سليمة».

## 3) أسماء فحوص قديمة
- **{m['mapped_checks']}** اسم فحص مختلف في الكوربس.
- **{len(m['stale_checks'])}** منهم مش موجود في الـregistry: {stale}
- الأسماء اللي هي ميزة مش فحص (زي `aeo_score.*` و`pagespeed`) مكتوبة في `NOT_A_CHECK` بسبابها؛
  أي اسم تاني مش لاقي مكانه = فشل CI.

## 4) التيست
- **{m['checks_named_in_tests']} من {m['mapped_checks']}** فحص مذكور بالاسم في ملف تيست.
- **{m['rules_named_in_tests']} من {m['total']}** قاعدة مذكورة بالـid في التيستات.
- الباقي فحوص بتتغطى من خلال مسار التقرير مش بالاسم — الرقم ده متثبت كحد أدنى في التيست،
  وبينزلش.
"""


def main() -> int:
    m = measure()
    print(json.dumps(m, ensure_ascii=False, indent=2))
    out = ROOT / "docs/knowledge-base/rules-audit.md"
    out.write_text(report(m), encoding="utf-8")
    print("wrote", out)
    return 1 if m["stale_checks"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
