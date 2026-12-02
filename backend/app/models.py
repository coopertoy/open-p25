"""Relational data model.

Identifiers coming from SDRTrunk (system id, talkgroup id, radio id) are kept
as raw values on every transmission so renames in the directory never alter
historical records.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow


# ---------------------------------------------------------------- accounts
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="user")  # user | device
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    can_scanner: Mapped[bool] = mapped_column(Boolean, default=False)
    can_recall: Mapped[bool] = mapped_column(Boolean, default=False)
    all_talkgroups: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    theme: Mapped[str] = mapped_column(String(16), default="system")
    notes: Mapped[str | None] = mapped_column(Text)
    default_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("scanner_profiles.id", ondelete="SET NULL")
    )
    device_state: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime)

    talkgroups: Mapped[list[Talkgroup]] = relationship(secondary="user_talkgroups", lazy="selectin")
    profiles: Mapped[list[ScannerProfile]] = relationship(secondary="user_profiles", lazy="selectin")


class UserTalkgroup(Base):
    __tablename__ = "user_talkgroups"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    talkgroup_id: Mapped[int] = mapped_column(ForeignKey("talkgroups.id", ondelete="CASCADE"), primary_key=True)


class UserProfile(Base):
    __tablename__ = "user_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("scanner_profiles.id", ondelete="CASCADE"), primary_key=True
    )


class UserSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(400))

    user: Mapped[User] = relationship(lazy="joined")


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(16), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    rotated_from_id: Mapped[int | None] = mapped_column(Integer)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --------------------------------------------------------------- directory
class RadioSystem(Base):
    __tablename__ = "radio_systems"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_system_id: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str | None] = mapped_column(String(120))
    source_label: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)


class TalkgroupCategory(Base):
    __tablename__ = "talkgroup_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Talkgroup(Base):
    __tablename__ = "talkgroups"
    __table_args__ = (UniqueConstraint("system_id", "tgid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    system_id: Mapped[int] = mapped_column(ForeignKey("radio_systems.id", ondelete="CASCADE"), index=True)
    tgid: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(String(120))
    source_label: Mapped[str | None] = mapped_column(String(200))
    source_group: Mapped[str | None] = mapped_column(String(200))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("talkgroup_categories.id", ondelete="SET NULL"), index=True
    )
    notify_activity: Mapped[bool] = mapped_column(Boolean, default=False)
    tone_monitor: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)

    system: Mapped[RadioSystem] = relationship(lazy="joined")
    category: Mapped[TalkgroupCategory | None] = relationship(lazy="joined")

    @property
    def display_name(self) -> str:
        # Admin-set name wins; otherwise SDRTrunk's alias label; otherwise the numeric ID.
        return self.name or self.source_label or str(self.tgid)


class Radio(Base):
    __tablename__ = "radios"
    __table_args__ = (UniqueConstraint("system_id", "radio_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    system_id: Mapped[int] = mapped_column(ForeignKey("radio_systems.id", ondelete="CASCADE"), index=True)
    radio_id: Mapped[int] = mapped_column(BigInteger)
    alias: Mapped[str | None] = mapped_column(String(120))
    source_alias: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)

    system: Mapped[RadioSystem] = relationship(lazy="joined")

    @property
    def display_name(self) -> str:
        return self.alias or self.source_alias or str(self.radio_id)


class ScannerProfile(Base):
    __tablename__ = "scanner_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    talkgroups: Mapped[list[Talkgroup]] = relationship(secondary="scanner_profile_talkgroups", lazy="selectin")


class ScannerProfileTalkgroup(Base):
    __tablename__ = "scanner_profile_talkgroups"
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("scanner_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    talkgroup_id: Mapped[int] = mapped_column(ForeignKey("talkgroups.id", ondelete="CASCADE"), primary_key=True)


# ----------------------------------------------------------- transmissions
class Transmission(Base):
    __tablename__ = "transmissions"
    __table_args__ = (
        Index("ix_tx_tg_time", "talkgroup_id", "started_at"),
        Index("ix_tx_radio_time", "radio_pk", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(64), unique=True)
    system_id: Mapped[int] = mapped_column(ForeignKey("radio_systems.id"), index=True)
    talkgroup_id: Mapped[int] = mapped_column(ForeignKey("talkgroups.id"))
    radio_pk: Mapped[int | None] = mapped_column(ForeignKey("radios.id"))
    source_tgid: Mapped[int] = mapped_column(BigInteger)
    source_radio_id: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    frequency_hz: Mapped[int | None] = mapped_column(BigInteger)
    talker_alias: Mapped[str | None] = mapped_column(String(200))
    patches: Mapped[str | None] = mapped_column(String(400))
    source_instance: Mapped[str | None] = mapped_column(String(200))
    raw_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    protected: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    transcript_status: Mapped[str] = mapped_column(String(16), default="pending")
    tone_status: Mapped[str] = mapped_column(String(16), default="skipped")

    system: Mapped[RadioSystem] = relationship(lazy="joined")
    talkgroup: Mapped[Talkgroup] = relationship(lazy="joined")
    radio: Mapped[Radio | None] = relationship(lazy="joined")
    audio: Mapped[list[AudioAsset]] = relationship(
        back_populates="transmission", lazy="selectin", cascade="all, delete-orphan"
    )
    transcript: Mapped[Transcript | None] = relationship(
        lazy="selectin", cascade="all, delete-orphan", uselist=False
    )

    @property
    def original_audio(self) -> AudioAsset | None:
        for a in self.audio:
            if a.kind == "original":
                return a
        return None


class AudioAsset(Base):
    """A stored audio file. kind='original' is the untouched SDRTrunk upload."""

    __tablename__ = "audio_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16), default="original")
    path: Mapped[str] = mapped_column(String(1000))
    original_filename: Mapped[str | None] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    transmission: Mapped[Transmission] = relationship(back_populates="audio")


class Transcript(Base):
    __tablename__ = "transcripts"

    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), primary_key=True
    )
    original_text: Mapped[str] = mapped_column(Text)  # untouched Whisper output
    text: Mapped[str] = mapped_column(Text)  # current (possibly corrected) text
    model: Mapped[str | None] = mapped_column(String(200))
    language: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime)
    corrected_by: Mapped[str | None] = mapped_column(String(64))


class TranscriptRevision(Base):
    __tablename__ = "transcript_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), index=True
    )
    text_before: Mapped[str] = mapped_column(Text)
    text_after: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TranscriptionJob(Base):
    __tablename__ = "transcription_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|running|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- paging
class ToneDefinition(Base):
    __tablename__ = "tone_definitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    tone_a_hz: Mapped[float] = mapped_column(Float)
    tone_b_hz: Mapped[float] = mapped_column(Float)
    tolerance_hz: Mapped[float] = mapped_column(Float, default=10.0)
    notify_admins: Mapped[bool] = mapped_column(Boolean, default=True)
    flag: Mapped[bool] = mapped_column(Boolean, default=True)
    protect_audio: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RadioIdGroup(Base):
    __tablename__ = "radio_id_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    # list of {"start": int, "end": int} inclusive ranges of radio IDs
    ranges: Mapped[list[dict[str, int]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def contains(self, radio_id: int | None) -> bool:
        if radio_id is None:
            return False
        return any(r["start"] <= radio_id <= r["end"] for r in self.ranges or [])


class PagingEvent(Base):
    __tablename__ = "paging_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), index=True
    )
    system_id: Mapped[int] = mapped_column(ForeignKey("radio_systems.id"))
    talkgroup_id: Mapped[int] = mapped_column(ForeignKey("talkgroups.id"), index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    tone_a_hz: Mapped[float] = mapped_column(Float)
    tone_b_hz: Mapped[float] = mapped_column(Float)
    tone_a_ms: Mapped[int] = mapped_column(Integer)
    tone_b_ms: Mapped[int] = mapped_column(Integer)
    offset_ms: Mapped[int] = mapped_column(Integer, default=0)
    definition_id: Mapped[int | None] = mapped_column(
        ForeignKey("tone_definitions.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), index=True)  # recognized | unknown
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    preroll_s: Mapped[int] = mapped_column(Integer, default=0)
    postroll_s: Mapped[int] = mapped_column(Integer, default=0)
    association_rule: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    definition: Mapped[ToneDefinition | None] = relationship(lazy="joined")
    talkgroup: Mapped[Talkgroup] = relationship(lazy="joined")
    transmission: Mapped[Transmission] = relationship(lazy="joined")


class PagingAssociation(Base):
    """Records why each nearby transmission was or was not attached to a page."""

    __tablename__ = "paging_associations"
    __table_args__ = (UniqueConstraint("paging_event_id", "transmission_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    paging_event_id: Mapped[int] = mapped_column(
        ForeignKey("paging_events.id", ondelete="CASCADE"), index=True
    )
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), index=True
    )
    associated: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---------------------------------------------------------- traffic groups
class TrafficGroup(Base):
    __tablename__ = "traffic_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(300))
    case_number: Mapped[str | None] = mapped_column(String(100), index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class TrafficGroupTransmission(Base):
    __tablename__ = "traffic_group_transmissions"

    group_id: Mapped[int] = mapped_column(ForeignKey("traffic_groups.id", ondelete="CASCADE"), primary_key=True)
    transmission_id: Mapped[int] = mapped_column(
        ForeignKey("transmissions.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_by: Mapped[str] = mapped_column(String(100))
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ------------------------------------------------------------- operations
class ExportJob(Base):
    __tablename__ = "export_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # pdf | xlsx | audio | bundle
    filters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|done|failed
    file_path: Mapped[str | None] = mapped_column(String(1000))
    file_name: Mapped[str | None] = mapped_column(String(300))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    row_count: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(String(100))
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class NotificationEvent(Base):
    __tablename__ = "notification_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # paging | talkgroup_activity | system
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(String(32))  # admins | talkgroup
    talkgroup_id: Mapped[int | None] = mapped_column(ForeignKey("talkgroups.id", ondelete="SET NULL"))
    transmission_id: Mapped[int | None] = mapped_column(ForeignKey("transmissions.id", ondelete="SET NULL"))
    paging_event_id: Mapped[int | None] = mapped_column(ForeignKey("paging_events.id", ondelete="SET NULL"))
    push_sent: Mapped[int] = mapped_column(Integer, default=0)
    push_failed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor_type: Mapped[str] = mapped_column(String(16))  # user | token | system | anonymous
    actor: Mapped[str] = mapped_column(String(100), index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str | None] = mapped_column(String(40))
    target_id: Mapped[str | None] = mapped_column(String(80))
    result: Mapped[str] = mapped_column(String(16), default="ok")
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class BackupRun(Base):
    __tablename__ = "backup_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="running")
    path: Mapped[str | None] = mapped_column(String(1000))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(Text)


class IngestEvent(Base):
    """Rejected or failed uploads, so gaps are visible rather than silent."""

    __tablename__ = "ingest_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16))  # error | warning | info
    message: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
