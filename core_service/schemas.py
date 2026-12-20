from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]{6,18}$")


def _normalise_email(value: str) -> str:
    value = value.strip().lower()
    if value.endswith("@erased.invalid"):
        raise ValueError("reserved email domain")
    if not EMAIL_RE.match(value) or len(value) > 254:
        raise ValueError("invalid email address")
    local, domain = value.split("@")
    if local.startswith(".") or local.endswith(".") or ".." in local:
        raise ValueError("invalid email address")
    for label in domain.split("."):
        if not (1 <= len(label) <= 63 and label.strip("-") == label and label.replace("-", "").isalnum()):
            raise ValueError("invalid email domain")
    return value


class RegisterIn(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=72)
    display_name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=20)

    _email = field_validator("email")(_normalise_email)

    @field_validator("password")
    @classmethod
    def _password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v

    @field_validator("display_name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("name is too short")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if not PHONE_RE.fullmatch(v) or not 10 <= sum(ch.isdigit() for ch in v) <= 15:
            raise ValueError("invalid phone number")
        return v


class CredentialsIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class FindIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=254)  # email address or phone number
    method: str | None = Field(default=None, max_length=20)  # set when this lookup completes a sign-in


class PasswordSetIn(BaseModel):
    password: str = Field(min_length=8, max_length=72)
    expected_fp: str = Field(min_length=8, max_length=64)

    @field_validator("password")
    @classmethod
    def _password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    email: str
    display_name: str
    phone: str | None
    status: str
    created_at: datetime
    badges: dict = Field(default_factory=dict)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    portal: str | None
    actor_id: str | None
    subject_id: str | None
    payload: dict
    created_at: datetime


def _required_text(max_len: int):
    return Field(min_length=2, max_length=max_len)


class _ProfileBase(BaseModel):
    address: str = _required_text(300)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    additional_info: str | None = Field(default=None, max_length=2000)

    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("additional_info")
    @classmethod
    def _empty_to_none(cls, v):
        return v or None


class RestaurantProfileIn(_ProfileBase):
    applicant_name: str = _required_text(120)
    restaurant_name: str = _required_text(120)
    licence_number: str = Field(min_length=2, max_length=60, pattern=r"[\p{L}\p{N}]")


class NgoProfileIn(_ProfileBase):
    ngo_name: str = _required_text(120)
    ngo_registration_id: str = Field(min_length=2, max_length=60, pattern=r"[\p{L}\p{N}]")
    representative_name: str = _required_text(120)


PROFILE_SCHEMAS = {"restaurant": RestaurantProfileIn, "ngo": NgoProfileIn}


class AvailabilityIn(BaseModel):
    available: bool


class ExpiryIn(BaseModel):
    expires_on: date | None = None
    no_expiry: bool = False
    reviewer_id: str | None = None


class ReviewIn(BaseModel):
    decision: str
    note: str | None = Field(default=None, max_length=2000)
    reviewer_id: str | None = Field(default=None, max_length=32)
