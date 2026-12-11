"""
A scan JSON posted to `/v1/scans` starts a Run in a new Session that ends with a checkpoint; a scan of another version is refused and leaves no Session.

Runs over the fake worker against a real Postgres, skipped as in `test_service_postgres.py`.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from service import db
from service.app import app
from service.blobs_api import ROOT_VARIABLE
from test_service_postgres import _admin_url, conn, database_url, repo  # noqa: F401
from test_service_runs import AUTH, FAKE, TOKEN, final

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scans", "tykha-2026-12-11.json")


@pytest.fixture
def api(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv(db.URL_VARIABLE, database_url)
    monkeypatch.setenv("DAEDALUS_WORKER_ARGV", json.dumps(FAKE))
    monkeypatch.setenv("DAEDALUS_TOKEN", TOKEN)
    monkeypatch.setenv(ROOT_VARIABLE, str(tmp_path))
    with TestClient(app, headers=AUTH) as client:
        yield client


def test_a_scan_starts_a_run_in_a_new_session_that_ends_with_a_checkpoint(api):
    posted = api.post("/v1/scans", content=open(PATH, "rb").read())
    assert posted.status_code == 202
    run = final(api, posted.json()["id"])
    assert run["state"] == "completed"
    assert api.get("/v1/runs/%s/checkpoint" % run["id"]).status_code == 200
    assert api.get("/v1/runs/%s/report" % run["id"]).json() == {"low_confidence": []}
    assert len(api.get("/v1/sessions").json()["data"]) == 1


@pytest.mark.parametrize("body", [json.dumps({"version": 99}), json.dumps({}), "not json"])
def test_a_scan_of_another_version_is_refused_and_creates_no_session(api, body):
    refused = api.post("/v1/scans", content=body)
    assert refused.status_code in (400, 422) and refused.headers["content-type"] == "application/problem+json"
    assert api.get("/v1/sessions").json()["data"] == []


def test_a_scan_json_attached_to_a_run_goes_to_the_worker_as_any_attachment(api, database_url):
    blob = api.post("/v1/blobs", params={"name": "scan.json"}, content=open(PATH, "rb").read()).json()
    posted = api.post("/v1/runs", json={"prompt": "attachments", "attachments": [blob["id"]]})
    run = final(api, posted.json()["id"])
    with db.connect(database_url) as conn:
        kinds = [row[0] for row in conn.execute("SELECT type FROM events WHERE run_id = %s", (run["id"],))]
    assert "received" in kinds and "scanned" not in kinds


def test_the_list_shows_a_completed_scan_with_its_date_and_room_names_and_nothing_else(api):
    blob = api.post("/v1/blobs", params={"name": "scan.json"}, content=open(PATH, "rb").read()).json()
    final(api, api.post("/v1/runs", json={"prompt": "attachments", "attachments": [blob["id"]]}).json()["id"])
    run = final(api, api.post("/v1/scans", content=open(PATH, "rb").read()).json()["id"])
    listed = api.get("/v1/scans").json()["data"]
    assert [scan["id"] for scan in listed] == [run["id"]]
    assert listed[0]["created_at"] == run["created_at"]
    assert listed[0]["rooms"] == ["bedroom", "livingRoom", "kitchen", "bathroom"]
