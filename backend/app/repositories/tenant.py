"""Concrete repositories, one per table. All inherit the company filter from the base."""
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, text, update
from sqlalchemy.orm import Session

from app.db import models
from app.repositories.base import TenantRepository


class UserRepository(TenantRepository[models.User]):
    """Users of the company; every query is limited to the company of the request."""
    model = models.User

    def by_email(self, email: str) -> models.User | None:
        """Find a user of this company by e-mail, ignoring upper and lower case."""
        return self.session.scalars(self.query().where(func.lower(models.User.email) == email.lower())).first()


class RefreshTokenRepository(TenantRepository[models.RefreshToken]):
    """Refresh tokens: the long-lived tokens that keep a desktop client signed in."""
    model = models.RefreshToken

    def revoke_all_for_user(self, user_id: uuid.UUID) -> None:
        """Revoke every refresh token of a user (after a password change or when the account is disabled)."""
        self.session.execute(
            update(models.RefreshToken)
            .where(models.RefreshToken.company_id == self.company_id,
                   models.RefreshToken.user_id == user_id,
                   models.RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC)))


class InviteRepository(TenantRepository[models.Invite]):
    """Invite links a manager created for new employees."""
    model = models.Invite


class SessionRepository(TenantRepository[models.WorkSession]):
    """Work sessions: one row per time the employee started the detector."""
    model = models.WorkSession


class EventRepository(TenantRepository[models.Event]):
    """Session events (focus, distraction, away, ...)."""
    model = models.Event


class TaskRepository(TenantRepository[models.Task]):
    """Tasks, both assigned by a manager and added by the employee."""
    model = models.Task


class CalendarEventRepository(TenantRepository[models.CalendarEvent]):
    """Calendar events."""
    model = models.CalendarEvent


class DocumentRepository(TenantRepository[models.Document]):
    """Knowledge documents that AI Chat reads."""
    model = models.Document


class MeetingRequestRepository(TenantRepository[models.MeetingRequest]):
    """Meeting requests from employees to managers."""
    model = models.MeetingRequest


class MessageRepository(TenantRepository[models.Message]):
    """Chat messages between a manager and an employee."""
    model = models.Message


class NotificationRepository(TenantRepository[models.Notification]):
    """In-app notifications."""
    model = models.Notification


class EmailLogRepository(TenantRepository[models.EmailLog]):
    """Record of e-mails that were sent or failed, so none is sent twice."""
    model = models.EmailLog


class CompanyRepository:
    """The company row itself (not a tenant table: it *is* the tenant)."""

    def __init__(self, session: Session, company_id: uuid.UUID):
        """Bind the repository to one database session and one company."""
        self.session = session
        self.company_id = company_id

    def get(self) -> models.Company | None:
        """The company row of this request."""
        return self.session.get(models.Company, self.company_id)


# -- lookups that must work before the company is known (login, join) ----------
# They call SECURITY DEFINER functions created by the migration, which return only
# the few columns needed; the app role has no other way to read across companies.

def find_login(session: Session, email: str):
    """Look up a user by e-mail for sign-in; works before the company is known (runs a SECURITY DEFINER
    function).
    """
    return session.execute(text("SELECT * FROM auth_find_user(:email)"), {"email": email}).first()


def find_company_by_code(session: Session, code: str) -> uuid.UUID | None:
    """The id of the company that owns a join code, or None."""
    return session.execute(text("SELECT auth_company_by_code(:code)"), {"code": code}).scalar()


def find_invite(session: Session, token_hash: str):
    """Look up an invite by the hash of its token."""
    return session.execute(text("SELECT * FROM auth_find_invite(:h)"), {"h": token_hash}).first()


def find_password_reset(session: Session, token_hash: str):
    """Look up a password reset by the hash of its token."""
    return session.execute(text("SELECT * FROM auth_find_password_reset(:h)"), {"h": token_hash}).first()


def email_taken(session: Session, email: str) -> bool:
    """True when the e-mail already has an account in any company."""
    return bool(session.execute(text("SELECT auth_email_taken(:email)"), {"email": email}).scalar())


class PasswordResetRepository(TenantRepository[models.PasswordReset]):
    """Password reset requests."""
    model = models.PasswordReset


class SessionAppRepository(TenantRepository[models.SessionApp]):
    """Time per application inside a work session."""
    model = models.SessionApp


class AIChatRepository(TenantRepository[models.AIChat]):
    """AI Chat conversations."""
    model = models.AIChat


class AIMessageRepository(TenantRepository[models.AIMessage]):
    """Messages inside AI Chat conversations."""
    model = models.AIMessage
