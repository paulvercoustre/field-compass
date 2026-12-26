"""
SQLAlchemy ORM models for database tables.
These models map to the PostgreSQL schema defined in schema.sql.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    """ORM model for users table."""

    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    username: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    # Null for an account that only signs in with Google or Microsoft
    # (user_identities) and has not set a password.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Kobo API credentials (encrypted at rest)
    kobo_api_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    kobo_api_url: Mapped[str | None] = mapped_column(
        String(500), default="https://kf.kobotoolbox.org/api/v2"
    )
    # Account status
    is_active: Mapped[bool | None] = mapped_column(Boolean, default=True)
    is_admin: Mapped[bool | None] = mapped_column(Boolean, default=False)
    # Timestamps
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Last authenticated request; moves at most once a day (services/app_events.py)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # How the app behaves for this user (services/auth.py UserPreferences); null = defaults
    preferences: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    # When the user accepted the terms of service and the data processing
    # agreement at sign-up, and which version (services/auth.py TERMS_VERSION).
    # Null for accounts created before the terms existed.
    terms_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terms_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # When the user showed they read mail at their address: a confirmation
    # link, a password reset or an invitation sent there. Only a confirmed
    # address is given a survey directly; any other gets an invitation.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Sign-ins from before this moment stop working: set when the password is
    # reset, so whoever knew the old one is signed out everywhere.
    sessions_valid_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    owned_surveys: Mapped[list["SurveyConfig"]] = relationship(
        "SurveyConfig", back_populates="owner", foreign_keys="SurveyConfig.user_id"
    )
    # Deleted with the user, as the table's ON DELETE CASCADE says. Without the
    # cascade the ORM blanks user_id, part of the primary key, and deleting an
    # account that had been given access to a survey failed.
    survey_access: Mapped[list["SurveyAccess"]] = relationship(
        "SurveyAccess",
        back_populates="user",
        foreign_keys="SurveyAccess.user_id",
        cascade="all, delete-orphan",
    )
    # The Google and Microsoft accounts it signs in with
    identities: Mapped[list["UserIdentity"]] = relationship(
        "UserIdentity", back_populates="user", cascade="all, delete-orphan"
    )


class SurveyConfig(Base):
    """ORM model for survey_configs table."""

    __tablename__ = "survey_configs"

    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Unique among its owner's surveys only: one account's names say nothing
    # about another's.
    survey_name: Mapped[str] = mapped_column(String(255), nullable=False)
    kobo_asset_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The Kobo server the project is on, as an API URL: the owner's when the
    # survey was made. Every pull, edit link and recording comes from here,
    # whoever asks (services/kobo_servers.py).
    kobo_api_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    config_data: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # User ownership (for multi-tenancy)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    # The survey owner's own AI provider; NULL uses the operator's key.
    ai_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_connections.connection_id", ondelete="SET NULL"),
        nullable=True,
    )
    # The owner's own ElevenLabs key for transcription; NULL uses the
    # operator's, within the included usage.
    transcription_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_connections.connection_id", ondelete="SET NULL"),
        nullable=True,
    )
    # The owner's own AI provider for translation (an OpenAI-compatible key,
    # chosen apart from AI review's); NULL uses the operator's, within the
    # included translations.
    translation_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_connections.connection_id", ondelete="SET NULL"),
        nullable=True,
    )

    owner: Mapped["User | None"] = relationship(
        "User", back_populates="owned_surveys", foreign_keys=[user_id]
    )
    shared_access: Mapped[list["SurveyAccess"]] = relationship(
        "SurveyAccess", back_populates="survey", cascade="all, delete-orphan"
    )
    validation_rules: Mapped[list["ValidationRule"]] = relationship(
        "ValidationRule", back_populates="survey_config", cascade="all, delete-orphan"
    )
    submissions: Mapped[list["SubmissionCurrent"]] = relationship(
        "SubmissionCurrent", back_populates="survey_config"
    )

    __table_args__ = (
        UniqueConstraint("user_id", "survey_name", name="survey_configs_user_name_key"),
    )


class ValidationRule(Base):
    """ORM model for validation_rules table."""

    __tablename__ = "validation_rules"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    rule_name: Mapped[str] = mapped_column(String(255), nullable=False)
    rule_data: Mapped[Any] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool | None] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    survey_config: Mapped["SurveyConfig"] = relationship(
        "SurveyConfig", back_populates="validation_rules"
    )

    __table_args__ = ({"comment": "High-frequency check validation rules for data quality"},)


class SubmissionCurrent(Base):
    """
    ORM model for submissions_current table.

    A submission is its survey's: the key is the survey and Kobo's ``_id``
    together. ``_id`` alone is a counter on one Kobo server, so another
    server, or another survey of the same Kobo project, has the same numbers,
    and a pull may only ever reach its own survey's rows.
    """

    __tablename__ = "submissions_current"

    _id: Mapped[int] = mapped_column(Integer, nullable=False)
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="RESTRICT"),
        nullable=False,
    )
    _uuid: Mapped[str] = mapped_column(String(255), nullable=False)
    _submission_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end: Mapped[datetime] = mapped_column(
        "end", DateTime(timezone=True), nullable=False
    )  # "end" is quoted because it's a PostgreSQL reserved word
    submission_data: Mapped[Any] = mapped_column(JSONB, nullable=False)
    is_edited: Mapped[bool | None] = mapped_column(
        Boolean, default=False
    )  # Temporary flag: submission needs validation due to recent edit
    has_edit_history: Mapped[bool | None] = mapped_column(
        Boolean, default=False
    )  # Permanent flag: submission was edited at least once
    data_quality_issues: Mapped[Any | None] = mapped_column(JSONB, default=[])
    qa_status: Mapped[str | None] = mapped_column(String(50), default="PENDING_APPROVAL")
    dk_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # Number of DK answers in eligible fields
    dk_eligible_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # Denominator used for DK percentage
    dk_percentage: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 2), nullable=True
    )  # DK percentage for the submission
    question_seconds: Mapped[Any | None] = mapped_column(
        JSONB, nullable=True
    )  # Seconds on each question, by answer key, from the audit log
    kobo_validation_status: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )  # Stores Kobo's _validation_status
    kobo_edit_url: Mapped[str | None] = mapped_column(
        String(500), nullable=True
    )  # URL to view/edit in Kobo
    reviewer_notes: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # Reviewer-provided notes for this submission
    # Validation tracking fields (for incremental validation)
    last_validated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )  # When validation checks were last run
    validation_rule_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # Hash of rule config used for validation
    # When a pull last found Kobo's copy changed (etl/data_merger.py), and
    # nothing else moves it: the checks run again once it is later than
    # last_validated_at. Not updated_at, which every write to the row moves,
    # the checks' own included.
    kobo_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    # LLM qualitative check tracking fields
    llm_check_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="skipped"
    )  # pending|running|success|failed|skipped
    llm_rules_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # Hash of qualitative rules/config used
    llm_input_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # Hash of normalized monitored field values
    llm_model_used: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )  # Model used for qualitative checks
    llm_job_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )  # Async job id for queue tracking
    llm_queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )  # Time job was enqueued
    llm_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )  # Time worker started processing
    llm_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )  # Time worker completed processing
    llm_last_error: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # Last worker/API error (if any)
    # The run (pull) that last queued this submission's AI review.
    llm_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    survey_config: Mapped["SurveyConfig"] = relationship(
        "SurveyConfig", back_populates="submissions"
    )
    history: Mapped[list["SubmissionHistory"]] = relationship(
        "SubmissionHistory", back_populates="submission", cascade="all, delete-orphan"
    )

    __table_args__ = (
        PrimaryKeyConstraint("survey_id", "_id", name="submissions_current_pkey"),
        UniqueConstraint("survey_id", "_uuid", name="submissions_current_survey_uuid_key"),
    )


class SubmissionHistory(Base):
    """ORM model for submissions_history table."""

    __tablename__ = "submissions_history"

    history_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kobo_id: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=datetime.utcnow
    )
    deprecated_uuid: Mapped[str] = mapped_column(String(255), nullable=False)
    data_delta: Mapped[Any] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    # Relationships
    submission: Mapped["SubmissionCurrent"] = relationship(
        "SubmissionCurrent", back_populates="history"
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["survey_id", "kobo_id"],
            ["submissions_current.survey_id", "submissions_current._id"],
            ondelete="CASCADE",
            name="submissions_history_submission_fkey",
        ),
        Index("idx_history_submission", "survey_id", "kobo_id"),
    )


class AIConnection(Base):
    """
    A user's own AI key: an OpenAI-compatible endpoint for AI review
    (``kind="review"``), or an ElevenLabs key for transcription
    (``kind="transcription"``).

    Owned by a user and attached to surveys they own. The key is encrypted
    at rest and never returned by the API (``api_key_hint`` is).
    """

    __tablename__ = "ai_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    # review: AI review and rule writing (OpenAI-compatible);
    # transcription: audio transcription (ElevenLabs).
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="review")
    # openai | azure | anthropic | openrouter | mistral | groq | self_hosted | custom | elevenlabs
    preset: Mapped[str] = mapped_column(String(32), nullable=False, default="custom")
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_encrypted: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # NULL for keyless self-hosted servers
    api_key_hint: Mapped[str | None] = mapped_column(
        String(8), nullable=True
    )  # last 4 characters, for display
    check_model: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_model: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )  # falls back to check_model
    capabilities: Mapped[Any | None] = mapped_column(
        JSONB, nullable=True
    )  # learned request profile
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="untested"
    )  # untested | ok | failing
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # "<category>: <message>"
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )


class AIUsage(Base):
    """
    One AI call: what it was for, which model, how many tokens, how it ended.

    The free allowance counts these, and the usage view reads them. No prompt
    or reply text is stored.
    """

    __tablename__ = "ai_usage"

    usage_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # NULL: a form tested before it is a survey (routers/form_test.py)
    survey_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=True,
    )
    # qualitative_check | rule_generation | rule_suggestion | pretest
    feature: Mapped[str] = mapped_column(String(32), nullable=False)
    submission_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # qualitative checks only
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # as reported by the provider
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)  # "ok" or an AIError category
    connection_id: Mapped[uuid.UUID | None] = mapped_column(  # NULL: the operator's key
        UUID(as_uuid=True),
        ForeignKey("ai_connections.connection_id", ondelete="SET NULL"),
        nullable=True,
    )
    # Who asked, for user-triggered calls (rule writing); NULL for background checks.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    # The account the call counts against: the survey's owner when it was made.
    # Recorded, not derived later, because a survey can change hands.
    billed_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    cached_input_tokens: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # part of input, billed lower
    reasoning_tokens: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )  # part of output, billed as output
    # List-price cost when the call was made, in millionths of a dollar; NULL
    # when the model is not in the price table.
    cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Transcription only: seconds of audio. Reserved before the call (outcome
    # "reserved") so concurrent transcriptions cannot overshoot the allowance.
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )


class SurveyAccess(Base):
    """ORM model for survey_access table - manages shared access to surveys."""

    __tablename__ = "survey_access"

    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True
    )
    permission_level: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # 'editor' or 'viewer'
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    granted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    # Relationships
    survey: Mapped["SurveyConfig"] = relationship("SurveyConfig", back_populates="shared_access")
    user: Mapped["User"] = relationship(
        "User", back_populates="survey_access", foreign_keys=[user_id]
    )
    granter: Mapped["User | None"] = relationship("User", foreign_keys=[granted_by])


class EmailToken(Base):
    """
    A link sent by email to confirm an address or reset a password
    (services/email_tokens.py). Only a hash of the token is kept, so a copy of
    the table opens no account.
    """

    __tablename__ = "email_tokens"

    token_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)  # verify_email, reset_password
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # The address it was sent to
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("idx_email_tokens_user_purpose", "user_id", "purpose"),)


class ApiToken(Base):
    """
    A credential an AI assistant connects with over MCP (mcp_server/): a
    personal access token the user creates in Account Settings, or an access
    or refresh token issued to a connector through OAuth. Only a hash of the
    token is kept; ``hint`` is its last four characters, to tell tokens apart.
    """

    __tablename__ = "api_tokens"

    token_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # pat, oauth_access, oauth_refresh
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    hint: Mapped[str] = mapped_column(String(8), nullable=False)
    # The OAuth client a token was issued to; none for a personal token.
    client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scopes: Mapped[str] = mapped_column(String(255), nullable=False, default="checks")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("idx_api_tokens_user", "user_id"),)


class OAuthClient(Base):
    """
    An app registered to connect over OAuth (RFC 7591 dynamic registration):
    a web connector such as Claude.ai or ChatGPT, before anyone approves it.
    ``client_info`` is the registration as the MCP SDK reads it back.
    """

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    client_info: Mapped[Any] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    # When a user last allowed it; a registration nobody allowed is deleted.
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OAuthCode(Base):
    """
    An authorization code: a user approved an app, which has a few minutes to
    swap the code for tokens, once, with the PKCE verifier. Stored hashed.
    """

    __tablename__ = "oauth_codes"

    code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    client_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uri_explicit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    code_challenge: Mapped[str] = mapped_column(String(255), nullable=False)
    scopes: Mapped[str] = mapped_column(String(255), nullable=False)
    resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserIdentity(Base):
    """
    A Google or Microsoft account someone signs in with (services/sign_in.py):
    the provider's stable ID for them, never their password.
    """

    __tablename__ = "user_identities"

    identity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # google, microsoft
    # The provider's ID for the person: Google's and Microsoft's "sub"
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    # The address the provider gave when it was linked
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="identities")

    __table_args__ = (
        UniqueConstraint("provider", "subject", name="uq_user_identities_provider_subject"),
        Index("idx_user_identities_user", "user_id"),
    )


class SurveyInvitation(Base):
    """
    A survey shared with an address that has no confirmed account yet
    (services/invitations.py). Accepting it, signed in with that address,
    gives the access; one invitation per survey and address.
    """

    __tablename__ = "survey_invitations"

    invitation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    permission_level: Mapped[str] = mapped_column(String(20), nullable=False)  # editor, viewer
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    # The last time it was emailed: sending again gives a new link.
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )

    survey: Mapped["SurveyConfig"] = relationship("SurveyConfig")
    inviter: Mapped["User | None"] = relationship("User", foreign_keys=[invited_by])

    __table_args__ = (
        UniqueConstraint("survey_id", "email", name="uq_survey_invitations_survey_email"),
        Index("idx_survey_invitations_email", "email"),
    )


# Run statuses. "queued" and "running" are the pull itself (one at a time per
# survey); "background" is the AI reviews, transcriptions and Kobo sends it
# started, which may overlap a later pull.
RUN_ACTIVE = ("queued", "running")
RUN_OPEN = ("queued", "running", "background")

# A work item (AI review, transcript, translation) not yet finished, and a send
# to Kobo not yet made. An AI review can also be waiting on its transcripts.
ITEM_OPEN = ("pending", "running")
AI_REVIEW_OPEN = (*ITEM_OPEN, "waiting")
KOBO_SEND_OPEN = ("pending",)


class Run(Base):
    """
    A pull, or a re-run, and the background work it started.

    Progress is counted from the items that point back at it
    (``submissions_current.llm_run_id``, ``audio_transcripts.run_id`` and
    ``kobo_run_id``), so it never drifts from what actually happened.
    """

    __tablename__ = "runs"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    # pull | ai_rerun | transcription_rerun | kobo_resend
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # Nobody, for an automatic update from Kobo (services/kobo_updates.py).
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    # Started by Field Compass on its schedule, with the survey owner's Kobo
    # key: notifies nobody, and runs less AI work than a pull someone asks for.
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # queued | running | background | finished | failed | stopped
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    # queued | fetching | checking | background | done
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    stats: Mapped[Any | None] = mapped_column(JSONB, nullable=True)  # the pull's counts
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # why a pull failed, in words
    task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stopped_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "idx_runs_one_active_per_survey",
            "survey_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
            sqlite_where=text("status IN ('queued', 'running')"),
        ),
    )


class UpdateSchedule(Base):
    """
    When Field Compass next updates a survey from Kobo by itself, and how the
    last tries went. One row per survey; see services/kobo_updates.py.
    """

    __tablename__ = "update_schedules"

    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # The owner's switch.
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # When the next look at Kobo is due. NULL: none planned until someone
    # refreshes (a survey nobody had touched in 30 days when this began).
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set while an update is handed to the worker: at most one at a time.
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The next update reads every submission, whatever Kobo's count says: the
    # checks or the project changed.
    pull_due: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # When Kobo was last read: a pull, or a look that found nothing new.
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When every submission was last read.
    pulled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When a pull last brought a new or edited submission.
    last_new_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What Kobo had then: how many submissions, and the newest one.
    kobo_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kobo_latest_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Automatic tries in a row that failed, and why the last one did.
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Why automatic updates stopped until someone acts, or NULL while they go on.
    stopped_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the stored submissions are checked again, without Kobo: a few
    # seconds after the last change to the checks or settings, so a burst of
    # saves is one re-check (services/rechecks.py). NULL: none is due.
    recheck_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Re-checks that failed in a row: each is tried again later, until too many
    # have. A save, or one that succeeds, starts the count again.
    recheck_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (Index("idx_update_schedules_next_at", "next_at"),)


class AudioTranscript(Base):
    """
    The transcript of one audio answer, and whether it was sent to Kobo.

    The recording is never stored here: the worker downloads it from Kobo,
    sends it to ElevenLabs and deletes it. See docs/specs/audio-transcription.md.
    """

    __tablename__ = "audio_transcripts"

    transcript_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    submission_id: Mapped[int] = mapped_column(Integer, nullable=False)  # Kobo _id
    question_path: Mapped[str] = mapped_column(
        String(255), nullable=False
    )  # e.g. interview/q_story
    attachment_uid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attachment_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # Kobo download_url
    attachment_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # a change re-transcribes
    # elevenlabs: transcribed here | kobo: Kobo's own transcript, read on pull
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="elevenlabs", server_default="elevenlabs"
    )
    # pending | running | success | failed | skipped | not_run_allowance | cancelled
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    skip_reason: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )  # missing_file | too_long | no_speech
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    segments: Mapped[Any | None] = mapped_column(
        JSONB, nullable=True
    )  # speaker turns, when diarised
    language_code: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )  # ISO 639-3, as detected
    language_probability: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # "<category>: <message>"
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    # Whose Kobo token downloads the recording: the user who started the run.
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # not_sent | pending | sent | failed | unsupported | edited_in_kobo
    kobo_status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_sent")
    kobo_language: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )  # the code Kobo stored it under
    kobo_version_uuid: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # the version we created
    kobo_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    kobo_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kobo_last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    kobo_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    __table_args__ = (
        UniqueConstraint("survey_id", "submission_id", "question_path"),
        Index("idx_audio_transcripts_run", "run_id", "status"),
    )


class AnswerTranslation(Base):
    """
    One answer translated into the survey's translation language by its AI
    provider: a typed answer to a text question, or the transcript of an
    audio question. A translated transcript can be sent to Kobo as Kobo's
    translation of the question.

    One per (submission, question): a survey translates into one language. A
    new text (an edited answer, a transcript made again or corrected in Kobo)
    or another language translates it again. See docs/specs/translation.md.
    """

    __tablename__ = "answer_translations"

    translation_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    submission_id: Mapped[int] = mapped_column(Integer, nullable=False)  # Kobo _id
    question_path: Mapped[str] = mapped_column(String(255), nullable=False)
    # text: a typed answer | transcript: an audio answer's transcript
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    transcript_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("audio_transcripts.transcript_id", ondelete="CASCADE"),
        nullable=True,
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False)  # ISO 639-3, the target
    # ai: translated here | kobo: the translation Kobo shows, read on pull
    # (never translated again, nor sent back)
    origin: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ai", server_default="ai"
    )
    input_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # the text + the target
    # pending | running | success | failed | skipped | not_run_allowance | cancelled
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    skip_reason: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )  # same_language | no_text
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # "<category>: <message>"
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    # Whose Kobo token sends it: the user who started the run.
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # not_sent | pending | sent | failed | unsupported | edited_in_kobo
    kobo_status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_sent")
    kobo_language: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )  # the code Kobo stored it under
    kobo_version_uuid: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # the version we created
    # Kobo's translation the owner chose to replace with this one: while Kobo
    # still shows it, a pull keeps ours and sending replaces it.
    kobo_replaces: Mapped[str | None] = mapped_column(Text, nullable=True)
    kobo_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    kobo_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kobo_last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    kobo_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    __table_args__ = (
        UniqueConstraint("survey_id", "submission_id", "question_path"),
        Index("idx_answer_translations_run", "run_id", "status"),
        Index("idx_answer_translations_kobo_run", "kobo_run_id", "kobo_status"),
        Index("idx_answer_translations_transcript", "transcript_id"),
    )


class AnswerTextVersion(Base):
    """
    One version of an answer's transcript or translation: every text it has
    had, made here by AI, typed or corrected in Kobo, or removed (no text).

    Append-only: a version is never changed, except an import from Kobo
    attaching Kobo's version id, and the text a translation was made from,
    to one already recorded. See docs/specs/version-history.md.
    """

    __tablename__ = "answer_text_versions"

    version_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    submission_id: Mapped[int] = mapped_column(Integer, nullable=False)  # Kobo _id
    question_path: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # transcript | translation
    # A transcript's language, or a translation's target (ISO 639-3)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)  # None: removed
    # field_compass: made here by AI | kobo: typed, corrected or made in Kobo
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Kobo's action, when imported: manual_transcription, automatic_google_translation...
    kobo_action: Mapped[str | None] = mapped_column(String(48), nullable=True)
    kobo_version_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Translations: what was translated (etl.translation.translation_input_hash)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Who started the work, when made here
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    __table_args__ = (
        Index(
            "idx_answer_text_versions_answer",
            "survey_id",
            "submission_id",
            "question_path",
            "kind",
        ),
    )


class Notification(Base):
    """An in-app notification: a run finished or failed, or work paused."""

    __tablename__ = "notifications"

    notification_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    survey_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=True,
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.run_id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # run_finished | run_failed | paused
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="info"
    )  # info | warning
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    link: Mapped[Any | None] = mapped_column(
        JSONB, nullable=True
    )  # {"view": "dashboard", "survey_id": ..., "filters": {...}}
    # One unread notification per key: a repeated pause updates it.
    dedupe_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppEvent(Base):
    """
    One thing someone did in the app -- signed up, logged in, used it on a
    day, connected Kobo, added a survey -- for the admin usage figures.

    Rows outlive what they describe: user_id and survey_id are plain columns
    set to NULL (users) or kept (surveys) when those go, so deleting an
    account or a survey does not rewrite past figures.
    """

    __tablename__ = "app_events"

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    survey_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )  # no FK: kept after a delete
    details: Mapped[Any | None] = mapped_column(
        JSONB, nullable=True
    )  # e.g. signup source {"utm_source": ...}
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )

    __table_args__ = (Index("idx_app_events_kind_created", "kind", "created_at"),)


class FormChange(Base):
    """
    A detected change to a survey's Kobo form (on pull or manual refresh).

    Stores the structured diff (questions added/removed/modified, choices
    changed, audit flag toggled), any active Field Compass checks affected by
    removed or type-changed variables, and how many submissions were already
    collected before the change so mid-collection edits stand out.
    """

    __tablename__ = "form_changes"

    change_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pull"
    )  # pull | manual_refresh
    kobo_version_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    previous_version_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    submissions_before: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[Any] = mapped_column(JSONB, nullable=False)
    changes: Mapped[Any] = mapped_column(JSONB, nullable=False)
    affected_checks: Mapped[Any] = mapped_column(JSONB, nullable=False, default=list)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (Index("idx_form_changes_survey_detected", "survey_id", "detected_at"),)


class PretestRun(Base):
    """
    One round of interviews with AI respondents, made up to test a survey's
    form (pretest/). Apart from submissions, so no figure, export, outlier
    limit or review ever counts them.
    """

    __tablename__ = "pretest_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    survey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("survey_configs.survey_id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    # How many were interviewed, and the distinct problems they met, for the list of runs.
    people: Mapped[int] = mapped_column(Integer, nullable=False)
    problems: Mapped[int] = mapped_column(Integer, nullable=False)
    # Who the AI wrote, with their answers by question name: enough to interview
    # the same people again once the form has changed.
    respondents: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # What the form and its checks did with them (pretest.played.play).
    report: Mapped[Any] = mapped_column(JSONB, nullable=False)

    __table_args__ = (Index("idx_pretest_runs_survey_created", "survey_id", "created_at"),)
