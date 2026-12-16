"""Follow-up agent endpoints: patient timelines, Hindsight memory and briefings."""

from __future__ import annotations

from fastapi import APIRouter, Request

from apps.api.app.schemas.followup import (
    BriefingRequest,
    NewDecision,
    NewOutcome,
    NewPatient,
    NewVisit,
    ReflectRequest,
    SeedRequest,
)
from apps.api.app.services import llm_service
from apps.api.app.services.followup_service import FollowupAgent

router = APIRouter(prefix="/followup", tags=["follow-up agent"])


def _agent(request: Request) -> FollowupAgent:
    return request.app.state.followup


@router.get("/status")
def status(request: Request):
    """Which memory backend and LLM the agent is using."""
    agent = _agent(request)
    settings = request.app.state.settings
    return {
        "memory": agent.memory.status(),
        "llm": {"configured": llm_service.configured(settings), "model": settings.llm_model,
                "base_url": settings.llm_base_url},
    }


@router.get("/patients")
def list_patients(request: Request):
    return {"patients": _agent(request).list_patients()}


@router.post("/patients", status_code=201)
def create_patient(body: NewPatient, request: Request):
    return _agent(request).create_patient(body.name, body.summary)


@router.get("/patients/{patient_id}")
def get_patient(patient_id: str, request: Request):
    return _agent(request).patient_view(patient_id)


@router.post("/patients/{patient_id}/visits")
def add_visit(patient_id: str, body: NewVisit, request: Request):
    """Run the models on this visit, add it to the timeline and retain it in memory."""
    return _agent(request).add_visit(patient_id, body.date, body.features, body.note)


@router.post("/patients/{patient_id}/decisions")
def add_decision(patient_id: str, body: NewDecision, request: Request):
    return _agent(request).add_decision(patient_id, body.date, body.text)


@router.post("/patients/{patient_id}/outcomes")
def add_outcome(patient_id: str, body: NewOutcome, request: Request):
    """Record angiography findings; they are compared with the model's last prediction and retained."""
    return _agent(request).add_outcome(patient_id, body.date, body.findings.model_dump(), body.note)


@router.post("/patients/{patient_id}/briefing")
def briefing(patient_id: str, body: BriefingRequest, request: Request):
    """Pre-visit briefing for the latest visit, with or without recalling memory."""
    return _agent(request).briefing(patient_id, use_memory=body.use_memory, question=body.question)


@router.get("/track-record")
def track_record(request: Request):
    """How the model's vessel warnings fared against angiography across the clinic."""
    return _agent(request).track_record()


@router.post("/reflect")
def reflect(body: ReflectRequest, request: Request):
    """Ask the memory to reflect over all outcomes; the lesson is retained for future briefings."""
    return _agent(request).reflect(body.question)


@router.post("/demo/seed")
def seed(body: SeedRequest, request: Request):
    """Replace all follow-up data and memories with the synthetic demo histories."""
    return _agent(request).seed_demo(reflect=body.reflect)
