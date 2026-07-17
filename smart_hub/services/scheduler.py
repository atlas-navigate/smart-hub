"""Persistent alarm, timer, reminder, and automation runner."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta

from smart_hub.db import Database
from smart_hub.models import Task
from smart_hub.services.home_assistant import HomeAssistantService
from smart_hub.time_utils import UTC

LOGGER = logging.getLogger(__name__)


class SchedulerService:
    def __init__(self, db: Database, home_assistant: HomeAssistantService):
        self.db = db
        self.home_assistant = home_assistant
        self._runner: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._runner is None:
            self._runner = asyncio.create_task(self._run(), name="smart-hub-scheduler")

    async def stop(self) -> None:
        if self._runner is not None:
            self._runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None

    async def _run(self) -> None:
        while True:
            try:
                for task in self.db.claim_due_tasks(datetime.now(UTC)):
                    await self._fire(task)
                self.db.prune_alerts(datetime.now(UTC) - timedelta(days=7))
            except Exception:
                LOGGER.exception("Scheduler iteration failed")
            await asyncio.sleep(1)

    async def _fire(self, task: Task) -> None:
        message = task.action.message or task.title
        self.db.create_alert(task.id, task.title, message)
        settings = self.db.get_settings().home_assistant
        try:
            if task.action.type == "notification":
                await self.home_assistant.send_notifications(
                    settings,
                    title=task.title,
                    message=message,
                    services=task.action.notify_services,
                )
            elif task.action.type == "home_assistant_service":
                await self.home_assistant.call_service(
                    settings,
                    task.action.service,
                    data=task.action.data,
                    target=task.action.target,
                )
        except Exception:
            LOGGER.exception("Action failed for task %s", task.id)
