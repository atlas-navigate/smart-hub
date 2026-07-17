"""FastAPI application and appliance runtime."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from smart_hub import __version__
from smart_hub.config import RuntimeConfig
from smart_hub.db import Database
from smart_hub.models import (
    Alert,
    AppSettings,
    PublicAppSettings,
    PublicHomeAssistantSettings,
    PublicMarketSettings,
    PublicSportsSettings,
    Task,
    TaskCreate,
    TaskUpdate,
    TodoCreate,
    TodoItem,
    TodoUpdate,
    VoiceQuery,
)
from smart_hub.services.dashboard import DashboardService
from smart_hub.services.home_assistant import HomeAssistantNotConfigured, HomeAssistantService
from smart_hub.services.market import MarketService
from smart_hub.services.news import NewsService
from smart_hub.services.scheduler import SchedulerService
from smart_hub.services.sports import SportsService
from smart_hub.services.weather import WeatherService
from smart_hub.time_utils import UTC

LOGGER = logging.getLogger(__name__)
# Provider keys can be carried in URLs by legacy APIs. Keep httpx's request-line
# logger from writing those URLs to the appliance journal.
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC_DIR = Path(__file__).parent / "static"


def _update_status(runtime: RuntimeConfig) -> dict[str, Any]:
    result: dict[str, Any] = {
        "enabled": runtime.update_enabled,
        "state": "disabled" if not runtime.update_enabled else "idle",
        "message": (
            "Install Smart Hub with install.sh to enable managed updates"
            if not runtime.update_enabled
            else "Ready to check for updates"
        ),
        "checked_at": None,
        "current_commit": "",
        "available_commit": "",
        "queued": runtime.update_request_path.exists(),
    }
    try:
        saved = json.loads(runtime.update_status_path.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in (
                "state",
                "message",
                "checked_at",
                "current_commit",
                "available_commit",
            ):
                if key in saved:
                    result[key] = saved[key]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    if result["queued"] and result["state"] not in {"checking", "installing"}:
        result["state"] = "queued"
        result["message"] = "The update check is queued"
    return result


def _public_settings(settings: AppSettings) -> PublicAppSettings:
    ha = settings.home_assistant.model_dump()
    token_configured = bool(ha.pop("token", ""))
    sports = settings.sports.model_dump()
    key_configured = bool(sports.pop("api_key", ""))
    market = settings.market.model_dump()
    market_key_configured = bool(market.pop("api_key", ""))
    return PublicAppSettings(
        general=settings.general,
        display=settings.display,
        home_assistant=PublicHomeAssistantSettings(
            **ha, token="", token_configured=token_configured
        ),
        news=settings.news,
        sports=PublicSportsSettings(**sports, api_key="", api_key_configured=key_configured),
        market=PublicMarketSettings(**market, api_key="", api_key_configured=market_key_configured),
    )


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


async def _sensor_sync_loop(dashboard: DashboardService) -> None:
    while True:
        try:
            result = await dashboard.sync_to_home_assistant()
            if result["errors"]:
                LOGGER.warning("Home Assistant module sync had errors: %s", result["errors"])
        except Exception:
            LOGGER.exception("Home Assistant sensor sync failed")
        await asyncio.sleep(300)


def create_app(runtime: RuntimeConfig | None = None) -> FastAPI:
    runtime = runtime or RuntimeConfig.from_env()
    db = Database(runtime.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.initialize()
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(12, connect=5),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        home_assistant = HomeAssistantService(client)
        dashboard = DashboardService(
            db=db,
            weather=WeatherService(client),
            news=NewsService(client),
            sports=SportsService(client),
            market=MarketService(client),
            home_assistant=home_assistant,
        )
        scheduler = SchedulerService(db, home_assistant)
        scheduler.start()
        sync_task = asyncio.create_task(_sensor_sync_loop(dashboard), name="ha-sensor-sync")
        app.state.runtime = runtime
        app.state.db = db
        app.state.dashboard = dashboard
        app.state.home_assistant = home_assistant
        app.state.sports = dashboard.sports
        app.state.weather = dashboard.weather
        try:
            yield
        finally:
            sync_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sync_task
            await scheduler.stop()
            await client.aclose()

    app = FastAPI(
        title="Smart Hub",
        version=__version__,
        description="Local-first smart display and Home Assistant companion.",
        lifespan=lifespan,
    )

    @app.exception_handler(HomeAssistantNotConfigured)
    async def not_configured_handler(_request: Request, exc: HomeAssistantNotConfigured):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "time": datetime.now(UTC).isoformat(),
            "database": str(request.app.state.runtime.database_path),
        }

    @app.get("/api/system/update")
    async def get_update_status(request: Request) -> dict[str, Any]:
        return _update_status(request.app.state.runtime)

    @app.post("/api/system/update", status_code=status.HTTP_202_ACCEPTED)
    async def request_update(request: Request) -> dict[str, Any]:
        runtime: RuntimeConfig = request.app.state.runtime
        if not runtime.update_enabled:
            raise HTTPException(
                status_code=503,
                detail="Managed updates are not enabled; install this device with install.sh",
            )
        try:
            with runtime.update_request_path.open("x", encoding="utf-8") as request_file:
                request_file.write(datetime.now(UTC).isoformat())
        except FileExistsError:
            pass
        except OSError as exc:
            LOGGER.exception("Could not queue a software update")
            raise HTTPException(status_code=503, detail="Could not queue the update check") from exc
        return _update_status(runtime)

    @app.get("/api/settings", response_model=PublicAppSettings)
    async def get_settings(request: Request) -> PublicAppSettings:
        return _public_settings(request.app.state.db.get_settings())

    @app.patch("/api/settings", response_model=PublicAppSettings)
    async def update_settings(request: Request, payload: dict[str, Any]) -> PublicAppSettings:
        db: Database = request.app.state.db
        current = db.get_settings()
        current_data = current.model_dump(mode="json")

        incoming_ha = payload.get("home_assistant", {})
        if incoming_ha.get("token") in (None, "", "••••••••"):
            incoming_ha.pop("token", None)
        incoming_ha.pop("token_configured", None)
        incoming_sports = payload.get("sports", {})
        if incoming_sports.get("api_key") in (None, "", "••••••••"):
            incoming_sports.pop("api_key", None)
        incoming_sports.pop("api_key_configured", None)
        incoming_market = payload.get("market", {})
        if incoming_market.get("api_key") in (None, "", "••••••••"):
            incoming_market.pop("api_key", None)
        incoming_market.pop("api_key_configured", None)
        payload.pop("token_configured", None)
        merged = _deep_merge(current_data, payload)
        try:
            settings = AppSettings.model_validate(merged)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(include_url=False, include_context=False),
            ) from exc
        db.save_settings(settings)
        request.app.state.dashboard.invalidate()
        return _public_settings(settings)

    @app.get("/api/dashboard")
    async def dashboard(request: Request, refresh: bool = False) -> dict[str, Any]:
        return await request.app.state.dashboard.get_dashboard(force=refresh)

    @app.post("/api/dashboard/sync-home-assistant", status_code=status.HTTP_202_ACCEPTED)
    async def sync_dashboard(request: Request) -> dict[str, Any]:
        settings = request.app.state.db.get_settings()
        if not settings.home_assistant.token or not settings.home_assistant.url:
            raise HTTPException(
                status_code=409, detail="Configure the Home Assistant URL and token first"
            )
        if not settings.home_assistant.sync_dashboard_sensors:
            raise HTTPException(
                status_code=409,
                detail="Enable Publish app module entities in Home Assistant settings first",
            )
        result = await request.app.state.dashboard.sync_to_home_assistant()
        if result["errors"]:
            raise HTTPException(
                status_code=502,
                detail=f"Home Assistant rejected {len(result['errors'])} module entities",
            )
        return {"ok": True, **result}

    @app.get("/api/tasks", response_model=list[Task])
    async def list_tasks(request: Request, include_inactive: bool = False) -> list[Task]:
        return request.app.state.db.list_tasks(include_inactive=include_inactive)

    @app.post("/api/tasks", response_model=Task, status_code=status.HTTP_201_CREATED)
    async def create_task(request: Request, payload: TaskCreate) -> Task:
        due_at = payload.due_at
        if due_at is None:
            due_at = datetime.now(UTC) + timedelta(seconds=payload.duration_seconds or 0)
        elif due_at <= datetime.now(UTC) and payload.recurrence.frequency == "none":
            raise HTTPException(status_code=422, detail="due_at must be in the future")
        if payload.recurrence.timezone == "UTC":
            payload.recurrence.timezone = request.app.state.db.get_settings().general.timezone
        return request.app.state.db.create_task(payload, due_at)

    @app.patch("/api/tasks/{task_id}", response_model=Task)
    async def update_task(request: Request, task_id: str, payload: TaskUpdate) -> Task:
        task = request.app.state.db.update_task(task_id, payload)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return task

    @app.delete("/api/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_task(request: Request, task_id: str) -> Response:
        if not request.app.state.db.delete_task(task_id):
            raise HTTPException(status_code=404, detail="Task not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/todos", response_model=list[TodoItem])
    async def list_todos(request: Request, include_completed: bool = True) -> list[TodoItem]:
        return request.app.state.db.list_todos(include_completed=include_completed)

    @app.post("/api/todos", response_model=TodoItem, status_code=status.HTTP_201_CREATED)
    async def create_todo(request: Request, payload: TodoCreate) -> TodoItem:
        return request.app.state.db.create_todo(payload)

    @app.patch("/api/todos/{todo_id}", response_model=TodoItem)
    async def update_todo(request: Request, todo_id: str, payload: TodoUpdate) -> TodoItem:
        todo = request.app.state.db.update_todo(todo_id, payload)
        if todo is None:
            raise HTTPException(status_code=404, detail="To-do item not found")
        return todo

    @app.delete("/api/todos/{todo_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_todo(request: Request, todo_id: str) -> Response:
        if not request.app.state.db.delete_todo(todo_id):
            raise HTTPException(status_code=404, detail="To-do item not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/alerts", response_model=list[Alert])
    async def list_alerts(
        request: Request,
        unacknowledged: bool = False,
        limit: int = Query(default=50, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        return request.app.state.db.list_alerts(unacknowledged, limit)

    @app.post("/api/alerts/{alert_id}/acknowledge", status_code=status.HTTP_204_NO_CONTENT)
    async def acknowledge_alert(request: Request, alert_id: str) -> Response:
        if not request.app.state.db.acknowledge_alert(alert_id):
            raise HTTPException(status_code=404, detail="Alert not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/integrations/home-assistant/test")
    async def test_home_assistant(request: Request) -> dict[str, Any]:
        settings = request.app.state.db.get_settings().home_assistant
        return await request.app.state.home_assistant.test_connection(settings)

    @app.get("/api/integrations/home-assistant/discover")
    async def discover_home_assistant(request: Request) -> dict[str, Any]:
        settings = request.app.state.db.get_settings().home_assistant
        return await request.app.state.home_assistant.discover(settings)

    @app.post("/api/integrations/home-assistant/conversation")
    async def conversation(request: Request, payload: VoiceQuery) -> dict[str, Any]:
        settings = request.app.state.db.get_settings().home_assistant
        return await request.app.state.home_assistant.process_conversation(settings, payload.query)

    @app.post("/api/integrations/home-assistant/test-notification")
    async def test_notification(request: Request) -> dict[str, Any]:
        settings = request.app.state.db.get_settings().home_assistant
        results = await request.app.state.home_assistant.send_notifications(
            settings, "Smart Hub connected", "Phone notifications are working."
        )
        failures = [str(result) for result in results if isinstance(result, Exception)]
        return {"ok": not failures and bool(results), "sent": len(results), "errors": failures}

    @app.get("/api/integrations/sports/search")
    async def search_sports_teams(
        request: Request, q: str = Query(min_length=2, max_length=100)
    ) -> list[dict[str, Any]]:
        settings = request.app.state.db.get_settings().sports
        return await request.app.state.sports.search_teams(q, settings.api_key)

    @app.get("/api/integrations/location/search")
    async def search_locations(
        request: Request, q: str = Query(min_length=2, max_length=120)
    ) -> list[dict[str, Any]]:
        return await request.app.state.weather.search_locations(q)

    @app.post("/api/voice/query")
    async def voice_query(request: Request, payload: VoiceQuery) -> dict[str, Any]:
        if payload.todo_action:
            title = (payload.title or "").strip()
            if not title:
                return {
                    "speech": "Tell me which to-do item you mean.",
                    "category": "productivity_error",
                    "generated_at": datetime.now(UTC).isoformat(),
                }
            if payload.todo_action == "create":
                item = request.app.state.db.create_todo(
                    TodoCreate(
                        title=title,
                        assignee=payload.assignee or "",
                        progress=payload.progress or 0,
                    )
                )
                assignment = f" and assigned it to {item.assignee}" if item.assignee else ""
                return {
                    "speech": f"I added {item.title} to the hub to-do list{assignment}.",
                    "category": "productivity_created",
                    "generated_at": datetime.now(UTC).isoformat(),
                }

            matches = request.app.state.db.list_todos()
            exact = [item for item in matches if item.title.casefold() == title.casefold()]
            partial = [item for item in matches if title.casefold() in item.title.casefold()]
            candidates = exact or partial
            if not candidates:
                return {
                    "speech": f"I could not find {title} on the hub to-do list.",
                    "category": "productivity_not_found",
                    "generated_at": datetime.now(UTC).isoformat(),
                }
            if len(candidates) > 1:
                return {
                    "speech": (
                        f"I found more than one to-do matching {title}. "
                        "Please be more specific."
                    ),
                    "category": "productivity_ambiguous",
                    "generated_at": datetime.now(UTC).isoformat(),
                }
            current = candidates[0]
            if payload.todo_action == "complete":
                changes = TodoUpdate(progress=100)
            elif payload.todo_action == "assign":
                changes = TodoUpdate(assignee=payload.assignee or "")
            else:
                if payload.progress is None:
                    return {
                        "speech": "Tell me the completion percentage to use.",
                        "category": "productivity_error",
                        "generated_at": datetime.now(UTC).isoformat(),
                    }
                changes = TodoUpdate(progress=payload.progress)
            item = request.app.state.db.update_todo(current.id, changes)
            if payload.todo_action == "complete":
                speech = f"I marked {item.title} complete."
            elif payload.todo_action == "assign":
                speech = f"I assigned {item.title} to {item.assignee or 'no one'}."
            else:
                speech = f"I updated {item.title} to {item.progress} percent complete."
            return {
                "speech": speech,
                "category": "productivity_updated",
                "generated_at": datetime.now(UTC).isoformat(),
            }

        if payload.assignee:
            items = [
                item
                for item in request.app.state.db.list_todos(include_completed=False)
                if item.assignee.casefold() == payload.assignee.casefold()
            ]
            speech = (
                f"{payload.assignee} is assigned "
                + "; ".join(
                    f"{item.title}, {item.progress} percent complete" for item in items[:5]
                )
                if items
                else f"I do not have any active to-dos assigned to {payload.assignee}."
            )
            return {
                "speech": speech,
                "category": "productivity_assignee",
                "generated_at": datetime.now(UTC).isoformat(),
            }

        if payload.kind and payload.minutes:
            default_title = "Voice timer" if payload.kind == "timer" else "Reminder"
            title = (payload.title or default_title).strip()
            due_at = datetime.now(UTC) + timedelta(minutes=payload.minutes)
            task_payload = TaskCreate(
                kind=payload.kind,
                title=title,
                due_at=due_at,
                action={"type": "local", "message": title},
            )
            task_payload.recurrence.timezone = request.app.state.db.get_settings().general.timezone
            request.app.state.db.create_task(task_payload, due_at)
            return {
                "speech": f"I set {title} for {payload.minutes} minutes from now.",
                "category": "task_created",
                "generated_at": datetime.now(UTC).isoformat(),
            }
        return await request.app.state.dashboard.voice_answer(payload.query)

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


app = create_app()


def run() -> None:
    runtime = RuntimeConfig.from_env()
    logging.basicConfig(
        level=getattr(logging, runtime.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    uvicorn.run(
        "smart_hub.main:app",
        host=runtime.host,
        port=runtime.port,
        log_level=runtime.log_level,
    )


if __name__ == "__main__":
    run()
