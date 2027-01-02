"""The language of the request being served, for text the server writes (names, labels).

A small ASGI middleware reads Accept-Language once per request; code deep in a service can
then pick a person's name in the page's language without every function taking `lang`.
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Optional

_request_lang: ContextVar[str] = ContextVar("request_lang", default="ar")


def request_lang() -> str:
    return _request_lang.get()


def place_name(ar_name: Optional[str], en_name: Optional[str], lang: Optional[str] = None) -> str:
    """A line or stop name in the request's language: the English name on English pages when there is one."""
    use = lang or request_lang()
    if use == "en" and en_name:
        return en_name
    return ar_name or en_name or ""


def person_name(name: Optional[str], name_ar: Optional[str], lang: Optional[str] = None) -> str:
    """A person's name in the request's language: the Arabic name on Arabic pages when there is one."""
    use = lang or request_lang()
    if use == "ar" and name_ar:
        return name_ar
    return name or name_ar or ""


class RequestLanguageMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        lang = "ar"
        for key, value in scope.get("headers") or []:
            if key == b"accept-language":
                lang = "en" if value.decode("latin-1").strip().lower().startswith("en") else "ar"
                break
        token = _request_lang.set(lang)
        try:
            await self.app(scope, receive, send)
        finally:
            _request_lang.reset(token)


_SEASONS_AR = {"fall": "خريف", "spring": "ربيع", "summer": "صيف"}

FACULTIES_AR = {
    "ai & data science": "الذكاء الاصطناعي وعلوم البيانات",
    "artificial intelligence & data science": "الذكاء الاصطناعي وعلوم البيانات",
    "computer science": "علوم الحاسب",
    "cs": "علوم الحاسب",
    "cybersecurity": "الأمن السيبراني",
    "cyber security": "الأمن السيبراني",
}


def term_label(name: Optional[str], lang: Optional[str] = None) -> str:
    """"Fall 2026" on English pages, "فصل خريف 2026" on Arabic ones."""
    if not name:
        return ""
    if (lang or request_lang()) != "ar":
        return name
    parts = name.split()
    if len(parts) == 2 and parts[0].lower() in _SEASONS_AR:
        return f"فصل {_SEASONS_AR[parts[0].lower()]} {parts[1]}"
    return name


def faculty_label(name: Optional[str], lang: Optional[str] = None) -> Optional[str]:
    if not name or (lang or request_lang()) != "ar":
        return name
    return FACULTIES_AR.get(name.strip().lower(), name)
