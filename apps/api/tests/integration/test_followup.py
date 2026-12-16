"""Follow-up agent: timelines, memory recall, briefings with and without memory.

These tests use the local fallback memory (no Hindsight server, no LLM key), so they run
offline. The Hindsight adapter itself is tested against a fake client in the unit tests.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core.config import Settings
from apps.api.app.main import create_app

BASE = "/api/v1/followup"


@pytest.fixture
def followup_client(trained_models, tmp_path):
    settings = Settings(followup_dir=tmp_path, hindsight_url=None, llm_api_key=None)
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def seeded(followup_client):
    response = followup_client.post(f"{BASE}/demo/seed", json={"reflect": True})
    assert response.status_code == 200, response.text
    return followup_client


def test_status_reports_fallback_memory(followup_client):
    body = followup_client.get(f"{BASE}/status").json()
    assert body["memory"]["backend"] == "local"
    assert "HINDSIGHT_URL" in body["memory"]["detail"]
    assert body["llm"]["configured"] is False


def test_seed_builds_timelines_in_date_order(seeded):
    patients = seeded.get(f"{BASE}/patients").json()["patients"]
    assert {p["id"] for p in patients} == {"P-1001", "P-1002", "P-1003", "P-1004", "P-1005"}
    ravi = seeded.get(f"{BASE}/patients/P-1001").json()
    dates = [v["date"] for v in ravi["visits"]]
    assert dates == sorted(dates) and len(dates) == 4
    # Changes between visits are computed from the stored measurements.
    june = ravi["visits"][1]
    assert any(c["feature"] == "LDL" and c["previous"] == 142 and c["current"] == 158 for c in june["changes"])
    assert ravi["outcomes"][0]["comparison"]["LAD"]["found"] is True


def test_briefing_without_memory_knows_only_today(seeded):
    body = seeded.post(f"{BASE}/patients/P-1001/briefing", json={"use_memory": False}).json()
    assert body["mode"] == "no_memory"
    assert body["memories"] == [] and body["trend"] == []
    assert "No earlier visits are known" in body["text"]


def test_briefing_with_memory_recalls_history_and_cites_it(seeded):
    body = seeded.post(f"{BASE}/patients/P-1001/briefing", json={"use_memory": True}).json()
    assert body["mode"] == "memory"
    patient_memories = [m for m in body["memories"] if m["scope"] == "patient"]
    assert patient_memories, "the agent should recall this patient's history"
    assert all("patient:P-1001" in m["tags"] for m in patient_memories)
    # Clinic-level memories never leak this patient's own records and come from other outcomes.
    assert all("patient:P-1001" not in m["tags"] for m in body["memories"] if m["scope"] == "clinic")
    assert body["trend"] and body["trend"][0]["previous_date"] == "2026-09-18"
    cited = set(re.findall(r"\[([MC]\d+)\]", body["text"]))
    assert cited, "the briefing should cite recalled memories"
    assert cited <= {m["ref"] for m in body["memories"]}, "every citation must point at a recalled memory"
    assert body["llm"]["used"] is False and body["memory_backend"] == "local"


def test_new_patient_benefits_from_clinic_outcomes(seeded):
    body = seeded.post(f"{BASE}/patients/P-1005/briefing", json={"use_memory": True}).json()
    assert body["trend"] == []
    assert any(m["scope"] == "clinic" for m in body["memories"])
    assert body["track_record_notes"]


def test_track_record_counts_every_outcome(seeded):
    record = seeded.get(f"{BASE}/track-record").json()
    assert record["outcomes_recorded"] == 4
    for vessel, counts in record["per_vessel"].items():
        assert sum(counts.values()) == 4, vessel
    assert record["lessons"], "seeding reflects once and stores the lesson"


def test_events_are_validated(followup_client):
    created = followup_client.post(f"{BASE}/patients", json={"name": "Test Person", "summary": "synthetic"})
    assert created.status_code == 201
    pid = created.json()["id"]
    bad_date = followup_client.post(f"{BASE}/patients/{pid}/decisions", json={"date": "12/01/2026", "text": "x"})
    assert bad_date.status_code == 422
    bad_features = followup_client.post(f"{BASE}/patients/{pid}/visits", json={"date": "2026-01-01", "features": {"Age": 50}})
    assert bad_features.status_code == 422
    no_visit = followup_client.post(
        f"{BASE}/patients/{pid}/outcomes",
        json={"date": "2026-01-01", "findings": {"LAD": True, "LCX": False, "RCA": False}},
    )
    assert no_visit.status_code == 422
    no_briefing = followup_client.post(f"{BASE}/patients/{pid}/briefing", json={})
    assert no_briefing.status_code == 422


def test_unknown_patient_is_404(followup_client):
    response = followup_client.get(f"{BASE}/patients/P-NOPE")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PATIENT_NOT_FOUND"


def test_target_columns_cannot_be_visit_inputs(seeded, patient):
    leaked = {**patient, "LAD": "Stenotic"}
    response = seeded.post(f"{BASE}/patients/P-1005/visits", json={"date": "2026-12-16", "features": leaked})
    assert response.status_code == 422
