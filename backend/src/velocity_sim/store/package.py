"""Check a network package (an export, a backup or a hand-written file) before anything is imported.

The checks are strict on purpose: an import is all or nothing, and every problem is reported at once with
where it is in the file (``routes[2].geometry``), so a person can fix the file in one go.
"""

from __future__ import annotations

import math
from typing import Any

from ..geo import Polyline

MIN_ROUTE_LENGTH_M = 50.0
MAX_STOPS = 5000
MAX_ROUTES = 1000
MAX_BUSES = 10000
MAX_POINTS = 20000
MAX_CODE = 32
MAX_BUS_CODE = 64
MAX_NAME = 200
_COLOR_CHARS = set("0123456789abcdefABCDEF")


class PackageReport:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []

    def error(self, where: str, message: str) -> None:
        if len(self.errors) < 200:
            self.errors.append({"where": where, "message": message})

    def warn(self, where: str, message: str) -> None:
        if len(self.warnings) < 200:
            self.warnings.append({"where": where, "message": message})

    def as_violations(self) -> list[dict[str, str]]:
        return ([{"code": "package.invalid", "severity": "error", "entity": "package", "message": f"{e['where']}: {e['message']}"}
                 for e in self.errors] +
                [{"code": "package.warning", "severity": "warning", "entity": "package", "message": f"{w['where']}: {w['message']}"}
                 for w in self.warnings])


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _code(rep: PackageReport, where: str, value: Any, max_len: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        rep.error(where, "needs a non-empty text code")
        return None
    if value != value.strip():
        rep.error(where, f"'{value}' has leading or trailing spaces")
        return None
    if len(value) > max_len:
        rep.error(where, f"is longer than {max_len} characters")
        return None
    if any(ch.isspace() and ch != " " for ch in value) or any(ord(ch) < 32 for ch in value):
        rep.error(where, "contains tabs, line breaks or control characters")
        return None
    return value


def _name(rep: PackageReport, where: str, value: Any) -> None:
    if value is not None and (not isinstance(value, str) or len(value) > MAX_NAME):
        rep.error(where, f"must be text of at most {MAX_NAME} characters")


def check_package(pkg: Any, *, existing_stop_codes: set[str] = frozenset(),  # type: ignore[assignment]
                  existing_route_codes: set[str] = frozenset(), mode: str = "merge") -> PackageReport:  # type: ignore[assignment]
    """Validate ``pkg``. With mode=merge, stops and routes already in the database may be referenced."""
    rep = PackageReport()
    if not isinstance(pkg, dict):
        rep.error("file", "must be a JSON object with 'stops', 'routes' and 'buses' lists")
        return rep
    if not any(k in pkg for k in ("stops", "routes", "buses")):
        rep.error("file", "has none of 'stops', 'routes' or 'buses'; is this a network export?")
        return rep
    meta = pkg.get("package")
    if meta is not None:
        if not isinstance(meta, dict):
            rep.error("package", "must be an object")
        elif meta.get("measureUnit", "fraction") != "fraction":
            rep.error("package.measureUnit", "only 'fraction' is supported")
    lists: dict[str, list[Any]] = {}
    for key, limit in (("stops", MAX_STOPS), ("routes", MAX_ROUTES * 2), ("buses", MAX_BUSES)):
        v = pkg.get(key, [])
        if v is None:
            v = []
        if not isinstance(v, list):
            rep.error(key, "must be a list")
            v = []
        elif len(v) > limit:
            rep.error(key, f"has {len(v)} entries; the limit is {limit}")
            v = []
        lists[key] = v
    keep_existing = mode == "merge"

    stop_codes: set[str] = set()
    for i, sp in enumerate(lists["stops"]):
        w = f"stops[{i}]"
        if not isinstance(sp, dict):
            rep.error(w, "must be an object")
            continue
        code = _code(rep, f"{w}.code", sp.get("code"), MAX_BUS_CODE)
        if code is not None:
            if code in stop_codes:
                rep.error(f"{w}.code", f"stop code '{code}' appears twice")
            stop_codes.add(code)
        _name(rep, f"{w}.name", sp.get("name"))
        loc = sp.get("location")
        if not isinstance(loc, dict) or not _num(loc.get("lat")) or not _num(loc.get("lon")):
            rep.error(f"{w}.location", "needs numeric 'lat' and 'lon'")
        elif not (-90 <= loc["lat"] <= 90 and -180 <= loc["lon"] <= 180):
            rep.error(f"{w}.location", f"lat {loc['lat']}, lon {loc['lon']} is not on Earth")
        if "isTerminus" in sp and not isinstance(sp["isTerminus"], bool):
            rep.error(f"{w}.isTerminus", "must be true or false")
        if sp.get("provenance", "CURATED") not in ("CURATED", "SYNTHETIC_BOOTSTRAP"):
            rep.error(f"{w}.provenance", "must be CURATED or SYNTHETIC_BOOTSTRAP")
    known_stops = stop_codes | (set(existing_stop_codes) if keep_existing else set())

    outbound: dict[str, int] = {}
    inbound_only: dict[str, int] = {}
    for i, rp in enumerate(lists["routes"]):
        w = f"routes[{i}]"
        if not isinstance(rp, dict):
            rep.error(w, "must be an object")
            continue
        code = _code(rep, f"{w}.code", rp.get("code"), MAX_CODE)
        direction = rp.get("direction", "outbound")
        if direction not in ("outbound", "inbound"):
            rep.error(f"{w}.direction", "must be 'outbound' or 'inbound'")
            continue
        if code is None:
            continue
        if direction == "inbound":
            inbound_only.setdefault(code, i)
            continue
        if code in outbound:
            rep.error(f"{w}.code", f"route '{code}' has two outbound records")
            continue
        outbound[code] = i
        _name(rep, f"{w}.name", rp.get("name"))
        geom = rp.get("geometry")
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        if not isinstance(coords, list) or len(coords) < 2:
            rep.error(f"{w}.geometry", "needs a LineString with at least two [lon, lat] points")
        elif len(coords) > MAX_POINTS:
            rep.error(f"{w}.geometry", f"has {len(coords)} points; the limit is {MAX_POINTS}")
        elif not all(isinstance(c, (list, tuple)) and len(c) >= 2 and _num(c[0]) and _num(c[1]) for c in coords):
            rep.error(f"{w}.geometry", "every point must be [lon, lat] numbers")
        elif not all(-180 <= c[0] <= 180 and -90 <= c[1] <= 90 for c in coords):
            rep.error(f"{w}.geometry", "has a point outside lon -180..180 / lat -90..90 (is it [lat, lon] instead of [lon, lat]?)")
        else:
            try:
                length = Polyline([(c[0], c[1]) for c in coords]).length_m
            except ValueError as exc:
                rep.error(f"{w}.geometry", str(exc))
            else:
                if length < MIN_ROUTE_LENGTH_M:
                    rep.error(f"{w}.geometry", f"is only {length:.0f} m long; a route needs at least {MIN_ROUTE_LENGTH_M:.0f} m")
        color = rp.get("color")
        if color is not None and not (isinstance(color, str) and len(color) == 7 and color[0] == "#"
                                      and set(color[1:]) <= _COLOR_CHARS):
            rep.error(f"{w}.color", "must look like #2563eb")
        rstops = rp.get("stops", [])
        if not isinstance(rstops, list):
            rep.error(f"{w}.stops", "must be a list")
        else:
            for j, rs in enumerate(rstops):
                sc = rs.get("stopCode") if isinstance(rs, dict) else None
                if not isinstance(sc, str):
                    rep.error(f"{w}.stops[{j}]", "needs a 'stopCode'")
                elif sc not in known_stops:
                    rep.error(f"{w}.stops[{j}]", f"stop '{sc}' is not in the file" + (" or the database" if keep_existing else ""))
        conds = rp.get("conditions") or []
        if not isinstance(conds, list):
            rep.error(f"{w}.conditions", "must be a list")
            conds = []
        for j, c in enumerate(conds):
            cw = f"{w}.conditions[{j}]"
            if not isinstance(c, dict):
                rep.error(cw, "must be an object")
                continue
            a, b = c.get("fromPos"), c.get("toPos")
            if not (_num(a) and _num(b) and 0 <= a < b <= 1):
                rep.error(cw, "fromPos and toPos must be numbers with 0 <= fromPos < toPos <= 1")
            p = c.get("congestionLikelihood")
            if p is not None and not (_num(p) and 0 <= p < 1):
                rep.error(f"{cw}.congestionLikelihood", "must be at least 0 and below 1")
            f = c.get("speedFactorWhenCongested")
            if f is not None and not (_num(f) and 0 < f <= 1):
                rep.error(f"{cw}.speedFactorWhenCongested", "must be above 0 and at most 1")
            lo, hi = c.get("holdTicksMin"), c.get("holdTicksMax")
            for k, v in (("holdTicksMin", lo), ("holdTicksMax", hi)):
                if v is not None and not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
                    rep.error(f"{cw}.{k}", "must be a whole number of at least 1")
            if isinstance(lo, int) and isinstance(hi, int) and lo > hi:
                rep.error(cw, "holdTicksMin must not be above holdTicksMax")
    for code, i in inbound_only.items():
        if code not in outbound:
            rep.warn(f"routes[{i}]", f"route '{code}' only has an inbound record; its reversed path is used as outbound")
    known_routes = set(outbound) | set(inbound_only) | (set(existing_route_codes) if keep_existing else set())

    bus_codes: set[str] = set()
    for i, bp in enumerate(lists["buses"]):
        w = f"buses[{i}]"
        if not isinstance(bp, dict):
            rep.error(w, "must be an object")
            continue
        code = _code(rep, f"{w}.busCode", bp.get("busCode"), MAX_BUS_CODE)
        if code is not None:
            if code in bus_codes:
                rep.error(f"{w}.busCode", f"bus code '{code}' appears twice")
            bus_codes.add(code)
        rc = bp.get("routeCode")
        if not isinstance(rc, str) or rc not in known_routes:
            rep.error(f"{w}.routeCode", f"route '{rc}' is not in the file" + (" or the database" if keep_existing else ""))
        if "active" in bp and not isinstance(bp["active"], bool):
            rep.error(f"{w}.active", "must be true or false")
        q = bp.get("queueOrder")
        if q is not None and not (isinstance(q, int) and not isinstance(q, bool)):
            rep.error(f"{w}.queueOrder", "must be a whole number")
        if bp.get("overrides") is not None and not isinstance(bp["overrides"], dict):
            rep.error(f"{w}.overrides", "must be an object of bus knobs")
    if not rep.errors and not (lists["stops"] or lists["routes"] or lists["buses"]):
        rep.warn("file", "is empty: nothing to import")
    return rep


def outbound_records(pkg: dict[str, Any]) -> list[dict[str, Any]]:
    """One record per route: the outbound one, or a reversed inbound one when the file has only that."""
    out: dict[str, dict[str, Any]] = {}
    inbound: dict[str, dict[str, Any]] = {}
    for rp in pkg.get("routes") or []:
        if rp.get("direction", "outbound") == "outbound":
            out.setdefault(rp["code"], rp)
        else:
            inbound.setdefault(rp["code"], rp)
    for code, rp in inbound.items():
        if code not in out:
            rev = dict(rp)
            rev["geometry"] = {"type": "LineString", "coordinates": list(reversed(rp["geometry"]["coordinates"]))}
            rev["direction"] = "outbound"
            out[code] = rev
    return list(out.values())
