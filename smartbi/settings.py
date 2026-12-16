"""Application settings chosen on the Settings page (data/settings.json).

The password of the email account is never written in this file: it is kept by Windows Credential Manager
(through ``keyring``), or read from SMARTBI_SMTP_PASSWORD in the .env file.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from typing import Any

from . import config

log = logging.getLogger("smartbi.settings")
_lock = threading.RLock()
_cache: dict[str, Any] = {"stamp": None, "data": None}
KEYRING_SERVICE = "SmartBI email"

DEFAULTS: dict[str, Any] = {
    "language": "en",
    "recipients": [],               # filled with SMARTBI_MANAGER_EMAIL when nothing is saved
    "alerts_enabled": True,
    "alert_rules": [],              # see alerts.Rule
    "alerts_sent": {},              # rule id -> signature of the last situation sent by email
    "calculations": {},             # table name -> calculations created by the user, see calc.py
    "smtp": {"host": "smtp.gmail.com", "port": 587, "security": "starttls", "user": "", "sender_name": "SmartBI"},
}


def _stamp():
    path = config.SETTINGS_PATH
    try:
        return str(path), path.stat().st_mtime_ns, path.stat().st_size
    except OSError:
        return str(path), None, None


def load() -> dict[str, Any]:
    """Current settings (a copy), completed with the default values."""
    with _lock:
        stamp = _stamp()
        if _cache["data"] is None or _cache["stamp"] != stamp:
            data = copy.deepcopy(DEFAULTS)
            if config.MANAGER_EMAIL:
                data["recipients"] = [config.MANAGER_EMAIL]
            if stamp[1] is not None:
                try:
                    saved = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
                    data.update({k: v for k, v in saved.items() if k in DEFAULTS and k != "smtp"})
                    data["smtp"].update(saved.get("smtp") or {})
                except (OSError, ValueError, AttributeError):
                    log.exception("Settings file unreadable: default values are used")
            _cache.update(stamp=stamp, data=data)
        return copy.deepcopy(_cache["data"])


def save(**values: Any) -> None:
    """Change some settings; the file is replaced in one step so it can never be half written."""
    with _lock:
        data = {**load(), **values}
        path = config.SETTINGS_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        _cache["data"] = None


def get(name: str) -> Any:
    return load()[name]


# --------------------------------------------------------------------------- password of the email account
def smtp_password(user: str) -> str:
    if config.SMTP_PASSWORD:
        return config.SMTP_PASSWORD
    if not user:
        return ""
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, user) or ""
    except Exception:
        log.exception("Password store unavailable")
        return ""


def store_smtp_password(user: str, password: str) -> bool:
    """Save (or remove, when empty) the password in the system's password store."""
    try:
        import keyring

        if password:
            keyring.set_password(KEYRING_SERVICE, user, password)
        elif keyring.get_password(KEYRING_SERVICE, user):
            keyring.delete_password(KEYRING_SERVICE, user)
        return True
    except Exception:
        log.exception("The password could not be stored")
        return False
