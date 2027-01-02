"""The public incident inbox requires an explicit browser session header."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from backend.config import is_public_demo
from backend.schemas.incidents import Decision, Incident, IncidentResult, Report
from backend.services.engine import RaahiService

router = APIRouter(prefix="/incidents")


def service(request: Request):
    if not is_public_demo():
        return request.app.state.raahi_service
    session = request.headers.get("X-Raahi-Session")
    if not session:
        raise HTTPException(400, "A public demo session is required.")
    return request.app.state.demo_sessions.get(session)


async def read_body(request: Request, model):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            raise HTTPException(413, "Incident payload exceeds 2 KB.")
        body.extend(chunk)
    if not body and model is Decision:
        return Decision()
    try:
        return model.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid incident fields. Check category, order, reason and local times.") from exc


async def report_body(request: Request):
    return await read_body(request, Report)


async def decision_body(request: Request):
    return await read_body(request, Decision)


def run(svc, **kwargs):
    try:
        return svc.incident_request(**kwargs)
    except (KeyError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("")
def list_incidents(svc: RaahiService = Depends(service)) -> list[Incident]:
    return run(svc)


@router.get("/{incident_id}")
def incident_details(incident_id: str, svc: RaahiService = Depends(service)) -> Incident:
    return run(svc, incident_id=incident_id)


@router.post("")
def create_incident(report: Report = Depends(report_body), svc: RaahiService = Depends(service)) -> Incident:
    return run(svc, report=report)


@router.post("/{incident_id}/{action}")
def transition(incident_id: str, action: Literal["acknowledge", "dismiss", "propose-recovery"],
               decision: Decision = Depends(decision_body), svc: RaahiService = Depends(service)) -> IncidentResult:
    return run(svc, incident_id=incident_id, action=action, decision=decision)
