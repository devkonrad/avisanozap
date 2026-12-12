from datetime import datetime, time
from ninja import Schema
from pydantic import field_validator
from uuid import UUID
from decimal import Decimal

class ProfessionalProfileSchema(Schema):
    id: UUID
    slug: str
    whatsapp_number: str
    whatsapp_session_status: str

class ServiceSchema(Schema):
    id: UUID
    name: str
    duration_minutes: int
    price: Decimal
    is_active: bool

class ServiceCreateSchema(Schema):
    name: str
    duration_minutes: int = 30
    price: Decimal = 0.00

class AppointmentCreateSchema(Schema):
    professional_id: UUID
    service_id: UUID
    client_name: str
    client_whatsapp: str
    start_datetime: datetime

    @field_validator("start_datetime", mode="before")
    @classmethod
    def parse_brazilian_datetime(cls, value):
        """Aceita dd/mm/aaaa hh:mm (página pública) e ISO (formato antigo)."""
        if isinstance(value, str):
            text = value.strip()
            for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S"):
                try:
                    return datetime.strptime(text, fmt)
                except ValueError:
                    continue
        return value

class AppointmentSchema(Schema):
    id: UUID
    client_name: str
    client_whatsapp: str
    start_datetime: datetime
    end_datetime: datetime
    status: str
    created_at: datetime
