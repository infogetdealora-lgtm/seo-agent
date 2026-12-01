"""Translation catalogs. All user-facing strings come from JSON catalogs.
No hardcoded text in templates; scripts/check_i18n.py fails CI on missing keys."""
import json
from pathlib import Path

LOCALES_DIR = Path(__file__).parent / "locales"
SUPPORTED = ("ar", "en")
DEFAULT = "ar"
_cache: dict[str, dict[str, str]] = {}


def catalog(lang: str) -> dict[str, str]:
    if lang not in _cache:
        _cache[lang] = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return _cache[lang]


def t(key: str, lang: str = DEFAULT, **kw) -> str:
    text = catalog(lang).get(key) or catalog(DEFAULT).get(key) or key
    return text.format(**kw) if kw else text


def is_rtl(lang: str) -> bool:
    return lang == "ar"
