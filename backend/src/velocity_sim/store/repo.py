"""Repository for the curated network (stops, routes, segments, buses) plus audit/publish logs.

All writes take an ``author`` and are recorded in the audit log in the same
transaction, so a shared PostgreSQL database shows who changed what.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import Engine as SAEngine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from ..config.models import BusKnobs
from ..engine.network import INBOUND, OUTBOUND, NetworkRT, to_measure
from ..errors import conflict, invalid, not_found, violation
from ..geo import Polyline, haversine_m, path_similarity
from .models import SCHEMA_VERSION, AuditEntry, Base, Bus, Meta, PublishEntry, Route, RouteStop, Segment, Stop
from .package import MIN_ROUTE_LENGTH_M, check_package, outbound_records

PALETTE = ["#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2", "#dc2626", "#4d7c0f", "#c026d3", "#0f766e"]


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:28]




class NetworkStore:
    def __init__(self, url: str, *, base_dir: Path | None = None, snap_max_m: float = 40.0,
                 dedup_threshold_m: float = 25.0) -> None:
        self.url = self._normalise(url, base_dir)
        self.snap_max_m = snap_max_m
        self.dedup_threshold_m = dedup_threshold_m
        kwargs: dict[str, Any] = {"future": True}
        if self.url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        self.engine: SAEngine = create_engine(self.url, **kwargs)
        if self.url.startswith("sqlite"):
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self._create_schema()
        self.Session = sessionmaker(self.engine, expire_on_commit=False)
        try:
            with self.session() as s:
                if s.get(Meta, "schema_version") is None:
                    s.add(Meta(key="schema_version", value=str(SCHEMA_VERSION)))
        except IntegrityError:  # another simulator process wrote it first
            pass

    def _create_schema(self) -> None:
        """Create the tables. Teammates may start several simulators on one shared PostgreSQL at the same moment,
        so serialise the DDL with an advisory lock (CREATE TABLE races otherwise fail with duplicate-key errors)."""
        if self.engine.dialect.name != "postgresql":
            Base.metadata.create_all(self.engine)
            return
        with self.engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(7272740001)"))
            try:
                Base.metadata.create_all(conn)
                conn.commit()
            finally:
                conn.rollback()
                conn.execute(text("SELECT pg_advisory_unlock(7272740001)"))
                conn.commit()

    @staticmethod
    def _normalise(url: str, base_dir: Path | None) -> str:
        if url.startswith("sqlite:///") and not url.startswith("sqlite:////") and ":memory:" not in url:
            rel = Path(url[len("sqlite:///"):])
            path = rel if rel.is_absolute() or base_dir is None else (base_dir / rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{path}"
        return url

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self.Session()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    # --------------------------------------------------------------- helpers
    def revision(self) -> int:
        with self.session() as s:
            return int(s.scalar(select(func.max(AuditEntry.id))) or 0)

    def last_change(self) -> dict[str, Any] | None:
        with self.session() as s:
            e = s.scalars(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1)).first()
            return self._audit_dict(e) if e else None

    @staticmethod
    def _audit(s: Session, author: str, action: str, entity: str, obj: Any, summary: str,
               before: dict[str, Any] | None = None, after: dict[str, Any] | None = None) -> None:
        s.add(AuditEntry(author=author or "unknown", action=action, entity=entity,
                         entity_id=getattr(obj, "id", None), entity_code=getattr(obj, "code", None),
                         summary=summary, before=before, after=after))

    @staticmethod
    def _check_version(obj: Any, expected: int | None, author_hint: str = "") -> None:
        if expected is not None and int(expected) != obj.version:
            raise conflict(f"This {type(obj).__name__.lower()} was changed by {obj.updated_by or 'someone'} "
                           f"since you loaded it (version {obj.version}, you had {expected}). Reload and try again.",
                           currentVersion=obj.version, updatedBy=obj.updated_by)

    def _get(self, s: Session, model: Any, key: str, label: str) -> Any:
        obj = s.get(model, key)
        if obj is None and hasattr(model, "code"):
            obj = s.scalars(select(model).where(model.code == key)).first()
        if obj is None:
            raise not_found(label, key)
        return obj

    # ------------------------------------------------------------ serialisers
    @staticmethod
    def stop_dict(st: Stop, routes: list[str] | None = None) -> dict[str, Any]:
        return {"id": st.id, "code": st.code, "name": st.name, "lat": st.lat, "lon": st.lon,
                "isTerminus": st.is_terminus, "provenance": st.provenance, "routes": routes or [],
                "createdBy": st.created_by, "updatedBy": st.updated_by, "createdAt": _iso(st.created_at),
                "updatedAt": _iso(st.updated_at), "version": st.version}

    @staticmethod
    def segment_dict(sg: Segment, route_code: str | None = None) -> dict[str, Any]:
        return {"id": sg.id, "routeId": sg.route_id, "routeCode": route_code or (sg.route.code if sg.route else None),
                "fromPos": sg.from_pos, "toPos": sg.to_pos, "congestionLikelihood": sg.congestion_likelihood,
                "speedFactorWhenCongested": sg.speed_factor_when_congested, "holdTicksMin": sg.hold_ticks_min,
                "holdTicksMax": sg.hold_ticks_max, "notes": sg.notes, "createdBy": sg.created_by,
                "updatedBy": sg.updated_by, "updatedAt": _iso(sg.updated_at), "version": sg.version}

    @staticmethod
    def bus_dict(b: Bus) -> dict[str, Any]:
        return {"id": b.id, "code": b.code, "routeId": b.route_id, "routeCode": b.route.code if b.route else None,
                "queueOrder": b.queue_order, "overrides": b.overrides or {}, "active": b.active,
                "createdBy": b.created_by, "updatedBy": b.updated_by, "updatedAt": _iso(b.updated_at),
                "version": b.version}

    def route_dict(self, r: Route) -> dict[str, Any]:
        return {"id": r.id, "code": r.code, "name": r.name, "color": r.color, "coordinates": r.coordinates,
                "lengthM": round(r.length_m, 1), "provenance": r.provenance,
                "stops": [{"stopId": rs.stop_id, "code": rs.stop.code, "name": rs.stop.name, "pos": round(rs.pos, 6),
                           "distanceM": round(rs.pos * r.length_m, 1), "snapDistanceM": round(rs.snap_distance_m, 1),
                           "isTerminus": rs.stop.is_terminus} for rs in r.stops],
                "segments": [self.segment_dict(sg, r.code) for sg in r.segments],
                "busCount": len(r.buses), "createdBy": r.created_by, "updatedBy": r.updated_by,
                "createdAt": _iso(r.created_at), "updatedAt": _iso(r.updated_at), "version": r.version}

    @staticmethod
    def _audit_dict(e: AuditEntry) -> dict[str, Any]:
        return {"revision": e.id, "at": _iso(e.at), "author": e.author, "action": e.action, "entity": e.entity,
                "entityId": e.entity_id, "entityCode": e.entity_code, "summary": e.summary}

    # ------------------------------------------------------------------ stops
    def _route_codes_by_stop(self, s: Session) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for rs, code in s.execute(select(RouteStop, Route.code).join(Route, Route.id == RouteStop.route_id)):
            out.setdefault(rs.stop_id, []).append(code)
        return out

    def list_stops(self) -> list[dict[str, Any]]:
        with self.session() as s:
            by_stop = self._route_codes_by_stop(s)
            return [self.stop_dict(st, sorted(by_stop.get(st.id, []))) for st in s.scalars(select(Stop).order_by(Stop.code))]

    def get_stop(self, key: str) -> dict[str, Any]:
        with self.session() as s:
            st = self._get(s, Stop, key, "stop")
            return self.stop_dict(st, sorted(self._route_codes_by_stop(s).get(st.id, [])))

    def _unique_stop_code(self, s: Session, name: str) -> str:
        base = "stp_" + (_slug(name) or secrets.token_hex(3))
        code, n = base, 2
        while s.scalars(select(Stop.id).where(Stop.code == code)).first():
            code, n = f"{base}_{n}", n + 1
        return code

    def create_stop(self, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            code = (data.get("code") or "").strip() or self._unique_stop_code(s, data.get("name") or "")
            if s.scalars(select(Stop.id).where(Stop.code == code)).first():
                raise conflict(f"Stop code '{code}' already exists.")
            st = Stop(code=code, name=(data.get("name") or "").strip() or code, lat=float(data["lat"]),
                      lon=float(data["lon"]), is_terminus=bool(data.get("isTerminus", False)),
                      provenance=data.get("provenance", "CURATED"), created_by=author, updated_by=author)
            s.add(st)
            s.flush()
            attached = self._auto_attach_stop(s, st) if data.get("attachToRoutes", True) else []
            self._audit(s, author, "create", "stop", st, f"Added stop {st.name}" +
                        (f" (on {', '.join(attached)})" if attached else ""), after=self.stop_dict(st))
            return self.stop_dict(st, attached)

    def _auto_attach_stop(self, s: Session, st: Stop) -> list[str]:
        attached = []
        for r in s.scalars(select(Route)):
            pos, d = Polyline(r.coordinates).project((st.lon, st.lat))
            if d <= self.snap_max_m:
                s.add(RouteStop(route_id=r.id, stop_id=st.id, pos=pos, snap_distance_m=d))
                attached.append(r.code)
        return attached

    def update_stop(self, key: str, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            st = self._get(s, Stop, key, "stop")
            self._check_version(st, data.get("version"))
            before = self.stop_dict(st)
            for field, attr in (("name", "name"), ("isTerminus", "is_terminus"), ("lat", "lat"), ("lon", "lon")):
                if field in data and data[field] is not None:
                    setattr(st, attr, data[field])
            if data.get("code") and data["code"] != st.code:
                if s.scalars(select(Stop.id).where(Stop.code == data["code"])).first():
                    raise conflict(f"Stop code '{data['code']}' already exists.")
                st.code = data["code"]
            st.updated_by, st.version = author, st.version + 1
            dropped = []
            if "lat" in data or "lon" in data:
                for rs in s.scalars(select(RouteStop).where(RouteStop.stop_id == st.id)).all():
                    pos, d = Polyline(rs.route.coordinates).project((st.lon, st.lat))
                    if d > self.snap_max_m:
                        dropped.append(rs.route.code)
                        s.delete(rs)
                    else:
                        rs.pos, rs.snap_distance_m = pos, d
            s.flush()
            self._audit(s, author, "update", "stop", st, f"Edited stop {st.name}" +
                        (f"; no longer on {', '.join(dropped)}" if dropped else ""), before, self.stop_dict(st))
            return self.stop_dict(st, sorted(self._route_codes_by_stop(s).get(st.id, [])))

    def delete_stop(self, key: str, author: str) -> None:
        with self.session() as s:
            st = self._get(s, Stop, key, "stop")
            self._audit(s, author, "delete", "stop", st, f"Deleted stop {st.name}", self.stop_dict(st))
            for rs in s.scalars(select(RouteStop).where(RouteStop.stop_id == st.id)).all():
                s.delete(rs)
            s.delete(st)

    # ----------------------------------------------------------------- routes
    def list_routes(self) -> list[dict[str, Any]]:
        with self.session() as s:
            rs = s.scalars(select(Route).options(selectinload(Route.stops).selectinload(RouteStop.stop),
                                                 selectinload(Route.segments), selectinload(Route.buses))
                           .order_by(Route.code))
            return [self.route_dict(r) for r in rs]

    def get_route(self, key: str) -> dict[str, Any]:
        with self.session() as s:
            return self.route_dict(self._get(s, Route, key, "route"))

    def next_route_code(self) -> str:
        with self.session() as s:
            nums = [int(m.group(1)) for c in s.scalars(select(Route.code)) if (m := re.fullmatch(r"R(\d+)", c))]
            return f"R{max(nums, default=0) + 1}"

    def _line(self, coords: Any) -> Polyline:
        try:
            pts = [(float(c[0]), float(c[1])) for c in coords]
            if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in pts):
                raise ValueError("coordinate out of range")
            line = Polyline(pts)
            if line.length_m < MIN_ROUTE_LENGTH_M:
                raise ValueError(f"the path is only {line.length_m:.0f} m long; a route needs at least "
                                 f"{MIN_ROUTE_LENGTH_M:.0f} m")
            return line
        except (TypeError, ValueError, IndexError) as exc:
            raise invalid("A route needs at least two distinct [lon, lat] points, 50 m or more apart.",
                          [violation("route.geometry", str(exc), "route")]) from exc

    def find_duplicate(self, s: Session, line: Polyline, exclude_id: str | None = None) -> dict[str, Any] | None:
        best = None
        for r in s.scalars(select(Route)):
            if r.id == exclude_id:
                continue
            other = Polyline(r.coordinates)
            mean_d, ratio = path_similarity(line, other)
            if mean_d <= self.dedup_threshold_m and ratio >= 0.8 and (best is None or mean_d < best["meanDistanceM"]):
                best = {"id": r.id, "code": r.code, "name": r.name, "meanDistanceM": round(mean_d, 1),
                        "lengthRatio": round(ratio, 3)}
        return best

    def check_route_path(self, coords: Any, exclude: str | None = None) -> dict[str, Any]:
        """Would this path be accepted? Reports its length and a near-identical existing route, without saving."""
        line = self._line(coords)
        with self.session() as s:
            ex = self._get(s, Route, exclude, "route").id if exclude else None
            return {"lengthM": round(line.length_m, 1), "duplicateOf": self.find_duplicate(s, line, exclude_id=ex)}

    def create_route(self, data: dict[str, Any], author: str) -> dict[str, Any]:
        line = self._line(data.get("coordinates"))
        with self.session() as s:
            code = (data.get("code") or "").strip() or self.next_route_code()
            if s.scalars(select(Route.id).where(Route.code == code)).first():
                raise conflict(f"Route code '{code}' already exists.")
            if not data.get("force"):
                dup = self.find_duplicate(s, line)
                if dup:
                    raise conflict(f"This path is almost the same as route {dup['code']} "
                                   f"(average {dup['meanDistanceM']} m apart). Save anyway with force=true.",
                                   duplicateOf=dup)
            count = s.scalar(select(func.count(Route.id))) or 0
            r = Route(code=code, name=(data.get("name") or "").strip() or code,
                      color=data.get("color") or PALETTE[count % len(PALETTE)],
                      coordinates=[list(c) for c in line.coords], length_m=line.length_m,
                      provenance=data.get("provenance", "CURATED"), created_by=author, updated_by=author)
            s.add(r)
            s.flush()
            created = []
            if data.get("createTermini", True):
                for end, label in ((line.coords[0], data.get("startName")), (line.coords[-1], data.get("endName"))):
                    near = self._nearest_stop(s, end)
                    if near is None or near[1] > self.snap_max_m:
                        st = Stop(code=self._unique_stop_code(s, label or f"{code} {'start' if end == line.coords[0] else 'end'}"),
                                  name=label or f"{code} {'start' if end == line.coords[0] else 'end'}",
                                  lat=end[1], lon=end[0], is_terminus=True, created_by=author, updated_by=author,
                                  provenance=r.provenance)
                        s.add(st)
                        s.flush()
                        created.append(st.code)
                        self._audit(s, author, "create", "stop", st, f"Added terminus {st.name}", after=self.stop_dict(st))
                    else:
                        near[0].is_terminus = True
            attach = data.get("attachStops", "auto")
            self._attach(s, r, line, attach)
            s.flush()
            s.refresh(r)
            self._audit(s, author, "create", "route", r, f"Drew route {r.code} ({r.length_m / 1000:.2f} km, "
                        f"{len(r.stops)} stops)", after={"code": r.code, "coordinates": r.coordinates})
            return self.route_dict(r)

    def _nearest_stop(self, s: Session, p: tuple[float, float]) -> tuple[Stop, float] | None:
        best = None
        for st in s.scalars(select(Stop)):
            d = haversine_m(p, (st.lon, st.lat))
            if best is None or d < best[1]:
                best = (st, d)
        return best

    def _attach(self, s: Session, r: Route, line: Polyline, attach: Any) -> None:
        for rs in list(r.stops):
            s.delete(rs)
        s.flush()
        if attach == "auto" or attach is None:
            candidates = list(s.scalars(select(Stop)))
        else:
            candidates = [self._get(s, Stop, k, "stop") for k in attach]
        problems = []
        for st in candidates:
            pos, d = line.project((st.lon, st.lat))
            if d <= self.snap_max_m:
                s.add(RouteStop(route_id=r.id, stop_id=st.id, pos=pos, snap_distance_m=d))
            elif attach != "auto":
                problems.append(violation("stop.too_far", f"Stop {st.name} is {d:.0f} m from route {r.code} "
                                          f"(limit {self.snap_max_m:.0f} m).", "stop", st.id))
        if problems:
            raise invalid("Some stops are too far from the route.", problems)

    def update_route(self, key: str, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            r = self._get(s, Route, key, "route")
            self._check_version(r, data.get("version"))
            before = {"code": r.code, "name": r.name, "coordinates": r.coordinates}
            if data.get("code") and data["code"] != r.code:
                if s.scalars(select(Route.id).where(Route.code == data["code"])).first():
                    raise conflict(f"Route code '{data['code']}' already exists.")
                r.code = data["code"]
            for f in ("name", "color"):
                if data.get(f):
                    setattr(r, f, data[f])
            if data.get("coordinates"):
                line = self._line(data["coordinates"])
                if not data.get("force"):
                    dup = self.find_duplicate(s, line, exclude_id=r.id)
                    if dup:
                        raise conflict(f"This path is almost the same as route {dup['code']}.", duplicateOf=dup)
                r.coordinates, r.length_m = [list(c) for c in line.coords], line.length_m
                self._attach(s, r, line, "auto" if data.get("attachStops", "keep") == "auto" else
                             [rs.stop_id for rs in r.stops])
            r.updated_by, r.version = author, r.version + 1
            s.flush()
            s.refresh(r)
            self._audit(s, author, "update", "route", r, f"Edited route {r.code}", before,
                        {"code": r.code, "name": r.name, "coordinates": r.coordinates})
            return self.route_dict(r)

    def set_route_stops(self, key: str, stop_keys: list[str], author: str) -> dict[str, Any]:
        with self.session() as s:
            r = self._get(s, Route, key, "route")
            self._attach(s, r, Polyline(r.coordinates), stop_keys)
            r.updated_by, r.version = author, r.version + 1
            s.flush()
            s.refresh(r)
            self._audit(s, author, "update", "route", r, f"Set {len(r.stops)} stops on route {r.code}")
            return self.route_dict(r)

    def delete_route(self, key: str, author: str) -> None:
        with self.session() as s:
            r = self._get(s, Route, key, "route")
            self._audit(s, author, "delete", "route", r, f"Deleted route {r.code} with {len(r.buses)} buses",
                        {"code": r.code, "coordinates": r.coordinates})
            s.delete(r)

    # --------------------------------------------------------------- segments
    def _segment_values(self, data: dict[str, Any], sg: Segment) -> None:
        for f, attr in (("fromPos", "from_pos"), ("toPos", "to_pos"), ("congestionLikelihood", "congestion_likelihood"),
                        ("speedFactorWhenCongested", "speed_factor_when_congested"), ("holdTicksMin", "hold_ticks_min"),
                        ("holdTicksMax", "hold_ticks_max"), ("notes", "notes")):
            if f in data:
                setattr(sg, attr, data[f])
        problems = []
        if sg.from_pos is None or sg.to_pos is None or not (0 <= sg.from_pos < sg.to_pos <= 1):
            problems.append(violation("segment.range", "fromPos must be < toPos, both within 0..1", "segment"))
        if sg.congestion_likelihood is not None and not (0 <= sg.congestion_likelihood < 1):
            problems.append(violation("segment.likelihood", "congestionLikelihood must be in [0, 1)", "segment"))
        if sg.speed_factor_when_congested is not None and not (0 < sg.speed_factor_when_congested <= 1):
            problems.append(violation("segment.factor", "speedFactorWhenCongested must be in (0, 1]", "segment"))
        if sg.hold_ticks_min and sg.hold_ticks_max and sg.hold_ticks_min > sg.hold_ticks_max:
            problems.append(violation("segment.hold", "holdTicksMin must be <= holdTicksMax", "segment"))
        if problems:
            raise invalid("Invalid congestion segment.", problems)

    def list_segments(self) -> list[dict[str, Any]]:
        with self.session() as s:
            return [self.segment_dict(sg) for sg in s.scalars(select(Segment).order_by(Segment.route_id, Segment.from_pos))]

    def create_segment(self, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            r = self._get(s, Route, data.get("routeId") or data.get("routeCode") or "", "route")
            sg = Segment(route_id=r.id, created_by=author, updated_by=author, notes="")
            if "fromPos" in data and "toPos" in data:
                data = {**data, "fromPos": min(data["fromPos"], data["toPos"]), "toPos": max(data["fromPos"], data["toPos"])}
            self._segment_values(data, sg)
            s.add(sg)
            s.flush()
            s.refresh(sg)
            self._audit(s, author, "create", "segment", sg, f"Marked congestion on {r.code} "
                        f"({sg.from_pos:.0%}-{sg.to_pos:.0%})", after=self.segment_dict(sg, r.code))
            return self.segment_dict(sg, r.code)

    def update_segment(self, key: str, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            sg = self._get(s, Segment, key, "segment")
            self._check_version(sg, data.get("version"))
            before = self.segment_dict(sg)
            self._segment_values(data, sg)
            sg.updated_by, sg.version = author, sg.version + 1
            s.flush()
            self._audit(s, author, "update", "segment", sg, f"Edited congestion on {sg.route.code}", before,
                        self.segment_dict(sg))
            return self.segment_dict(sg)

    def delete_segment(self, key: str, author: str) -> None:
        with self.session() as s:
            sg = self._get(s, Segment, key, "segment")
            self._audit(s, author, "delete", "segment", sg, f"Removed congestion on {sg.route.code}", self.segment_dict(sg))
            s.delete(sg)

    # ------------------------------------------------------------------ buses
    def list_buses(self) -> list[dict[str, Any]]:
        with self.session() as s:
            return [self.bus_dict(b) for b in s.scalars(select(Bus).options(selectinload(Bus.route)).order_by(Bus.code))]

    def _clean_overrides(self, overrides: Any) -> dict[str, Any]:
        if not overrides:
            return {}
        try:
            return {k: v for k, v in BusKnobs.model_validate(overrides).model_dump(by_alias=True, mode="json").items()
                    if v is not None}
        except Exception as exc:  # noqa: BLE001
            raise invalid("Invalid bus overrides.", [violation("bus.overrides", str(exc), "bus")]) from exc

    def create_buses(self, data: dict[str, Any], author: str) -> list[dict[str, Any]]:
        """Create one bus (``code``) or ``count`` buses with codes ``<prefix>-01``, ``-02``..."""
        with self.session() as s:
            r = self._get(s, Route, data.get("routeId") or data.get("routeCode") or "", "route")
            count = int(data.get("count") or 1)
            if not 1 <= count <= 200:
                raise invalid("count must be between 1 and 200")
            overrides = self._clean_overrides(data.get("overrides"))
            next_order = (s.scalar(select(func.max(Bus.queue_order)).where(Bus.route_id == r.id)) or 0) + 1
            prefix = (data.get("prefix") or r.code).strip()
            out = []
            n = 1
            for i in range(count):
                if data.get("code") and count == 1:
                    code = data["code"].strip()
                    if s.scalars(select(Bus.id).where(Bus.code == code)).first():
                        raise conflict(f"Bus code '{code}' already exists.")
                else:
                    while s.scalars(select(Bus.id).where(Bus.code == f"{prefix}-{n:02d}")).first():
                        n += 1
                    code = f"{prefix}-{n:02d}"
                    n += 1
                b = Bus(code=code, route_id=r.id, queue_order=int(data.get("queueOrder") or next_order + i),
                        overrides=overrides, active=bool(data.get("active", True)), created_by=author, updated_by=author)
                s.add(b)
                s.flush()
                out.append(b)
            self._audit(s, author, "create", "bus", out[0] if count == 1 else r,
                        f"Added {count} bus{'es' if count > 1 else ''} to {r.code}: {', '.join(b.code for b in out)}",
                        after={"codes": [b.code for b in out]})
            for b in out:
                s.refresh(b)
            return [self.bus_dict(b) for b in out]

    def update_bus(self, key: str, data: dict[str, Any], author: str) -> dict[str, Any]:
        with self.session() as s:
            b = self._get(s, Bus, key, "bus")
            self._check_version(b, data.get("version"))
            before = self.bus_dict(b)
            if data.get("routeId") or data.get("routeCode"):
                b.route_id = self._get(s, Route, data.get("routeId") or data["routeCode"], "route").id
            if "queueOrder" in data:
                b.queue_order = int(data["queueOrder"])
            if "active" in data:
                b.active = bool(data["active"])
            if "overrides" in data:
                b.overrides = self._clean_overrides(data["overrides"])
            b.updated_by, b.version = author, b.version + 1
            s.flush()
            s.refresh(b)
            self._audit(s, author, "update", "bus", b, f"Edited bus {b.code}", before, self.bus_dict(b))
            return self.bus_dict(b)

    def delete_bus(self, key: str, author: str) -> None:
        with self.session() as s:
            b = self._get(s, Bus, key, "bus")
            self._audit(s, author, "delete", "bus", b, f"Removed bus {b.code}", self.bus_dict(b))
            s.delete(b)

    def delete_buses(self, keys: list[str], author: str) -> int:
        """Remove many buses in one transaction (all or nothing: an unknown id removes none)."""
        with self.session() as s:
            found = [self._get(s, Bus, k, "bus") for k in dict.fromkeys(keys)]
            for b in found:
                self._audit(s, author, "delete", "bus", b, f"Removed bus {b.code}", self.bus_dict(b))
                s.delete(b)
            return len(found)

    # ----------------------------------------------------------------- audit
    def audit(self, limit: int = 100, entity: str | None = None, author: str | None = None) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
            if entity:
                q = q.where(AuditEntry.entity == entity)
            if author:
                q = q.where(AuditEntry.author == author)
            return [self._audit_dict(e) for e in s.scalars(q)]

    def contributors(self) -> list[dict[str, Any]]:
        with self.session() as s:
            rows = s.execute(select(AuditEntry.author, func.count(AuditEntry.id), func.max(AuditEntry.at))
                             .group_by(AuditEntry.author).order_by(func.count(AuditEntry.id).desc()))
            return [{"author": a, "changes": n, "lastChangeAt": _iso(at)} for a, n, at in rows]

    def add_publish(self, **kw: Any) -> dict[str, Any]:
        with self.session() as s:
            e = PublishEntry(**kw)
            s.add(e)
            s.flush()
            return self._publish_dict(e)

    @staticmethod
    def _publish_dict(e: PublishEntry) -> dict[str, Any]:
        return {"id": e.id, "at": _iso(e.at), "author": e.author, "target": e.target, "revision": e.revision,
                "status": e.status, "httpStatus": e.http_status, "counts": e.counts, "error": e.error}

    def publish_log(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.session() as s:
            return [self._publish_dict(e) for e in
                    s.scalars(select(PublishEntry).order_by(PublishEntry.id.desc()).limit(limit))]

    # ------------------------------------------------------------- validation
    def validate(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        routes = self.list_routes()
        stops = self.list_stops()
        if not routes:
            out.append(violation("network.empty", "No routes yet. Draw one in the Routes tab.", severity="warning"))
        for r in routes:
            if len(r["stops"]) < 2:
                out.append(violation("route.few_stops", f"Route {r['code']} serves {len(r['stops'])} stop(s); "
                                     "passengers need at least two.", "route", r["id"]))
            ends = [s for s in r["stops"] if s["pos"] <= 0.02 or s["pos"] >= 0.98]
            if len(ends) < 2:
                out.append(violation("route.termini", f"Route {r['code']} has no stop at one of its ends.", "route",
                                     r["id"], "warning"))
            if r["busCount"] == 0:
                out.append(violation("route.no_buses", f"Route {r['code']} has no buses.", "route", r["id"], "warning"))
            if r["lengthM"] < 200:
                out.append(violation("route.short", f"Route {r['code']} is only {r['lengthM']:.0f} m long.", "route",
                                     r["id"], "warning"))
            for s in r["stops"]:
                if s["snapDistanceM"] > self.snap_max_m:
                    out.append(violation("stop.too_far", f"Stop {s['name']} is {s['snapDistanceM']:.0f} m from "
                                         f"{r['code']}.", "stop", s["stopId"]))
        for st in stops:
            if not st["routes"]:
                out.append(violation("stop.unused", f"Stop {st['name']} is not on any route.", "stop", st["id"],
                                     "warning"))
        return out

    # ----------------------------------------------------------- runtime view
    def to_runtime(self) -> NetworkRT:
        with self.session() as s:
            rev = int(s.scalar(select(func.max(AuditEntry.id))) or 0)
            routes = list(s.scalars(select(Route).options(selectinload(Route.stops).selectinload(RouteStop.stop),
                                                          selectinload(Route.segments), selectinload(Route.buses))))
            data = {
                "revision": rev,
                "stops": [{"id": st.id, "code": st.code, "name": st.name, "lat": st.lat, "lon": st.lon,
                           "isTerminus": st.is_terminus} for st in s.scalars(select(Stop))],
                "routes": [{"id": r.id, "code": r.code, "name": r.name, "coordinates": r.coordinates,
                            "stops": [{"stopCode": rs.stop.code, "pos": rs.pos} for rs in r.stops],
                            "segments": [{"id": sg.id, "fromPos": sg.from_pos, "toPos": sg.to_pos,
                                          "congestionLikelihood": sg.congestion_likelihood,
                                          "speedFactorWhenCongested": sg.speed_factor_when_congested,
                                          "holdTicksMin": sg.hold_ticks_min, "holdTicksMax": sg.hold_ticks_max,
                                          "notes": sg.notes} for sg in r.segments]} for r in routes],
                "buses": [{"id": b.id, "code": b.code, "routeCode": r.code, "queueOrder": b.queue_order,
                           "overrides": b.overrides or {}, "active": b.active} for r in routes for b in r.buses],
            }
        return NetworkRT.from_dict(data)

    # ---------------------------------------------------------- import/export
    def export_package(self, *, fixture_set: str, instance: str, author: str, mode: str = "replace",
                       include_conditions: bool = False) -> dict[str, Any]:
        routes = self.list_routes()
        stops = self.list_stops()
        buses = self.list_buses()
        out_routes = []
        for r in routes:
            for direction in (OUTBOUND, INBOUND):
                coords = r["coordinates"] if direction == OUTBOUND else list(reversed(r["coordinates"]))
                seq = sorted((to_measure(s["pos"], direction), s["code"]) for s in r["stops"])
                rec: dict[str, Any] = {
                    "code": r["code"], "name": r["name"], "direction": direction, "lengthM": r["lengthM"],
                    "geometry": {"type": "LineString", "coordinates": coords}, "provenance": r["provenance"],
                    "addedBy": r["createdBy"],
                    "stops": [{"stopCode": c, "sequence": i + 1, "measure": round(m, 6)} for i, (m, c) in enumerate(seq)],
                }
                if include_conditions and direction == OUTBOUND:
                    rec["color"] = r["color"]
                    rec["conditions"] = [{k: sg[k] for k in ("fromPos", "toPos", "congestionLikelihood",
                                                             "speedFactorWhenCongested", "holdTicksMin",
                                                             "holdTicksMax", "notes")} for sg in r["segments"]]
                out_routes.append(rec)
        return {
            "package": {"schemaVersion": "1.0", "fixtureSet": fixture_set, "measureUnit": "fraction",
                        "generatedAt": _iso(datetime.now(UTC)), "simulatorInstance": instance, "mode": mode,
                        "revision": self.revision(), "generatedBy": author},
            "stops": [{"code": s["code"], "name": s["name"], "location": {"lat": s["lat"], "lon": s["lon"]},
                       "isTerminus": s["isTerminus"], "provenance": s["provenance"], "addedBy": s["createdBy"]}
                      for s in stops],
            "routes": out_routes,
            "buses": [{"busCode": b["code"], "routeCode": b["routeCode"], "active": b["active"],
                       "queueOrder": b["queueOrder"],
                       **({"overrides": b["overrides"]} if include_conditions and b.get("overrides") else {})}
                      for b in buses],
        }

    def check_import(self, pkg: Any, mode: str = "merge") -> Any:
        """Validate a package against the file itself and, for merges, what is already in the database."""
        with self.session() as s:
            stops = set(s.scalars(select(Stop.code)))
            routes = set(s.scalars(select(Route.code)))
        return check_package(pkg, existing_stop_codes=stops, existing_route_codes=routes, mode=mode)

    def import_package(self, pkg: dict[str, Any], author: str, mode: str = "merge",
                       dry_run: bool = False) -> dict[str, Any]:
        """Load a package (an export, a backup or a hand-written file). All or nothing: any problem aborts the import.

        Outbound route records carry the geometry; a route given only inbound is reversed. Returns counts and warnings.
        """
        if mode not in ("merge", "replace"):
            raise invalid("mode must be 'merge' or 'replace'")
        rep = self.check_import(pkg, mode)
        if dry_run and rep.errors:  # a check is an answer, not a failed request
            return {"ok": False, "dryRun": True, "imported": {"stops": 0, "routes": 0, "buses": 0, "segments": 0},
                    "errors": [f"{e['where']}: {e['message']}" for e in rep.errors],
                    "warnings": [f"{w['where']}: {w['message']}" for w in rep.warnings]}
        if rep.errors:
            n = len(rep.errors)
            raise invalid(f"The file has {n} problem{'s' if n > 1 else ''}; nothing was imported. "
                          f"First: {rep.errors[0]['where']}: {rep.errors[0]['message']}", rep.as_violations())
        routes_in = outbound_records(pkg)
        counts = {"stops": len(pkg.get("stops") or []), "routes": len(routes_in), "buses": len(pkg.get("buses") or []),
                  "segments": sum(len(r.get("conditions") or []) for r in routes_in)}
        warnings = [f"{w['where']}: {w['message']}" for w in rep.warnings]
        if dry_run:
            return {"ok": True, "dryRun": True, "imported": counts, "errors": [], "warnings": warnings}
        who = (author or "unknown")[:80]
        with self.session() as s:
            if mode == "replace":
                for model in (Bus, Segment, RouteStop, Route, Stop):
                    for obj in s.scalars(select(model)).all():
                        s.delete(obj)
                s.flush()
            for sp in pkg.get("stops") or []:
                st = s.scalars(select(Stop).where(Stop.code == sp["code"])).first()
                if st is None:
                    st = Stop(code=sp["code"], created_by=(sp.get("addedBy") or who)[:80])
                    s.add(st)
                st.name, st.lat, st.lon = sp.get("name") or sp["code"], sp["location"]["lat"], sp["location"]["lon"]
                st.is_terminus, st.provenance, st.updated_by = sp.get("isTerminus", False), sp.get("provenance", "CURATED"), who
            s.flush()
            for rp in routes_in:
                line = Polyline(rp["geometry"]["coordinates"])
                r = s.scalars(select(Route).where(Route.code == rp["code"])).first()
                if r is None:
                    r = Route(code=rp["code"], created_by=(rp.get("addedBy") or who)[:80])
                    s.add(r)
                r.name, r.coordinates, r.length_m = rp.get("name") or rp["code"], [list(c[:2]) for c in line.coords], line.length_m
                r.provenance, r.updated_by = rp.get("provenance", "CURATED"), who
                if rp.get("color"):
                    r.color = rp["color"]
                s.flush()
                for rs in list(r.stops):
                    s.delete(rs)
                for sg in list(r.segments):
                    s.delete(sg)
                s.flush()
                seen: set[str] = set()
                for rsp in rp.get("stops") or []:
                    st = s.scalars(select(Stop).where(Stop.code == rsp["stopCode"])).first()
                    if st and st.id not in seen:
                        seen.add(st.id)
                        pos, d = line.project((st.lon, st.lat))
                        s.add(RouteStop(route_id=r.id, stop_id=st.id, pos=pos, snap_distance_m=d))
                for c in rp.get("conditions") or []:
                    s.add(Segment(route_id=r.id, from_pos=c["fromPos"], to_pos=c["toPos"],
                                  congestion_likelihood=c.get("congestionLikelihood"),
                                  speed_factor_when_congested=c.get("speedFactorWhenCongested"),
                                  hold_ticks_min=c.get("holdTicksMin"), hold_ticks_max=c.get("holdTicksMax"),
                                  notes=str(c.get("notes") or "")[:500], created_by=who, updated_by=who))
            s.flush()
            for bp in pkg.get("buses") or []:
                r = s.scalars(select(Route).where(Route.code == bp["routeCode"])).first()
                b = s.scalars(select(Bus).where(Bus.code == bp["busCode"])).first()
                if b is None:
                    b = Bus(code=bp["busCode"], created_by=who)
                    s.add(b)
                b.route_id, b.active, b.queue_order, b.updated_by = r.id, bp.get("active", True), bp.get("queueOrder", 1), who
                if bp.get("overrides") is not None:
                    b.overrides = self._clean_overrides(bp["overrides"])
            s.add(AuditEntry(author=who, action="import", entity="network", summary=(
                f"Imported a network file ({mode}): {counts['stops']} stops, {counts['routes']} routes, "
                f"{counts['buses']} buses")))
        return {"ok": True, "imported": counts, "warnings": warnings}


def mask_url(url: str) -> str:
    """Database URL with the password replaced, for logs and the UI."""
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001 - not a URL SQLAlchemy understands: show nothing rather than risk a secret
        return "***"


def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    dbapi_conn.execute("PRAGMA foreign_keys=ON")
    dbapi_conn.execute("PRAGMA journal_mode=WAL")
