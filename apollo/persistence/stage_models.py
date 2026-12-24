"""ORM models for the Apollo stage tables (migration 20261223120000).

New data only: nothing here adds a column, relationship or backref to an
existing model, so backend code runs against a database without these tables.

``StageAttempt`` objects are read-only in handlers. Write with a Core
``update(StageAttempt)`` judged by ``rowcount``; assigning to an attribute makes
the session emit a second, unguarded UPDATE.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    TIMESTAMP,
    BigInteger,
    Column,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from apollo.persistence.models import _JSONType
from database.models import Base

# None must be stored as SQL NULL: JSON null fails the report CHECK.
_NullableJSONType = JSONB(none_as_null=True).with_variant(JSON(none_as_null=True), "sqlite")


def _now() -> datetime:
    return datetime.now(UTC)


class StageAttempt(Base):
    __tablename__ = "stage_attempts"
    __table_args__ = {"schema": "app"}

    attempt_id = Column(
        BigInteger().with_variant(Integer(), "sqlite"),
        ForeignKey("app.problem_attempts.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    course_id = Column(BigInteger, ForeignKey("app.courses.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=False), nullable=False)
    problem_id = Column(
        BigInteger, ForeignKey("app.problems.id", ondelete="RESTRICT"), nullable=False
    )
    stage = Column(SmallInteger, nullable=False)
    started_stage = Column(SmallInteger, nullable=False)
    opened_at = Column(TIMESTAMP(timezone=True), nullable=True)
    practice_state = Column(_JSONType, nullable=False, default=dict, server_default=text("'{}'"))
    practice_rev = Column(Integer, nullable=False, default=0, server_default=text("0"))
    turn_claimed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    practice_completed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    xp_awarded = Column(Integer, nullable=True)
    report = Column(_NullableJSONType, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now, onupdate=_now)


class ProblemStepScript(Base):
    __tablename__ = "problem_step_scripts"
    __table_args__ = {"schema": "internal"}

    problem_id = Column(
        BigInteger().with_variant(Integer(), "sqlite"),
        ForeignKey("app.problems.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    course_id = Column(BigInteger, ForeignKey("app.courses.id", ondelete="CASCADE"), nullable=False)
    status = Column(Text, nullable=False)
    unusable_reason = Column(Text, nullable=True)
    script = Column(_JSONType, nullable=False, default=dict, server_default=text("'{}'"))
    script_sha = Column(Text, nullable=False)
    solution_fingerprint = Column(Text, nullable=False)
    model = Column(Text, nullable=True)
    reasoning_effort = Column(Text, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now, onupdate=_now)


class ProblemAuthoringJob(Base):
    __tablename__ = "problem_authoring_jobs"

    id = Column(
        BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True
    )
    course_id = Column(BigInteger, ForeignKey("app.courses.id", ondelete="CASCADE"), nullable=False)
    concept_id = Column(
        BigInteger, ForeignKey("app.concepts.id", ondelete="CASCADE"), nullable=False
    )
    difficulty = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    problem_id = Column(BigInteger, ForeignKey("app.problems.id", ondelete="CASCADE"))
    slot = Column(SmallInteger, nullable=False, default=0, server_default=text("0"))
    state = Column(Text, nullable=False, default="queued", server_default=text("'queued'"))
    lease_owner = Column(Text, nullable=True)
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    next_attempt_at = Column(TIMESTAMP(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    discard_check = Column(Text, nullable=True)
    discard_reason = Column(Text, nullable=True)
    result_problem_id = Column(BigInteger, ForeignKey("app.problems.id", ondelete="SET NULL"))
    model = Column(Text, nullable=True)
    llm_calls = Column(Integer, nullable=False, default=0, server_default=text("0"))
    llm_tokens_in = Column(BigInteger, nullable=False, default=0, server_default=text("0"))
    llm_tokens_out = Column(BigInteger, nullable=False, default=0, server_default=text("0"))
    llm_cost_usd = Column(Numeric(12, 6), nullable=False, default=0, server_default=text("0"))
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, default=_now, onupdate=_now)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "problem_authoring_jobs__open_slot__uidx",
            "course_id",
            "concept_id",
            "difficulty",
            "kind",
            text("(COALESCE(problem_id, 0))"),
            "slot",
            unique=True,
            postgresql_where=text("state IN ('queued', 'processing')"),
            sqlite_where=text("state IN ('queued', 'processing')"),
        ),
        {"schema": "internal"},
    )
