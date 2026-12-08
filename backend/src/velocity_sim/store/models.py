"""Database schema for the simulator's own store.

Works on SQLite (local) and PostgreSQL (shared team database) through SQLAlchemy.
Every editable row carries created_by/updated_by and a version number for
optimistic concurrency; every change is also written to ``audit_log``, whose
highest id doubles as the network revision.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA_VERSION = 1


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Tracked:
    created_by: Mapped[str | None] = mapped_column(String(80))
    updated_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Stop(Tracked, Base):
    __tablename__ = "stops"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    is_terminus: Mapped[bool] = mapped_column(Boolean, default=False)
    provenance: Mapped[str] = mapped_column(String(32), default="CURATED")


class Route(Tracked, Base):
    __tablename__ = "routes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    color: Mapped[str] = mapped_column(String(16), default="#2563eb")
    coordinates: Mapped[list[Any]] = mapped_column(JSON)  # [[lon, lat], ...] in drawing (outbound) order
    length_m: Mapped[float] = mapped_column(Float, default=0.0)
    provenance: Mapped[str] = mapped_column(String(32), default="CURATED")
    stops: Mapped[list[RouteStop]] = relationship(back_populates="route", cascade="all, delete-orphan",
                                                  order_by="RouteStop.pos")
    segments: Mapped[list[Segment]] = relationship(back_populates="route", cascade="all, delete-orphan",
                                                   order_by="Segment.from_pos")
    buses: Mapped[list[Bus]] = relationship(back_populates="route", cascade="all, delete-orphan",
                                            order_by="Bus.queue_order")


class RouteStop(Base):
    __tablename__ = "route_stops"
    route_id: Mapped[str] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), primary_key=True)
    stop_id: Mapped[str] = mapped_column(ForeignKey("stops.id", ondelete="CASCADE"), primary_key=True)
    pos: Mapped[float] = mapped_column(Float)  # fraction along the drawn geometry
    snap_distance_m: Mapped[float] = mapped_column(Float, default=0.0)
    route: Mapped[Route] = relationship(back_populates="stops")
    stop: Mapped[Stop] = relationship()


class Segment(Tracked, Base):
    __tablename__ = "segments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    route_id: Mapped[str] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    from_pos: Mapped[float] = mapped_column(Float)
    to_pos: Mapped[float] = mapped_column(Float)
    congestion_likelihood: Mapped[float | None] = mapped_column(Float, nullable=True)
    speed_factor_when_congested: Mapped[float | None] = mapped_column(Float, nullable=True)
    hold_ticks_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hold_ticks_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    route: Mapped[Route] = relationship(back_populates="segments")


class Bus(Tracked, Base):
    __tablename__ = "buses"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    route_id: Mapped[str] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    queue_order: Mapped[int] = mapped_column(Integer, default=1)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    route: Mapped[Route] = relationship(back_populates="buses")


class AuditEntry(Base):
    """Append-only change log. ``id`` is the network revision."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    author: Mapped[str] = mapped_column(String(80), default="unknown")
    action: Mapped[str] = mapped_column(String(16))  # create | update | delete | import
    entity: Mapped[str] = mapped_column(String(16))  # stop | route | segment | bus | network
    entity_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entity_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class PublishEntry(Base):
    __tablename__ = "publish_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    author: Mapped[str] = mapped_column(String(80), default="unknown")
    target: Mapped[str] = mapped_column(String(300))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16))  # ok | failed | rejected
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    counts: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Meta(Base):
    __tablename__ = "meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


__all__ = ["AuditEntry", "Base", "Bus", "Meta", "PublishEntry", "Route", "RouteStop", "SCHEMA_VERSION", "Segment",
           "Stop", "UniqueConstraint", "new_id", "now"]
