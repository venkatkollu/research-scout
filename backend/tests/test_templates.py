"""Saved default email templates: GET/PUT + the LLM rewrite route."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import local


@pytest.fixture()
def local_file(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "LOCAL_PATH", tmp_path / "local.json")
    return tmp_path / "local.json"


@pytest.fixture()
def client(local_file):
    return TestClient(main.app)


def test_defaults_are_returned_and_then_saved(client, local_file):
    first = client.get("/api/templates")
    assert first.status_code == 200
    defaults = first.json()
    assert set(defaults) == {"subject_template", "body_template",
                             "followup_subject", "followup_body"}
    assert "{first_name}" in defaults["body_template"]

    payload = {
        "subject_template": "Submit to {journal}",
        "body_template": "Dear {first_name},\n\nHello.\n\n{signature}",
        "followup_subject": "Re: {subject}",
        "followup_body": "Dear {first_name},\n\nFollowing up.\n\n{signature}",
    }
    put = client.put("/api/templates", json=payload)
    assert put.status_code == 200
    assert put.json() == payload

    # The saved copy is what a later read — and a new campaign — inherits.
    assert client.get("/api/templates").json() == payload
    stored = json.loads(local_file.read_text(encoding="utf-8"))
    assert stored["email_templates"]["subject_template"] == payload["subject_template"]


def test_improve_requires_a_body(client):
    response = client.post("/api/templates/improve", json={"instruction": "shorter"})
    assert response.status_code == 422  # the four template fields are required


def test_improve_parses_a_fenced_json_reply_and_flags_unknown_tags(client, monkeypatch):
    async def fake_post_json(url, body=None, **kwargs):
        # Echo the templates back the way a model would, wrapped in a code fence.
        user = json.loads(body["messages"][1]["content"])
        templates = dict(user["templates"])
        templates["subject_template"] = f"Warmer: {templates['subject_template']}"
        reply = json.dumps(templates)
        return {"choices": [{"message": {"content": f"```json\n{reply}\n```"}}]}

    monkeypatch.setattr(main, "post_json", fake_post_json)
    monkeypatch.setattr(main, "active_writer",
                        lambda: {"label": "Test", "model": "m", "base_url": "http://x",
                                 "api_key": ""})
    payload = {
        "subject_template": "Hello {recipient_name}",
        "body_template": "Dear {first_name},\n\nOptional invitation.\n\n"
                          "Reply unsubscribe to be removed.",
        "followup_subject": "Re: {subject}",
        "followup_body": "Dear {first_name},\n\nFollowing up.\n\n"
                         "Reply unsubscribe to be removed.",
        "instruction": "warmer",
    }
    response = client.post("/api/templates/improve", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["subject_template"] == "Warmer: Hello {recipient_name}"
    # {recipient_name} is not one of the tags values_for fills — say so, don't hide it.
    assert "{recipient_name}" in data["warnings"]
    assert data["body_template"] == payload["body_template"]
