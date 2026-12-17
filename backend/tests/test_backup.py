"""Backup and restore: database, local settings, exports, .env, encryption."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

import app.store as store
from app import backup
from app.core import local


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "research_scout.db"
    monkeypatch.setattr(store, "DB_PATH", db_path)
    monkeypatch.setattr(local, "LOCAL_PATH", tmp_path / "local.json")
    monkeypatch.setattr(backup, "DATA_DIR", tmp_path)
    monkeypatch.setattr(backup, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(backup, "ENV_FILE", tmp_path / ".env")
    store.close_db()
    store.db()
    yield tmp_path
    store.close_db()
    monkeypatch.setattr(store, "_conn", None)


def _seed(root):
    store.create_job("job-1", "perovskite stability", {"topic": "perovskite stability"})
    store.db().execute(
        "INSERT INTO author_emails (key, email, source, updated_at) VALUES (?, ?, ?, ?)",
        ("orcid:0000-0001", "reader@example.edu", "orcid", 1.0),
    )
    (root / "local.json").write_text(json.dumps({
        "account": {"id": "usr_abc", "email": "me@example.edu", "name": "Me"},
        "connectors": {"google": {"client_id": "id", "client_secret": "secret"}},
        "keys": {"openrouter": {"api_key": "sk-test", "model": "m"}},
    }), encoding="utf-8")
    (root / "exports").mkdir(exist_ok=True)
    (root / "exports" / "job-1_leads.csv").write_text("full_name,email\nReader,reader@example.edu\n", encoding="utf-8")
    (root / ".env").write_text("OPENALEX_KEY=abc\n", encoding="utf-8")


def test_plain_backup_roundtrip(env):
    _seed(env)
    blob = backup.create_backup()
    assert not blob.startswith(backup.MAGIC)

    # Change everything after the backup.
    store.db().execute("DELETE FROM jobs")
    store.db().execute("DELETE FROM author_emails")
    (env / "local.json").write_text("{}", encoding="utf-8")
    (env / "exports" / "job-1_leads.csv").unlink()
    (env / ".env").unlink()

    result = backup.restore_backup(blob)
    assert result["ok"] is True
    restored = result["restored"]
    assert restored["database"] is True and restored["local_settings"] is True
    assert restored["env"] is True and restored["exports"] == 1
    assert restored["counts"]["jobs"] == 1
    assert restored["counts"]["author_emails"] == 1

    assert store.get_job("job-1") is not None
    row = store.db().execute("SELECT email FROM author_emails").fetchone()
    assert row["email"] == "reader@example.edu"
    data = json.loads((env / "local.json").read_text(encoding="utf-8"))
    assert data["account"]["email"] == "me@example.edu"
    assert (env / "exports" / "job-1_leads.csv").exists()
    assert (env / ".env").read_text(encoding="utf-8") == "OPENALEX_KEY=abc\n"
    # A safety copy of the pre-restore state was written.
    assert list((env / "backups").glob("pre-restore-*.rsbackup"))


def test_encrypted_backup_needs_passphrase(env):
    _seed(env)
    blob = backup.create_backup("correct horse")
    assert blob.startswith(backup.MAGIC)

    with pytest.raises(backup.BackupError):
        backup.restore_backup(blob)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(blob, "wrong passphrase")
    # Nothing was replaced by the failed attempts.
    assert store.get_job("job-1") is not None
    assert (env / "local.json").exists()

    store.db().execute("DELETE FROM jobs")
    result = backup.restore_backup(blob, "correct horse")
    assert result["restored"]["counts"]["jobs"] == 1
    assert store.get_job("job-1") is not None


def test_invalid_file_is_rejected(env):
    with pytest.raises(backup.BackupError):
        backup.restore_backup(b"not a zip at all")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(b"")


async def test_backup_routes_roundtrip(env, monkeypatch):
    from app.main import app

    _seed(env)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        made = await client.post("/api/backup", json={"passphrase": "pw"})
        assert made.status_code == 200
        assert made.headers["x-backup-encrypted"] == "1"
        assert ".rsbackup" in made.headers["content-disposition"]
        blob = made.content
        assert blob.startswith(backup.MAGIC)

        store.db().execute("DELETE FROM jobs")
        (env / "local.json").write_text("{}", encoding="utf-8")

        # Wrong passphrase returns a readable 400 and keeps local data.
        bad = await client.post("/api/backup/restore", json={
            "data": base64.b64encode(blob).decode("ascii"), "passphrase": "nope",
        })
        assert bad.status_code == 400
        assert "Wrong passphrase" in bad.json()["detail"]
        assert store.get_job("job-1") is None

        good = await client.post("/api/backup/restore", json={
            "data": base64.b64encode(blob).decode("ascii"), "passphrase": "pw",
        })
        assert good.status_code == 200
        assert good.json()["restored"]["counts"]["jobs"] == 1
        assert store.get_job("job-1") is not None
        assert json.loads((env / "local.json").read_text(encoding="utf-8"))["account"]["email"] == "me@example.edu"
