import re
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[^\s\x00-\x1f]+$")]
Clock = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Reason = Literal[
    "Customer not available", "Phone unreachable / no response", "COD cash unavailable",
    "Gate / security entry denied", "Customer requested later slot", "Incomplete or unclear address",
]


class IncidentDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    batch_id: Identifier
    simulation_id: Identifier
    rider_id: Identifier
    category: Literal["vehicle_breakdown", "customer_unavailable", "road_closure", "failed_delivery"]
    order_id: Identifier | None = None
    from_loc: Identifier | None = None
    to_loc: Identifier | None = None
    failure_reason: Reason | None = None
    new_start_ist: Clock | None = None
    new_end_ist: Clock | None = None
    description: str = Field(default="", max_length=160, pattern=r"^[^\x00-\x1f]*$")

    @model_validator(mode="after")
    def check_fields(self):
        supplied = {name for name in ("order_id", "from_loc", "to_loc", "failure_reason",
                                      "new_start_ist", "new_end_ist") if getattr(self, name) is not None}
        expected = {
            "vehicle_breakdown": set(),
            "road_closure": {"from_loc", "to_loc"},
            "failed_delivery": {"order_id", "failure_reason"},
            "customer_unavailable": {"order_id"},
        }[self.category]
        if self.category == "customer_unavailable" and self.new_start_ist:
            expected.update(("new_start_ist", "new_end_ist"))
        if supplied != expected:
            raise ValueError("Provide only the fields required for this incident, including both window times if known.")
        return self


class Report(IncidentDetails):
    idempotency_key: Annotated[str, StringConstraints(min_length=8, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]

    @field_validator("description")
    @classmethod
    def reject_contact_details(cls, value: str) -> str:
        # Check only new submissions so older stored history remains readable.
        note = unicodedata.normalize("NFKC", value)
        if "@" in note or re.search(r"\d(?:[\s().+\-/]*\d){6}", note):
            raise ValueError("Remove email addresses and phone numbers from the incident note.")
        return value


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: bool = False
    new_start_ist: Clock | None = None
    new_end_ist: Clock | None = None


class History(BaseModel):
    at: str
    message: str


class Incident(IncidentDetails):
    incident_id: str
    source: Literal["simulated_rider"] = "simulated_rider"
    priority: Literal["critical", "high", "medium"]
    status: Literal["reported", "acknowledged", "proposal_pending", "recovery_accepted",
                    "recovery_rejected", "dismissed", "expired"]
    created_at: str
    proposal_id: str | None = None
    affected: list[str]
    exceptions: list[str] = Field(default_factory=list)
    current_exceptions: list[str] = Field(default_factory=list)
    history: list[History]


class IncidentResult(BaseModel):
    incident: Incident
    simulation: dict | None = None
