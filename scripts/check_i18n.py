#!/usr/bin/env python3
"""CI check: fail if any translation key is missing in ar or en."""
import json
import sys
from pathlib import Path

loc = Path(__file__).resolve().parent.parent / "app" / "locales"
ar = json.loads((loc / "ar.json").read_text(encoding="utf-8"))
en = json.loads((loc / "en.json").read_text(encoding="utf-8"))
missing_ar = sorted(set(en) - set(ar))
missing_en = sorted(set(ar) - set(en))
if missing_ar or missing_en:
    print("Missing in ar:", missing_ar)
    print("Missing in en:", missing_en)
    sys.exit(1)
print(f"i18n OK: {len(ar)} keys in both catalogs")
