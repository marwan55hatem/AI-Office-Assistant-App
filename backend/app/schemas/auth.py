"""Request and response bodies.

Request models forbid unknown fields, so a client cannot slip in ``company_id`` or
``role``: those come from the token only.
"""
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
#: at least 10 characters for new passwords (sign-in accepts any length, so older accounts keep working)
Password = Annotated[str, Field(min_length=10, max_length=128)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=16, pattern=r"^[A-Za-z0-9]+$")]


class Strict(BaseModel):
    """Base of request bodies: unknown fields are refused."""
    model_config = ConfigDict(extra="forbid")


class RegisterCompany(Strict):
    """Body to create a company and its first manager."""
    company_name: Name
    owner_name: Name
    email: EmailStr
    password: Password


class Login(Strict):
    """Body to sign in."""
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=128)]


class RefreshRequest(Strict):
    """Body to exchange a refresh token for new tokens."""
    refresh_token: Annotated[str, Field(min_length=20, max_length=2000)]


class Join(Strict):
    """Join a company with an invite token or the company's join code."""
    full_name: Name
    email: EmailStr
    password: Password
    invite_token: Annotated[str, Field(min_length=20, max_length=200)] | None = None
    company_code: Code | None = None

    @model_validator(mode="after")
    def _one_way_to_join(self):
        """Exactly one of invite token and company code must be given."""
        if bool(self.invite_token) == bool(self.company_code):
            raise ValueError("give either invite_token or company_code")
        return self


class TokenPair(BaseModel):
    """The access token and the refresh token returned after sign-in."""
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserOut(BaseModel):
    """A user as the API returns it (never the password)."""
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    status: str
    created_at: datetime
    last_login_at: datetime | None = None
    email_notifications: bool = True
    language: str = "en"


class CompanyOut(BaseModel):
    """A company as the API returns it."""
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    join_code: str | None = None


class MeOut(BaseModel):
    """The signed-in user together with the company."""
    user: UserOut
    company: CompanyOut


class JoinResult(BaseModel):
    """Answer to joining: the account waits for a manager's approval."""
    status: Literal["pending"] = "pending"
    message: str = "Your account was created and is waiting for a manager's approval."


class InviteCreate(Strict):
    """Body to create an invite link, optionally tied to an e-mail."""
    email: EmailStr | None = None


class InviteOut(BaseModel):
    """An invite as the API returns it."""
    id: uuid.UUID
    email: str | None
    expires_at: datetime
    #: shown once, when the invite is created; only its hash is stored
    token: str | None = None


class UserStatusChange(Strict):
    """Body for a manager to activate or disable a user."""
    status: Literal["active", "disabled"]


class ProfileUpdate(Strict):
    """Body to change the display name."""
    full_name: Name


class PreferencesUpdate(Strict):
    #: optional e-mails (meetings); urgent-task e-mails are always sent
    """Body to change the e-mail preferences."""
    email_notifications: bool | None = None
    language: Literal["en", "ar"] | None = None


class PasswordForgot(Strict):
    """Body to ask for a password-reset e-mail."""
    email: EmailStr


class PasswordReset(Strict):
    """Body to set a new password with a reset token."""
    token: Annotated[str, Field(min_length=20, max_length=200)]
    new_password: Password


class PasswordChange(Strict):
    """Body to change the password while signed in."""
    current_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: Password
