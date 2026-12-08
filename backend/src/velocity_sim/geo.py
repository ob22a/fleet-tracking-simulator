"""Small, dependency-free geometry helpers for WGS 84 polylines.

Lengths use the haversine formula. Projection of a point onto a line uses a
local equirectangular plane around the point, which is accurate to well under
a meter at city scale. Coordinates are always (lon, lat) tuples here, matching
GeoJSON order; public APIs elsewhere name them explicitly.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence

EARTH_RADIUS_M = 6_371_008.8
LonLat = tuple[float, float]


def haversine_m(a: LonLat, b: LonLat) -> float:
    lon1, lat1 = map(math.radians, a)
    lon2, lat2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def offset_m(p: LonLat, east_m: float, north_m: float) -> LonLat:
    """Move a point by meters east/north (used for GPS noise)."""
    lon, lat = p
    dlat = north_m / EARTH_RADIUS_M
    dlon = east_m / (EARTH_RADIUS_M * math.cos(math.radians(lat)))
    return lon + math.degrees(dlon), lat + math.degrees(dlat)


class Polyline:
    """A LineString with cumulative lengths for fast measure <-> point conversion."""

    def __init__(self, coords: Sequence[Sequence[float]]) -> None:
        pts = [(float(c[0]), float(c[1])) for c in coords]
        # drop consecutive duplicates; they would create zero-length pieces
        cleaned: list[LonLat] = [pts[0]] if pts else []
        for p in pts[1:]:
            if p != cleaned[-1]:
                cleaned.append(p)
        if len(cleaned) < 2:
            raise ValueError("a polyline needs at least two distinct points")
        self.coords = cleaned
        self.cum = [0.0]
        for a, b in zip(cleaned, cleaned[1:], strict=False):
            self.cum.append(self.cum[-1] + haversine_m(a, b))
        self.length_m = self.cum[-1]

    def point_at(self, fraction: float) -> LonLat:
        """Point at a 0..1 fraction of the length (clamped)."""
        f = min(1.0, max(0.0, fraction))
        target = f * self.length_m
        i = min(bisect_right(self.cum, target) - 1, len(self.coords) - 2)
        seg = self.cum[i + 1] - self.cum[i]
        t = 0.0 if seg == 0 else (target - self.cum[i]) / seg
        (x1, y1), (x2, y2) = self.coords[i], self.coords[i + 1]
        return x1 + (x2 - x1) * t, y1 + (y2 - y1) * t

    def bearing_at(self, fraction: float) -> float:
        """Compass bearing (degrees) of the piece containing the fraction."""
        target = min(1.0, max(0.0, fraction)) * self.length_m
        i = min(bisect_right(self.cum, target) - 1, len(self.coords) - 2)
        (lon1, lat1), (lon2, lat2) = self.coords[i], self.coords[i + 1]
        y = math.sin(math.radians(lon2 - lon1)) * math.cos(math.radians(lat2))
        x = math.cos(math.radians(lat1)) * math.sin(math.radians(lat2)) - math.sin(math.radians(lat1)) * math.cos(
            math.radians(lat2)
        ) * math.cos(math.radians(lon2 - lon1))
        return (math.degrees(math.atan2(y, x)) + 360) % 360

    def project(self, p: LonLat) -> tuple[float, float]:
        """Closest point on the line: returns (fraction along line, distance in meters)."""
        lon0, lat0 = p
        kx = math.radians(1) * EARTH_RADIUS_M * math.cos(math.radians(lat0))
        ky = math.radians(1) * EARTH_RADIUS_M
        best = (math.inf, 0.0)
        for i, (a, b) in enumerate(zip(self.coords, self.coords[1:], strict=False)):
            ax, ay = (a[0] - lon0) * kx, (a[1] - lat0) * ky
            bx, by = (b[0] - lon0) * kx, (b[1] - lat0) * ky
            dx, dy = bx - ax, by - ay
            seg2 = dx * dx + dy * dy
            t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
            cx, cy = ax + dx * t, ay + dy * t
            d = math.hypot(cx, cy)
            if d < best[0]:
                along = self.cum[i] + (self.cum[i + 1] - self.cum[i]) * t
                best = (d, along)
        return (best[1] / self.length_m if self.length_m else 0.0), best[0]

    def sample(self, step_m: float = 10.0) -> list[LonLat]:
        n = max(2, int(self.length_m / step_m) + 1)
        return [self.point_at(i / (n - 1)) for i in range(n)]

    def reversed(self) -> Polyline:
        return Polyline(list(reversed(self.coords)))


def path_similarity(a: Polyline, b: Polyline, step_m: float = 10.0) -> tuple[float, float]:
    """(symmetric mean distance in meters, length ratio <= 1). Direction-agnostic."""
    d_ab = sum(b.project(p)[1] for p in a.sample(step_m)) / len(a.sample(step_m))
    d_ba = sum(a.project(p)[1] for p in b.sample(step_m)) / len(b.sample(step_m))
    ratio = min(a.length_m, b.length_m) / max(a.length_m, b.length_m)
    return max(d_ab, d_ba), ratio


def is_duplicate_path(a: Polyline, b: Polyline, threshold_m: float, min_length_ratio: float = 0.8) -> bool:
    mean_d, ratio = path_similarity(a, b)
    return mean_d <= threshold_m and ratio >= min_length_ratio
