"""Backup and restore of everything Research Scout keeps locally.

A backup is one file that contains:

- a consistent snapshot of the SQLite database (searches, results, found
  emails, outreach campaigns, contacts, messages, activity, encrypted
  connector tokens),
- ``data/local.json`` (account, AI writer keys, SMTP/IMAP settings, connector
  setup, OAuth client secrets, preference fields),
- every CSV in ``data/exports``,
- ``.env`` when the project has one.

The HTTP cache is not included: it can be downloaded again.

The file is a plain zip when no passphrase is given. With a passphrase the zip
is encrypted with AES-256-GCM; the key comes from PBKDF2-HMAC-SHA256
(200,000 iterations) and a random salt. A wrong passphrase fails cleanly
before any local data is touched.
"""

from __future__ import annotations

import io
import json
import os
import secrets
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from . import store
from .config import DATA_DIR, ENV_FILE, EXPORT_DIR
from .core import local

MAGIC = b"RSBK1"
SALT_BYTES = 16
NONCE_BYTES = 12
PBKDF2_ITERATIONS = 200_000
FORMAT = "research-scout-backup"
FORMAT_VERSION = 1
DB_NAME = "research_scout.db"
LOCAL_NAME = "local.json"
ENV_NAME = "env"
MANIFEST_NAME = "manifest.json"


class BackupError(ValueError):
    """A backup/restore problem the API can show to the user."""


# ---------------------------------------------------------------- encryption


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def _encrypt(payload: bytes, passphrase: str) -> bytes:
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    ciphertext = AESGCM(_derive_key(passphrase, salt)).encrypt(nonce, payload, None)
    return MAGIC + salt + nonce + ciphertext


def _decrypt(payload: bytes, passphrase: str) -> bytes:
    if len(payload) < len(MAGIC) + SALT_BYTES + NONCE_BYTES + 16:
        raise BackupError("The backup file is too short or damaged.")
    salt = payload[len(MAGIC): len(MAGIC) + SALT_BYTES]
    nonce = payload[len(MAGIC) + SALT_BYTES: len(MAGIC) + SALT_BYTES + NONCE_BYTES]
    ciphertext = payload[len(MAGIC) + SALT_BYTES + NONCE_BYTES:]
    try:
        return AESGCM(_derive_key(passphrase, salt)).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise BackupError("Wrong passphrase or damaged backup.") from exc


# ------------------------------------------------------------------- snapshot


def _counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    conn = store.db()
    for table in ("jobs", "artifacts", "author_emails", "campaigns", "contacts",
                  "messages", "campaign_events", "connector_tokens"):
        try:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            counts[table] = int(row["n"] if row is not None else 0)
        except sqlite3.Error:
            counts[table] = 0
    return counts


def _db_bytes() -> bytes:
    """Consistent SQLite snapshot, safe while WAL writes are happening."""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / DB_NAME
        dst = sqlite3.connect(target)
        try:
            with store.db_lock:
                store.db().backup(dst)
        finally:
            dst.close()
        return target.read_bytes()


def _zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(DB_NAME, _db_bytes())
        if local.LOCAL_PATH.exists():
            archive.writestr(LOCAL_NAME, local.LOCAL_PATH.read_bytes())
        if ENV_FILE.exists():
            archive.writestr(ENV_NAME, ENV_FILE.read_bytes())
        if EXPORT_DIR.exists():
            for path in sorted(EXPORT_DIR.glob("*.csv")):
                if path.is_file():
                    archive.writestr(f"exports/{path.name}", path.read_bytes())
        manifest = {
            "format": FORMAT,
            "version": FORMAT_VERSION,
            "created_at": time.time(),
            "created_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "counts": _counts(),
            "has_local_settings": local.LOCAL_PATH.exists(),
            "has_env": ENV_FILE.exists(),
            "exports": sorted(
                path.name for path in EXPORT_DIR.glob("*.csv") if path.is_file()
            ) if EXPORT_DIR.exists() else [],
        }
        archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2))
    return buffer.getvalue()


def create_backup(passphrase: str = "") -> bytes:
    """Return the backup file bytes (plain zip or AES-GCM encrypted)."""
    payload = _zip_bytes()
    if passphrase:
        return _encrypt(payload, passphrase)
    return payload


# -------------------------------------------------------------------- restore


def _read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        raw = archive.read(MANIFEST_NAME)
        manifest = json.loads(raw.decode("utf-8"))
    except (KeyError, ValueError, UnicodeDecodeError) as exc:
        raise BackupError("This file is not a Research Scout backup.") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("This file is not a Research Scout backup.")
    if int(manifest.get("version") or 0) > FORMAT_VERSION:
        raise BackupError("This backup was made by a newer version of Research Scout.")
    return manifest


def _validate_db(blob: bytes) -> None:
    if not blob.startswith(b"SQLite format 3\x00"):
        raise BackupError("The backup database file is damaged.")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / DB_NAME
        path.write_bytes(blob)
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            conn.close()
        except sqlite3.Error as exc:
            raise BackupError("The backup database file is damaged.") from exc
    if "jobs" not in tables:
        raise BackupError("The backup database does not contain Research Scout data.")


def _pre_restore_backup() -> None:
    """Keep the current data before a restore overwrites it."""
    try:
        folder = DATA_DIR / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        path = folder / f"pre-restore-{stamp}.rsbackup"
        path.write_bytes(_zip_bytes())
        try:
            path.chmod(0o600)
        except OSError:
            pass
    except Exception:  # noqa: BLE001 — a safety copy must never block the restore
        pass


def restore_backup(payload: bytes, passphrase: str = "") -> dict[str, Any]:
    """Replace local data with a backup file. Validates before touching data."""
    if not payload:
        raise BackupError("The backup file is empty.")
    if payload.startswith(MAGIC):
        if not passphrase:
            raise BackupError("This backup is encrypted. Enter its passphrase.")
        payload = _decrypt(payload, passphrase)

    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile as exc:
        if passphrase:
            raise BackupError("Wrong passphrase or damaged backup.") from exc
        raise BackupError("This file is not a Research Scout backup.") from exc

    with archive:
        manifest = _read_manifest(archive)
        names = set(archive.namelist())
        if DB_NAME not in names and LOCAL_NAME not in names:
            raise BackupError("The backup contains no data to restore.")

        db_blob = archive.read(DB_NAME) if DB_NAME in names else None
        if db_blob is not None:
            _validate_db(db_blob)
        local_blob = archive.read(LOCAL_NAME) if LOCAL_NAME in names else None
        if local_blob is not None:
            try:
                parsed = json.loads(local_blob.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise BackupError("The backup settings file is damaged.") from exc
            if not isinstance(parsed, dict):
                raise BackupError("The backup settings file is damaged.")
        env_blob = archive.read(ENV_NAME) if ENV_NAME in names else None
        exports: dict[str, bytes] = {}
        for name in sorted(names):
            if not name.startswith("exports/") or name.endswith("/"):
                continue
            filename = name[len("exports/"):]
            # Exports stay flat inside data/exports; no sub-paths or traversal.
            if "/" in filename or "\\" in filename or filename in ("", ".", ".."):
                continue
            exports[filename] = archive.read(name)

    _pre_restore_backup()

    data_dir = DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)

    # Database: close the live connection, swap the file, reopen with migrations.
    if db_blob is not None:
        db_path = store.DB_PATH
        db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = db_path.with_suffix(".db.restore.tmp")
        tmp_path.write_bytes(db_blob)
        store.close_db()
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(db_path) + suffix)
            if target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
        os.replace(tmp_path, db_path)
        store.db()

    # Local settings / secrets keep mode 0600.
    if local_blob is not None:
        local.LOCAL_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_local = local.LOCAL_PATH.with_suffix(".json.restore.tmp")
        tmp_local.write_bytes(local_blob)
        try:
            tmp_local.chmod(0o600)
        except OSError:
            pass
        os.replace(tmp_local, local.LOCAL_PATH)

    if env_blob is not None:
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_env = ENV_FILE.with_suffix(".env.restore.tmp")
        tmp_env.write_bytes(env_blob)
        try:
            tmp_env.chmod(0o600)
        except OSError:
            pass
        os.replace(tmp_env, ENV_FILE)

    if exports:
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        for filename, blob in exports.items():
            (EXPORT_DIR / filename).write_bytes(blob)

    restored_counts = _counts()
    return {
        "ok": True,
        "restored": {
            "manifest": manifest,
            "database": db_blob is not None,
            "local_settings": local_blob is not None,
            "env": env_blob is not None,
            "exports": len(exports),
            "counts": restored_counts,
        },
    }
