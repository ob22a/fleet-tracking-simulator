"""Request bodies of the simulator REST API (also documented in contracts/simulator-api.openapi.json)."""

from __future__ import annotations

import unicodedata
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def _plain_code(value: str) -> str:
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in value):
        raise ValueError("must not contain tabs, line breaks or other control characters")
    return value


def _tidy_text(value: str) -> str:
    # Line breaks and invisible control characters in names are turned into spaces.
    return " ".join("".join(" " if unicodedata.category(ch) in ("Cc", "Cf") and ch != "\u200d" else ch
                            for ch in value).split())


Code = Annotated[str, AfterValidator(_plain_code)]
Text = Annotated[str, AfterValidator(_tidy_text)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StopIn(_In):
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    name: Text | None = Field(None, max_length=200)
    code: Code | None = Field(None, max_length=64, description="Generated from the name when empty.")
    isTerminus: bool = False
    attachToRoutes: bool = Field(True, description="Attach to every route that passes within stopSnapMaxMeters.")


class StopPatch(_In):
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    name: Text | None = Field(None, max_length=200)
    code: Code | None = Field(None, max_length=64)
    isTerminus: bool | None = None
    version: int | None = Field(None, description="Optimistic concurrency: the version you loaded.")


class RouteIn(_In):
    coordinates: list[list[float]] = Field(..., min_length=2, max_length=20000, description="[[lon, lat], ...] start -> end")
    code: Code | None = Field(None, max_length=32, description="Next free R<n> when empty.")
    name: Text | None = Field(None, max_length=200)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$", description="#rrggbb")
    createTermini: bool = Field(True, description="Create terminus stops at both ends when none is near.")
    startName: Text | None = Field(None, max_length=200)
    endName: Text | None = Field(None, max_length=200)
    attachStops: Literal["auto"] | list[str] = Field("auto", description="'auto' = all stops near the path.")
    force: bool = Field(False, description="Save even if a near-identical path exists.")


class RouteCheckIn(_In):
    coordinates: list[list[float]] = Field(..., min_length=2, max_length=20000)
    excludeRoute: str | None = Field(None, description="Id or code of the route being edited (not its own duplicate).")


class RoutePatch(_In):
    coordinates: list[list[float]] | None = Field(None, min_length=2, max_length=20000)
    code: Code | None = Field(None, max_length=32)
    name: Text | None = Field(None, max_length=200)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$", description="#rrggbb")
    attachStops: Literal["auto", "keep"] = "keep"
    force: bool = False
    version: int | None = None


class RouteStopsIn(_In):
    stopIds: list[str] = Field(..., description="Stop ids or codes; order is computed from the geometry.")


class SegmentIn(_In):
    routeId: str | None = None
    routeCode: str | None = None
    fromPos: float = Field(..., ge=0, le=1)
    toPos: float = Field(..., ge=0, le=1)
    congestionLikelihood: float | None = Field(None, ge=0, lt=1)
    speedFactorWhenCongested: float | None = Field(None, gt=0, le=1)
    holdTicksMin: int | None = Field(None, ge=1)
    holdTicksMax: int | None = Field(None, ge=1)
    notes: str = Field("", max_length=2000)


class SegmentPatch(_In):
    fromPos: float | None = Field(None, ge=0, le=1)
    toPos: float | None = Field(None, ge=0, le=1)
    congestionLikelihood: float | None = Field(None, ge=0, lt=1)
    speedFactorWhenCongested: float | None = Field(None, gt=0, le=1)
    holdTicksMin: int | None = Field(None, ge=1)
    holdTicksMax: int | None = Field(None, ge=1)
    notes: str | None = Field(None, max_length=2000)
    version: int | None = None


class BusIn(_In):
    routeId: str | None = None
    routeCode: str | None = None
    count: int = Field(1, ge=1, le=200, description="Create this many buses at once.")
    prefix: Code | None = Field(None, max_length=40, description="Code prefix; codes become <prefix>-01, -02, ...")
    code: Code | None = Field(None, max_length=64, description="Exact code (only with count=1).")
    queueOrder: int | None = None
    overrides: dict[str, Any] | None = Field(None, description="Per-bus knobs, e.g. {\"baseSpeedMps\": 6}.")
    active: bool = True


class BusDeleteIn(_In):
    ids: list[str] = Field(..., min_length=1, max_length=10000, description="Bus ids or codes.")


class BusPatch(_In):
    routeId: str | None = None
    routeCode: str | None = None
    queueOrder: int | None = None
    overrides: dict[str, Any] | None = None
    active: bool | None = None
    version: int | None = None


class BusAction(_In):
    action: Literal["force_offline", "bring_online", "spike_occupancy", "reassign_route"]
    ticks: int | None = Field(None, ge=1, description="Duration for force_offline / spike_occupancy.")
    routeCode: str | None = Field(None, description="Target route for reassign_route (null cancels).")


class SegmentAction(_In):
    action: Literal["force_congested", "clear"]
    ticks: int | None = Field(None, ge=1)


class StepIn(_In):
    ticks: int = Field(1, ge=1, le=1000)


class ResetIn(_In):
    seed: int | None = Field(None, ge=-(2**53 - 1), le=2**53 - 1, description="Must fit in a JavaScript number.")


class SpeedIn(_In):
    timeScale: float = Field(..., gt=0, le=100)


class ImportIn(_In):
    package: dict[str, Any] = Field(..., description="A network file: the same shape as GET /network/export.")
    mode: Literal["merge", "replace"] = Field("merge", description="merge = add and update by code; replace = start over.")
    dryRun: bool = Field(False, description="Only check the file and report what would be imported.")
