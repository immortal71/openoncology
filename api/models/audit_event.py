from datetime import datetime, UTC

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class AuditEvent(Base):
    """One row per request to a route that handles patient data.

    The middleware used to write these to the process log only. On a free host
    that log is short-lived and anyone with dashboard access can lose it, so
    "who opened this case" could not be answered a week later. Rows here are
    signed with a key derived from SECRET_KEY, so an edited row fails
    verification; a deleted row does not, which is the limit of signing rows
    one at a time.

    `subject` is the identity the auth dependency verified. `claimed_subject`
    is what the bearer token said before verification, kept so a forged or
    expired token still leaves a trace without being mistaken for a real user.
    """

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, index=True,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    claimed_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
