"""The public incident inbox requires an explicit browser session header."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from backend.config import is_public_demo
from backend.schemas.incidents import Decision, Incident, IncidentResult, Report
from backend.services.engine import RaahiService

router = APIRouter(prefix="/incidents")
MAX_BODY_BYTES = 2048


def documented_body(model, *, required: bool):
    """Describe the streamed body without letting FastAPI buffer it before the size check."""
    return {"requestBody": {
        "required": required,
        "description": f"JSON, up to {MAX_BODY_BYTES} bytes. Omit personal information.",
        "content": {"application/json": {"schema": model.model_json_schema()}},
    }}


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
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "Incident payload exceeds 2 KB.")
        body.extend(chunk)
    if not body and model is Decision:
        return Decision()
    try:
        return model.model_validate_json(body)
    except ValidationError as exc:
        if any(error["loc"] == ("description",) and error["type"] == "value_error"
               for error in exc.errors(include_input=False)):
            raise HTTPException(422, "Remove email addresses and phone numbers from the incident note.") from exc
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


@router.post("", openapi_extra=documented_body(Report, required=True))
def create_incident(report: Report = Depends(report_body), svc: RaahiService = Depends(service)) -> Incident:
    return run(svc, report=report)


@router.post("/{incident_id}/{action}", openapi_extra=documented_body(Decision, required=False))
def transition(incident_id: str, action: Literal["acknowledge", "dismiss", "propose-recovery"],
               decision: Decision = Depends(decision_body), svc: RaahiService = Depends(service)) -> IncidentResult:
    return run(svc, incident_id=incident_id, action=action, decision=decision)
