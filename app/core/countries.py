"""Target-country list for the add/edit project forms.

Gulf states and Egypt first (Zuhoor's market), Saudi Arabia is the default.
Each entry: (ISO code, Arabic name, English name, flag emoji).
"""

DEFAULT_COUNTRY = "SA"

COUNTRIES: list[tuple[str, str, str, str]] = [
    ("SA", "السعودية", "Saudi Arabia", "🇸🇦"),
    ("AE", "الإمارات", "United Arab Emirates", "🇦🇪"),
    ("KW", "الكويت", "Kuwait", "🇰🇼"),
    ("QA", "قطر", "Qatar", "🇶🇦"),
    ("BH", "البحرين", "Bahrain", "🇧🇭"),
    ("OM", "عُمان", "Oman", "🇴🇲"),
    ("EG", "مصر", "Egypt", "🇪🇬"),
    ("JO", "الأردن", "Jordan", "🇯🇴"),
    ("IQ", "العراق", "Iraq", "🇮🇶"),
    ("LB", "لبنان", "Lebanon", "🇱🇧"),
    ("PS", "فلسطين", "Palestine", "🇵🇸"),
    ("YE", "اليمن", "Yemen", "🇾🇪"),
    ("LY", "ليبيا", "Libya", "🇱🇾"),
    ("TN", "تونس", "Tunisia", "🇹🇳"),
    ("DZ", "الجزائر", "Algeria", "🇩🇿"),
    ("MA", "المغرب", "Morocco", "🇲🇦"),
    ("SD", "السودان", "Sudan", "🇸🇩"),
    ("TR", "تركيا", "Turkey", "🇹🇷"),
    ("GB", "بريطانيا", "United Kingdom", "🇬🇧"),
    ("US", "الولايات المتحدة", "United States", "🇺🇸"),
    ("DE", "ألمانيا", "Germany", "🇩🇪"),
    ("FR", "فرنسا", "France", "🇫🇷"),
]

COUNTRY_CODES = {c[0] for c in COUNTRIES}
