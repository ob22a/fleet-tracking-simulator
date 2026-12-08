"""FastAPI application: REST API under /api/v1, live stream on /ws/live, and the built UI on /."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from .. import __version__
from ..config import ConfigError, ConfigManager
from ..config.schema import json_schema
from ..errors import ProblemError, invalid, violation
from ..paths import DEFAULT_CONFIG, REPO_ROOT, UI_DIST
from ..publisher import publish_network
from ..runner import SimRunner
from ..store import NetworkStore, mask_url
from . import schemas as S


def _problem(exc: ProblemError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status, media_type="application/problem+json")


def redact_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Copy of a config dict that is safe to show to anyone who can open the UI: no tokens, no database password."""
    out = copy.deepcopy(cfg)
    if isinstance(out.get("ingest"), dict) and out["ingest"].get("token"):
        out["ingest"]["token"] = "***"
    if isinstance(out.get("server"), dict) and out["server"].get("adminToken"):
        out["server"]["adminToken"] = "***"
    if isinstance(out.get("store"), dict) and out["store"].get("url"):
        out["store"]["url"] = mask_url(out["store"]["url"])
    return out


def create_app(config_path: str | Path | None = DEFAULT_CONFIG, *, store_url: str | None = None,
               transport: httpx.AsyncBaseTransport | None = None, run_loop: bool = True,
               ui_dist: Path | None = UI_DIST, config_overrides: dict[str, Any] | None = None) -> FastAPI:
    cfgm = ConfigManager(config_path)
    if config_overrides:
        cfgm.patch(config_overrides)
    cfg = cfgm.config
    base_dir = Path(config_path).resolve().parent.parent if config_path else REPO_ROOT
    store = NetworkStore(store_url or cfg.store.url, base_dir=base_dir, snap_max_m=cfg.curation.stop_snap_max_meters,
                         dedup_threshold_m=cfg.curation.dedup_mean_distance_meters)
    runner = SimRunner(cfgm, store, transport)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if run_loop:
            await runner.start()
        try:
            yield
        finally:
            await runner.stop()

    app = FastAPI(title="Velocity Bus simulator API", version=__version__, lifespan=lifespan,
                  description="Curation, control and config API of the simulator, used by its own web UI. "
                              "Passengers and Flutter never call it. Errors are application/problem+json.")
    app.state.runner, app.state.store, app.state.cfgm = runner, store, cfgm

    @app.exception_handler(ProblemError)
    async def _problem_handler(_: Request, exc: ProblemError) -> JSONResponse:
        return _problem(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        v = [violation(".".join(str(x) for x in e["loc"] if x != "body"), e["msg"]) for e in exc.errors()]
        return _problem(invalid("The request body is not valid.", v))

    # ------------------------------------------------------------ dependencies
    def author(x_author: str | None = Header(None, alias="X-Author", description="Who is making the change.")) -> str:
        name = unquote(x_author or "").strip()  # the UI percent-encodes names that are not Latin-1
        name = "".join(ch for ch in name if ch.isprintable())
        return name[:80] if name else cfgm.config.curation.author

    def admin(x_admin_token: str | None = Header(None, alias="X-Admin-Token")) -> None:
        tok = cfgm.config.server.admin_token
        if tok and x_admin_token != tok:
            raise ProblemError(401, "Unauthorized", "Missing or wrong X-Admin-Token.")

    def run(fn: Any, *a: Any) -> Any:
        return asyncio.to_thread(fn, *a)

    api = APIRouter(prefix="/api/v1")
    w = [Depends(admin)]

    async def _changed(by: str | None = None) -> None:
        await runner.reload_network(by=by)

    # ---------------------------------------------------------------- meta
    @api.get("/health", tags=["meta"])
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @api.get("/meta", tags=["meta"])
    async def meta() -> dict[str, Any]:
        c = cfgm.config
        return {"version": __version__, "instance": c.ingest.simulator_instance, "measureUnit": "fraction",
                "map": c.map.model_dump(by_alias=True), "author": c.curation.author,
                "store": "postgresql" if store.url.startswith("postgres") else "sqlite",
                "snapMaxM": c.curation.stop_snap_max_meters, "adminTokenRequired": bool(c.server.admin_token),
                "networkRevision": await run(store.revision)}

    # --------------------------------------------------------------- stops
    @api.get("/stops", tags=["network"])
    async def list_stops() -> list[dict[str, Any]]:
        return await run(store.list_stops)

    @api.post("/stops", tags=["network"], status_code=201, dependencies=w)
    async def create_stop(body: S.StopIn, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.create_stop, body.model_dump(), who)
        await _changed(who)
        return out

    @api.get("/stops/{key}", tags=["network"])
    async def get_stop(key: str) -> dict[str, Any]:
        return await run(store.get_stop, key)

    @api.patch("/stops/{key}", tags=["network"], dependencies=w)
    async def update_stop(key: str, body: S.StopPatch, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.update_stop, key, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.delete("/stops/{key}", tags=["network"], status_code=204, dependencies=w)
    async def delete_stop(key: str, who: str = Depends(author)) -> Response:
        await run(store.delete_stop, key, who)
        await _changed(who)
        return Response(status_code=204)

    # -------------------------------------------------------------- routes
    @api.get("/routes", tags=["network"])
    async def list_routes() -> list[dict[str, Any]]:
        return await run(store.list_routes)

    @api.get("/routes/next-code", tags=["network"])
    async def next_route_code() -> dict[str, str]:
        return {"code": await run(store.next_route_code)}

    @api.post("/routes", tags=["network"], status_code=201, dependencies=w,
              responses={409: {"description": "Code taken or near-duplicate path (see duplicateOf)"}})
    async def create_route(body: S.RouteIn, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.create_route, body.model_dump(), who)
        await _changed(who)
        return out

    @api.post("/routes/check", tags=["network"])
    async def check_route(body: S.RouteCheckIn) -> dict[str, Any]:
        """Check a drawn path before saving it: its length and whether it duplicates an existing route."""
        return await run(store.check_route_path, body.coordinates, body.excludeRoute)

    @api.get("/routes/{key}", tags=["network"])
    async def get_route(key: str) -> dict[str, Any]:
        return await run(store.get_route, key)

    @api.patch("/routes/{key}", tags=["network"], dependencies=w)
    async def update_route(key: str, body: S.RoutePatch, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.update_route, key, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.put("/routes/{key}/stops", tags=["network"], dependencies=w)
    async def set_route_stops(key: str, body: S.RouteStopsIn, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.set_route_stops, key, body.stopIds, who)
        await _changed(who)
        return out

    @api.delete("/routes/{key}", tags=["network"], status_code=204, dependencies=w)
    async def delete_route(key: str, who: str = Depends(author)) -> Response:
        await run(store.delete_route, key, who)
        await _changed(who)
        return Response(status_code=204)

    # ------------------------------------------------------------ segments
    @api.get("/segments", tags=["network"])
    async def list_segments() -> list[dict[str, Any]]:
        return await run(store.list_segments)

    @api.post("/segments", tags=["network"], status_code=201, dependencies=w)
    async def create_segment(body: S.SegmentIn, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.create_segment, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.patch("/segments/{key}", tags=["network"], dependencies=w)
    async def update_segment(key: str, body: S.SegmentPatch, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.update_segment, key, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.delete("/segments/{key}", tags=["network"], status_code=204, dependencies=w)
    async def delete_segment(key: str, who: str = Depends(author)) -> Response:
        await run(store.delete_segment, key, who)
        await _changed(who)
        return Response(status_code=204)

    # --------------------------------------------------------------- buses
    @api.get("/buses", tags=["network"])
    async def list_buses() -> list[dict[str, Any]]:
        return await run(store.list_buses)

    @api.post("/buses", tags=["network"], status_code=201, dependencies=w)
    async def create_buses(body: S.BusIn, who: str = Depends(author)) -> list[dict[str, Any]]:
        out = await run(store.create_buses, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.patch("/buses/{key}", tags=["network"], dependencies=w)
    async def update_bus(key: str, body: S.BusPatch, who: str = Depends(author)) -> dict[str, Any]:
        out = await run(store.update_bus, key, body.model_dump(exclude_unset=True), who)
        await _changed(who)
        return out

    @api.post("/buses/delete", tags=["network"], dependencies=w)
    async def delete_buses(body: S.BusDeleteIn, who: str = Depends(author)) -> dict[str, int]:
        """Remove many buses at once; the simulator reloads the network once instead of per bus."""
        n = await run(store.delete_buses, body.ids, who)
        await _changed(who)
        return {"deleted": n}

    @api.delete("/buses/{key}", tags=["network"], status_code=204, dependencies=w)
    async def delete_bus(key: str, who: str = Depends(author)) -> Response:
        await run(store.delete_bus, key, who)
        await _changed(who)
        return Response(status_code=204)

    # ------------------------------------------------------- network-wide
    @api.get("/network/validate", tags=["network"])
    async def validate() -> dict[str, Any]:
        v = await run(store.validate)
        return {"ok": not any(x["severity"] == "error" for x in v), "violations": v}

    @api.get("/network/export", tags=["network"])
    async def export(includeConditions: bool = Query(False), who: str = Depends(author)) -> JSONResponse:
        c = cfgm.config
        pkg = await run(lambda: store.export_package(fixture_set=c.curation.fixture_set,
                                                     instance=c.ingest.simulator_instance, author=who,
                                                     include_conditions=includeConditions))
        return JSONResponse(pkg, headers={"Content-Disposition": f'attachment; filename="{c.curation.fixture_set}.json"'})

    @api.post("/network/import", tags=["network"], dependencies=w)
    async def import_network(body: S.ImportIn, who: str = Depends(author)) -> dict[str, Any]:
        result = await run(store.import_package, body.package, who, body.mode, body.dryRun)
        if not body.dryRun:
            await _changed(who)
        return result

    @api.post("/network/publish", tags=["network"], dependencies=w)
    async def publish(who: str = Depends(author)) -> dict[str, Any]:
        c = cfgm.config
        problems = [v for v in await run(store.validate) if v["severity"] == "error"]
        if problems:
            raise ProblemError(422, "Network has errors", "Fix these before publishing.", violations=problems)
        pkg = await run(lambda: store.export_package(fixture_set=c.curation.fixture_set,
                                                     instance=c.ingest.simulator_instance, author=who))
        res = await publish_network(c, pkg, transport)
        counts = {"stops": len(pkg["stops"]), "routes": len(pkg["routes"]), "buses": len(pkg["buses"])}
        entry = await run(lambda: store.add_publish(
            author=who, target=res["target"], revision=pkg["package"]["revision"],
            status="ok" if res["ok"] else ("rejected" if res.get("httpStatus") else "failed"),
            http_status=res.get("httpStatus"), counts=counts,
            error=None if res["ok"] else (res.get("error") or json.dumps(res.get("body"))[:500])))
        runner.engine._event("publish", f"{who} published revision {pkg['package']['revision']} to Spring: "
                             f"{'OK' if res['ok'] else 'FAILED'}")
        return {"ok": res["ok"], "httpStatus": res.get("httpStatus"), "response": res.get("body"),
                "error": res.get("error"), "log": entry, "sent": counts}

    @api.get("/network/publish-log", tags=["network"])
    async def publish_log() -> list[dict[str, Any]]:
        return await run(store.publish_log)

    @api.get("/network/audit", tags=["network"])
    async def audit(limit: int = Query(100, ge=1, le=1000), entity: str | None = None,
                    author_: str | None = Query(None, alias="author")) -> list[dict[str, Any]]:
        return await run(store.audit, limit, entity, author_)

    @api.get("/network/contributors", tags=["network"])
    async def contributors() -> list[dict[str, Any]]:
        return await run(store.contributors)

    @api.post("/network/reload", tags=["network"])
    async def reload_network() -> dict[str, Any]:
        await runner.reload_network()
        return runner.state()

    # ----------------------------------------------------------- simulation
    @api.get("/sim/state", tags=["simulation"])
    async def sim_state() -> dict[str, Any]:
        return runner.state()

    @api.post("/sim/start", tags=["simulation"], dependencies=w)
    async def sim_start() -> dict[str, Any]:
        return await runner.set_status("running")

    @api.post("/sim/resume", tags=["simulation"], dependencies=w)
    async def sim_resume() -> dict[str, Any]:
        return await runner.set_status("running")

    @api.post("/sim/pause", tags=["simulation"], dependencies=w)
    async def sim_pause() -> dict[str, Any]:
        return await runner.set_status("paused")

    @api.post("/sim/step", tags=["simulation"], dependencies=w)
    async def sim_step(body: S.StepIn | None = None) -> dict[str, Any]:
        return await runner.step((body or S.StepIn()).ticks)

    @api.post("/sim/reset", tags=["simulation"], dependencies=w)
    async def sim_reset(body: S.ResetIn | None = None) -> dict[str, Any]:
        return await runner.reset((body or S.ResetIn()).seed)

    @api.patch("/sim/speed", tags=["simulation"], dependencies=w)
    async def sim_speed(body: S.SpeedIn) -> dict[str, Any]:
        old = cfgm.config
        cfgm.patch({"simulation": {"timeScale": body.timeScale}})
        await runner.config_changed(old)
        return runner.state()

    @api.get("/sim/buses", tags=["simulation"])
    async def sim_buses() -> list[dict[str, Any]]:
        return runner.engine.bus_views()

    @api.get("/sim/buses/{bus_id}", tags=["simulation"])
    async def sim_bus(bus_id: str) -> dict[str, Any]:
        bus = runner.engine.buses.get(bus_id)
        if bus is None:
            raise ProblemError(404, "bus not running", f"No running bus '{bus_id}'.")
        view = runner.engine.bus_view(bus)
        view["knobs"] = bus.knobs.model_dump(by_alias=True, mode="json")
        view["events"] = [e for e in runner.engine.events if e.get("busId") == bus_id][-20:]
        return view

    @api.post("/sim/buses/{bus_id}/actions", tags=["simulation"], dependencies=w)
    async def bus_action(bus_id: str, body: S.BusAction) -> dict[str, Any]:
        e = runner.engine
        if bus_id not in e.buses:
            raise ProblemError(404, "bus not running", f"No running bus '{bus_id}'.")
        try:
            if body.action == "force_offline":
                e.go_offline(bus_id, body.ticks, reason="forced from the UI")
            elif body.action == "bring_online":
                e.bring_online(bus_id, reason="brought back from the UI")
            elif body.action == "spike_occupancy":
                e.spike_occupancy(bus_id, body.ticks)
            else:
                e.reassign_route(bus_id, body.routeCode)
        except KeyError as exc:
            raise invalid(f"Unknown route {exc}") from exc
        e._refresh_positions()
        await runner.hub.broadcast(e.tick_message())
        for ev in e.drain_events():
            await runner.hub.broadcast(ev)
        return e.bus_view(e.buses[bus_id])

    @api.post("/sim/segments/{segment_id}/actions", tags=["simulation"], dependencies=w)
    async def segment_action(segment_id: str, body: S.SegmentAction) -> dict[str, Any]:
        e = runner.engine
        if segment_id not in {s.id for s in e.network.segments()}:
            raise ProblemError(404, "segment not found", segment_id)
        if body.action == "force_congested":
            e.force_congestion(segment_id, body.ticks)
        else:
            e.clear_congestion(segment_id)
        for ev in e.drain_events():
            await runner.hub.broadcast(ev)
        return {"segments": e.segment_views()}

    @api.get("/sim/events", tags=["simulation"])
    async def sim_events(limit: int = Query(200, ge=1, le=2000)) -> list[dict[str, Any]]:
        return list(runner.engine.events)[-limit:]

    @api.get("/ingest/status", tags=["simulation"])
    async def ingest_status() -> dict[str, Any]:
        return dict(runner.publisher.status)

    # --------------------------------------------------------------- config
    def _config_view() -> dict[str, Any]:
        return {"effective": redact_config(cfgm.config.model_dump(by_alias=True, mode="json")), "origins": cfgm.origins(),
                "runtime": redact_config(cfgm.runtime), "path": str(cfgm.path) if cfgm.path else None,
                "unsaved": bool(cfgm.runtime)}

    @api.get("/config", tags=["config"])
    async def get_config() -> dict[str, Any]:
        return _config_view()

    @api.get("/config/schema", tags=["config"])
    async def get_config_schema() -> dict[str, Any]:
        return json_schema()

    @api.patch("/config", tags=["config"], dependencies=w)
    async def patch_config(changes: dict[str, Any]) -> dict[str, Any]:
        old = cfgm.config
        try:
            cfgm.patch(changes)
        except ValidationError as exc:
            raise invalid("Config change rejected.", [violation(".".join(map(str, e["loc"])), e["msg"])
                                                      for e in exc.errors()]) from exc
        except ConfigError as exc:
            raise invalid("Config change rejected.", [violation("config", str(exc))]) from exc
        await runner.config_changed(old)
        return _config_view()

    @api.post("/config/reload", tags=["config"], dependencies=w)
    async def reload_config() -> dict[str, Any]:
        old = cfgm.config
        try:
            cfgm.reload()
        except ValidationError as exc:
            raise invalid("Config file is invalid.", [violation(".".join(map(str, e["loc"])), e["msg"])
                                                      for e in exc.errors()]) from exc
        except ConfigError as exc:
            raise invalid("Config file is invalid.", [violation("config", str(exc))]) from exc
        await runner.config_changed(old)
        return _config_view()

    @api.post("/config/save", tags=["config"], dependencies=w)
    async def save_config() -> dict[str, Any]:
        await run(cfgm.save)
        return _config_view()

    @api.post("/config/discard", tags=["config"], dependencies=w)
    async def discard_config() -> dict[str, Any]:
        old = cfgm.config
        cfgm.clear_runtime()
        await runner.config_changed(old)
        return _config_view()

    app.include_router(api)

    # ------------------------------------------------------------ websocket
    @app.websocket("/ws/live")
    async def live(ws: WebSocket) -> None:
        await ws.accept()
        e = runner.engine
        await ws.send_text(json.dumps({"type": "hello", "seed": e.seed, "tickSeconds": e.dt,
                                       "timeScale": cfgm.config.simulation.time_scale,
                                       "simTime": e.tick_message()["simTime"], "status": runner.status,
                                       "networkRevision": e.network.revision}))
        await ws.send_text(json.dumps(e.tick_message()))
        await ws.send_text(json.dumps(runner.status_message()))
        runner.hub.clients.add(ws)
        try:
            while True:
                msg = await ws.receive_text()
                if '"ping"' in msg:
                    await ws.send_text('{"type":"pong"}')
        except WebSocketDisconnect:
            pass
        finally:
            runner.hub.clients.discard(ws)

    # -------------------------------------------------------------- web UI
    if ui_dist is not None and (ui_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=ui_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            f = ui_dist / path
            if path and f.is_file() and ui_dist in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(ui_dist / "index.html")

    return app
