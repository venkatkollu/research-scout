"""User-owned local settings: the AI writer's API key and the journal identity.

Keys added in the UI live in ``data/local.json`` (mode 0600) rather than in ``.env``,
so the app can offer "paste a key" without rewriting a file the user may be editing.
Nothing here is ever returned in full: the API reports whether a key exists and its
last four characters, nothing more.

``.env`` keys (``OPENROUTER_API_KEY`` / ``NVIDIA_API_KEY`` / ``GROQ_API_KEY``) keep
working: when no UI key is active, ``active_writer`` falls back to them.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from ..config import DATA_DIR, settings

LOCAL_PATH = DATA_DIR / "local.json"
_lock = threading.RLock()

_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")

#: OpenAI-compatible chat endpoints. base_url/model are defaults the UI pre-fills and
#: the user can override — model ids rotate, so the field stays editable.
PRESETS: dict[str, dict[str, str]] = {
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openrouter/auto",
        "docs": "https://openrouter.ai/keys",
        "env": "OPENROUTER_API_KEY",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "docs": "https://console.groq.com/keys",
        "env": "GROQ_API_KEY",
    },
    "nvidia": {
        "label": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "model": "meta/llama-3.3-70b-instruct",
        "docs": "https://build.nvidia.com/api-keys",
        "env": "NVIDIA_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "docs": "https://platform.openai.com/api-keys",
        "env": "OPENAI_API_KEY",
    },
    "ollama": {
        "label": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.2",
        "docs": "https://ollama.com/library",
        "env": "",
    },
    "custom": {
        "label": "Other OpenAI-compatible",
        "base_url": "",
        "model": "",
        "docs": "",
        "env": "",
    },
}

#: Journal identity used by the invitation draft. Empty journal_name reads as "our journal".
DEFAULT_PREFS: dict[str, str] = {
    "journal_name": "",
    "journal_scope": "",
    "journal_url": "",
    "sender_name": "",
    "sender_title": "Editorial Office",
    "sender_email": settings.contact_email,
    #: Where a researcher's reply is forwarded once the system detects it.
    "handoff_email": "",
    #: Mail transport: auto (Gmail/Outlook connector, else SMTP+IMAP), smtp, gmail, outlook.
    "mail_transport": "auto",
}


def _read() -> dict[str, Any]:
    try:
        data = json.loads(LOCAL_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    LOCAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_PATH.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    try:
        LOCAL_PATH.chmod(0o600)
    except OSError:  # e.g. a filesystem without POSIX modes — still readable, never fatal
        pass


def read_local() -> dict[str, Any]:
    """Shared read of data/local.json — mailer.py uses this too, under the same lock."""
    with _lock:
        return _read()


def write_local(data: dict[str, Any]) -> None:
    """Shared write of data/local.json. Callers must hold ``local_lock``."""
    _write(data)


#: One lock for every writer of data/local.json, so prefs, keys and mail credentials
#: can never overwrite each other's section.
local_lock = _lock


def _keys(data: dict[str, Any]) -> dict[str, dict[str, str]]:
    keys = data.get("keys")
    return keys if isinstance(keys, dict) else {}


def get_prefs() -> dict[str, str]:
    prefs = dict(DEFAULT_PREFS)
    stored = _read().get("prefs")
    if isinstance(stored, dict):
        for field in DEFAULT_PREFS:
            value = stored.get(field)
            if isinstance(value, str) and value.strip():
                prefs[field] = value.strip()
    if not prefs["sender_email"]:
        prefs["sender_email"] = settings.contact_email
    return prefs


def set_prefs(**fields: str) -> dict[str, str]:
    with _lock:
        data = _read()
        stored = data.get("prefs") if isinstance(data.get("prefs"), dict) else {}
        for field, value in fields.items():
            if field in DEFAULT_PREFS and isinstance(value, str):
                stored[field] = value.strip()
        data["prefs"] = stored
        _write(data)
    return get_prefs()


def mask(key: str) -> str:
    """How much of a key the API may report back: never the key."""
    if not key:
        return ""
    if len(key) <= 8:
        return "…" + key[-1:]
    return f"{key[:3]}…{key[-4:]}"


def set_key(provider_id: str, api_key: str, *, base_url: str = "", model: str = "",
            label: str = "") -> None:
    """Store a provider's key and make it active.

    A blank ``api_key`` means "keep the stored one" — the UI never echoes a key
    back, so editing just the model or endpoint must not wipe it.
    """
    if not _ID_RE.match(provider_id):
        raise ValueError("unknown provider id")
    preset = PRESETS.get(provider_id, PRESETS["custom"])
    with _lock:
        data = _read()
        keys = _keys(data)
        stored = keys.get(provider_id) or {}
        keys[provider_id] = {
            "api_key": api_key.strip() or str(stored.get("api_key") or ""),
            "base_url": (base_url or preset["base_url"]).strip().rstrip("/"),
            "model": (model or preset["model"]).strip(),
            "label": (label or preset["label"]).strip(),
        }
        data["keys"] = keys
        data["active"] = provider_id
        _write(data)


def delete_key(provider_id: str) -> bool:
    with _lock:
        data = _read()
        keys = _keys(data)
        if provider_id not in keys:
            return False
        keys.pop(provider_id, None)
        data["keys"] = keys
        if data.get("active") == provider_id:
            data["active"] = ""
        _write(data)
    return True


def _env_key(env_name: str) -> str:
    if not env_name:
        return ""
    return getattr(settings, env_name.lower(), "") if env_name.endswith("_KEY") else ""


def stored_keys() -> list[dict[str, Any]]:
    """One row per known provider: configured state, endpoint, model, masked key."""
    data = _read()
    keys = _keys(data)
    active = data.get("active") or ""
    rows: list[dict[str, Any]] = []
    for provider_id, preset in PRESETS.items():
        stored = keys.get(provider_id) or {}
        env = _env_key(preset["env"])
        key = stored.get("api_key") or env
        # Ollama is keyless: "configured" means the user turned it on, not that a key exists.
        enabled = bool(stored) if provider_id == "ollama" else bool(key)
        rows.append({
            "id": provider_id,
            "label": stored.get("label") or preset["label"],
            "base_url": stored.get("base_url") or preset["base_url"],
            "model": stored.get("model") or preset["model"],
            "docs": preset["docs"],
            "env": preset["env"],
            "configured": enabled,
            "key_hint": mask(key) if key else "",
            "source": "stored" if stored.get("api_key") else ("env" if env else ""),
            "active": bool(active and active == provider_id) or (not active and bool(env)),
        })
    return rows


def active_writer() -> dict[str, str] | None:
    """The endpoint + key the draft will use, or None when nothing is configured.

    A UI-saved key wins; otherwise the first ``.env`` key found (OpenRouter, then
    Groq, then NVIDIA) keeps the zero-UI path working. Ollama is only tried when the
    user switched it on — never on every draft.
    """
    data = _read()
    keys = _keys(data)
    active = data.get("active") or ""
    if active in PRESETS and keys.get(active):
        return _writer(active, keys[active], "")
    for provider_id, stored in keys.items():
        if provider_id in PRESETS and stored.get("api_key"):
            return _writer(provider_id, stored, "")
    for provider_id in ("openrouter", "groq", "nvidia"):
        env = _env_key(PRESETS[provider_id]["env"])
        if env:
            return _writer(provider_id, {}, env)
    return None


def _writer(provider_id: str, stored: dict[str, str], env_key: str) -> dict[str, str] | None:
    preset = PRESETS.get(provider_id)
    if not preset:
        return None
    key = stored.get("api_key") or env_key or _env_key(preset["env"])
    if not key and provider_id != "ollama":  # local models need no key
        return None
    return {
        "id": provider_id,
        "label": stored.get("label") or preset["label"],
        "base_url": (stored.get("base_url") or preset["base_url"]).rstrip("/"),
        "model": stored.get("model") or preset["model"],
        "api_key": key,
    }
