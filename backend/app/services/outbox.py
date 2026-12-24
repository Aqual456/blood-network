"""Transactional outbox. `emit` runs INSIDE the business transaction: the event exists if and
only if the state change committed. Publishing happens later, in the worker."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import Ctx

TOPICS = {
    "RequestCreated": "blood.requests",
    "RequestUnmet": "blood.requests",
    "RequestCancelled": "blood.requests",
    "RequestNeedsReview": "blood.requests",
    "UnitsReserved": "blood.reservations",
    "ReservationConfirmed": "blood.reservations",
    "ReservationCancelled": "blood.reservations",
    "ReservationExpired": "blood.reservations",
    "ReservationReceived": "blood.reservations",
    "ReservationDispatched": "blood.dispatched",
    "UnitsRegistered": "blood.inventory.updated",
    "UnitDiscarded": "blood.inventory.updated",
    "BankAvailabilityChanged": "blood.inventory.updated",
    "UnitsExpired": "blood.expired",
    "EmergencyBroadcast": "donor.notifications",
    "AccountDecided": "blood.audit.events",
    "SimulationStarted": "blood.audit.events",
    "SimulationFinished": "blood.audit.events",
}


class Envelope(BaseModel):
    """Schema version 1 of every message on the bus."""

    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    event_type: str
    timestamp: datetime
    entity_id: UUID
    correlation_id: str = Field(min_length=1)
    schema_version: int = Field(ge=1, le=1)
    payload: dict[str, Any]


async def emit(conn: AsyncConnection, ctx: Ctx, event_type: str, entity_id: UUID, key: UUID, payload: dict) -> None:
    """`key` picks the Kafka partition. Per-key order holds within ONE topic only, so consumers
    must not assume order between, say, blood.reservations and blood.dispatched."""
    await conn.execute(
        text(
            "INSERT INTO bn.outbox_event (topic,event_type,entity_id,partition_key,correlation_id,payload)"
            " VALUES (:t,:e,:id,:k,:c,CAST(:p AS jsonb))"
        ),
        {"t": TOPICS[event_type], "e": event_type, "id": entity_id, "k": str(key), "c": ctx.correlation_id or "none", "p": json.dumps(payload, default=str)},
    )
