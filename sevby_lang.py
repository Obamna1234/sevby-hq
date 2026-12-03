"""Languages for the SEVBY desktop app.

The English text is the key: T("Add songs") returns the text in the chosen language, or the English text when a
translation is missing. Placeholders use {name}: T("{n} songs", n=3).
Translations live in sevby_strings.py (generated from i18n/*.json by i18n/build.py; do not edit it by hand).
"""
from __future__ import annotations

import locale
import sys

try:
    from sevby_strings import STRINGS  # {code: {english: translated}}
except Exception:  # running without the generated file: English only
    STRINGS = {}

# Every language, by its own name, in the order people expect: Latin script A-Z, then the other scripts.
LANGS: list[tuple[str, str, str]] = [  # (code, own name, English name)
    ("id", "Bahasa Indonesia", "Indonesian"),
    ("ms", "Bahasa Melayu", "Malay"),
    ("ca", "Català", "Catalan"),
    ("cs", "Čeština", "Czech"),
    ("da", "Dansk", "Danish"),
    ("de", "Deutsch", "German"),
    ("en", "English", "English"),
    ("es", "Español", "Spanish"),
    ("es-419", "Español (Latinoamérica)", "Spanish (Latin America)"),
    ("fil", "Filipino", "Filipino"),
    ("fr", "Français", "French"),
    ("hr", "Hrvatski", "Croatian"),
    ("it", "Italiano", "Italian"),
    ("hu", "Magyar", "Hungarian"),
    ("nl", "Nederlands", "Dutch"),
    ("nb", "Norsk", "Norwegian"),
    ("pl", "Polski", "Polish"),
    ("pt", "Português", "Portuguese"),
    ("pt-BR", "Português (Brasil)", "Portuguese (Brazil)"),
    ("ro", "Română", "Romanian"),
    ("sk", "Slovenčina", "Slovak"),
    ("fi", "Suomi", "Finnish"),
    ("sv", "Svenska", "Swedish"),
    ("vi", "Tiếng Việt", "Vietnamese"),
    ("tr", "Türkçe", "Turkish"),
    ("el", "Ελληνικά", "Greek"),
    ("bg", "Български", "Bulgarian"),
    ("ru", "Русский", "Russian"),
    ("sr", "Српски", "Serbian"),
    ("uk", "Українська", "Ukrainian"),
    ("he", "עברית", "Hebrew"),
    ("ar", "العربية", "Arabic"),
    ("fa", "فارسی", "Persian"),
    ("ur", "اردو", "Urdu"),
    ("hi", "हिन्दी", "Hindi"),
    ("bn", "বাংলা", "Bengali"),
    ("th", "ไทย", "Thai"),
    ("ko", "한국어", "Korean"),
    ("ja", "日本語", "Japanese"),
    ("zh-Hans", "简体中文", "Chinese (Simplified)"),
    ("zh-Hant", "繁體中文", "Chinese (Traditional)"),
]
RTL = {"he", "ar", "fa", "ur"}
# Tk on Linux draws text without a shaping engine: Devanagari and Bengali vowel signs land in the wrong place.
# Those two stay phone-only there (Windows and macOS shape them correctly).
UNSHAPED = {"hi", "bn"} if sys.platform.startswith("linux") else set()
LANGS = [l for l in LANGS if l[0] not in UNSHAPED]
CODES = {c for c, _, _ in LANGS}

_current = "en"


def system_language() -> str:
    """Best guess from the computer's settings (falls back to English)."""
    try:
        loc = (locale.getlocale()[0] or "") or (locale.getdefaultlocale()[0] or "")  # type: ignore[attr-defined]
    except Exception:
        loc = ""
    loc = loc.replace("_", "-")
    low = loc.lower()
    names = {  # Windows reports names like "German_Germany"
        "indonesian": "id", "malay": "ms", "catalan": "ca", "czech": "cs", "danish": "da", "german": "de",
        "spanish": "es", "filipino": "fil", "french": "fr", "croatian": "hr", "italian": "it", "hungarian": "hu",
        "dutch": "nl", "norwegian": "nb", "polish": "pl", "portuguese": "pt", "romanian": "ro", "slovak": "sk",
        "finnish": "fi", "swedish": "sv", "vietnamese": "vi", "turkish": "tr", "greek": "el", "bulgarian": "bg",
        "russian": "ru", "serbian": "sr", "ukrainian": "uk", "hebrew": "he", "arabic": "ar", "persian": "fa",
        "farsi": "fa", "urdu": "ur", "hindi": "hi", "bengali": "bn", "thai": "th", "korean": "ko",
        "japanese": "ja", "chinese": "zh-Hans",
    }
    for k, v in names.items():
        if low.startswith(k):
            if v == "pt" and "brazil" in low:
                return "pt-BR"
            if v == "zh-Hans" and any(x in low for x in ("taiwan", "hong kong", "traditional")):
                return "zh-Hant"
            return v
    base = low.split("-")[0]
    if base == "pt" and low.endswith("br"):
        return "pt-BR"
    if base == "zh":
        return "zh-Hant" if any(x in low for x in ("tw", "hk", "mo", "hant")) else "zh-Hans"
    if base == "es" and len(low) > 3 and not low.endswith("es"):
        return "es-419"
    if base in ("no", "nn", "nb"):
        return "nb"
    if base in ("tl",):
        return "fil"
    if base in ("iw",):
        return "he"
    if base in ("in",):
        return "id"
    return base if base in CODES else "en"


def set_language(code: str) -> str:
    global _current
    _current = code if code in CODES else "en"
    return _current


def language() -> str:
    return _current


def native_name(code: str) -> str:
    return next((n for c, n, _ in LANGS if c == code), "English")


def T(text: str, **kw) -> str:
    out = STRINGS.get(_current, {}).get(text) or text
    if kw:
        try:
            return out.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text.format(**kw)
    return out
