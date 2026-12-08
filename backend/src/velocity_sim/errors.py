"""Problem-details errors (RFC 9457) shared by the store and the API."""

from __future__ import annotations

from typing import Any


class ProblemError(Exception):
    def __init__(self, status: int, title: str, detail: str = "", *, violations: list[dict[str, Any]] | None = None,
                 type_: str = "about:blank", **extra: Any) -> None:
        super().__init__(detail or title)
        self.status, self.title, self.detail = status, title, detail
        self.violations = violations
        self.type = type_
        self.extra = extra

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "title": self.title, "status": self.status}
        if self.detail:
            out["detail"] = self.detail
        if self.violations is not None:
            out["violations"] = self.violations
        out.update(self.extra)
        return out


def not_found(entity: str, key: str) -> ProblemError:
    return ProblemError(404, f"{entity} not found", f"No {entity} with id or code '{key}'.", type_="/problems/not-found")


def conflict(detail: str, **extra: Any) -> ProblemError:
    return ProblemError(409, "Conflict", detail, type_="/problems/conflict", **extra)


def invalid(detail: str, violations: list[dict[str, Any]] | None = None) -> ProblemError:
    return ProblemError(422, "Invalid request", detail, violations=violations or [], type_="/problems/validation")


def violation(code: str, message: str, entity: str | None = None, entity_id: str | None = None,
              severity: str = "error") -> dict[str, Any]:
    v: dict[str, Any] = {"code": code, "message": message, "severity": severity}
    if entity:
        v["entity"] = entity
    if entity_id:
        v["entityId"] = entity_id
    return v
