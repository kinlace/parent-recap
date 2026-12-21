"""The sign-up page's text in the best-effort languages (#1339), one module each: translated by
AI from the English in `page.TEXT` and not yet checked by a native speaker, which each page in
them says (`ai_note`). A native speaker reviewing one edits only its module."""
from __future__ import annotations

from . import ar, ckb, es, et, fa, kmr, ru, so, sq, sv, tr, uk, vi

_MODULES = {"ar": ar, "so": so, "ru": ru, "uk": uk, "et": et, "tr": tr, "fa": fa, "ckb": ckb,
            "kmr": kmr, "vi": vi, "sq": sq, "sv": sv, "es": es}
TEXT: dict[str, dict[str, str]] = {code: dict(m.TEXT) for code, m in _MODULES.items()}
CONNECTING: dict[str, tuple[str, str, str]] = {code: m.CONNECTING for code, m in _MODULES.items()}
