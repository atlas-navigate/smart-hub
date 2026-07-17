"""Home Assistant REST bridge for calendar, notifications, control, and Assist."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from smart_hub.models import HomeAssistantSettings


class HomeAssistantNotConfigured(RuntimeError):
    pass


class HomeAssistantService:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    @staticmethod
    def _headers(settings: HomeAssistantSettings) -> dict[str, str]:
        if not settings.url or not settings.token:
            raise HomeAssistantNotConfigured("Home Assistant URL and token are required")
        return {
            "Authorization": f"Bearer {settings.token}",
            "Content-Type": "application/json",
        }

    async def test_connection(self, settings: HomeAssistantSettings) -> dict[str, Any]:
        response = await self.client.get(f"{settings.url}/api/", headers=self._headers(settings))
        response.raise_for_status()
        return {"ok": True, "message": response.json().get("message", "API connected")}

    async def get_calendar_events(
        self,
        settings: HomeAssistantSettings,
        start: datetime,
        end: datetime,
    ) -> dict[str, Any]:
        if not settings.calendar_entities:
            return {"configured": False, "events": [], "errors": []}
        responses = await asyncio.gather(
            *(
                self._get_calendar(settings, entity_id, start, end)
                for entity_id in settings.calendar_entities
            ),
            return_exceptions=True,
        )
        events: list[dict[str, Any]] = []
        errors: list[str] = []
        for entity_id, result in zip(settings.calendar_entities, responses, strict=True):
            if isinstance(result, Exception):
                errors.append(f"{entity_id}: {type(result).__name__}")
            else:
                events.extend(result)
        events.sort(key=lambda item: item.get("start", ""))
        return {"configured": True, "events": events, "errors": errors}

    async def _get_calendar(
        self,
        settings: HomeAssistantSettings,
        entity_id: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        response = await self.client.get(
            f"{settings.url}/api/calendars/{quote(entity_id, safe='')}",
            headers=self._headers(settings),
            params={"start": start.isoformat(), "end": end.isoformat()},
        )
        response.raise_for_status()
        return [self._normalize_calendar_event(item, entity_id) for item in response.json()]

    @staticmethod
    def _normalize_calendar_event(item: dict[str, Any], entity_id: str) -> dict[str, Any]:
        start = item.get("start", {})
        end = item.get("end", {})
        if isinstance(start, dict):
            start_value = start.get("dateTime") or start.get("date") or ""
            all_day = "date" in start and "dateTime" not in start
        else:
            start_value = start
            all_day = len(str(start)) == 10
        end_value = end.get("dateTime") or end.get("date") or "" if isinstance(end, dict) else end
        return {
            "calendar": entity_id,
            "title": item.get("summary") or item.get("message") or "Untitled event",
            "description": item.get("description") or "",
            "location": item.get("location") or "",
            "start": start_value,
            "end": end_value,
            "all_day": all_day,
        }

    async def call_service(
        self,
        settings: HomeAssistantSettings,
        service: str,
        data: dict[str, Any] | None = None,
        target: dict[str, Any] | None = None,
    ) -> Any:
        if "." not in service:
            raise ValueError("service must look like domain.service")
        domain, name = service.split(".", 1)
        payload = dict(data or {})
        if target:
            payload.update(target)
        response = await self.client.post(
            f"{settings.url}/api/services/{quote(domain)}/{quote(name)}",
            headers=self._headers(settings),
            json=payload,
        )
        response.raise_for_status()
        return response.json()

    async def send_notifications(
        self,
        settings: HomeAssistantSettings,
        title: str,
        message: str,
        services: list[str] | None = None,
    ) -> list[Any]:
        targets = services or settings.notify_services
        if not targets:
            return []
        return await asyncio.gather(
            *(
                self.call_service(
                    settings,
                    service,
                    data={"title": title, "message": message},
                )
                for service in targets
            ),
            return_exceptions=True,
        )

    async def process_conversation(
        self, settings: HomeAssistantSettings, text: str
    ) -> dict[str, Any]:
        response = await self.client.post(
            f"{settings.url}/api/conversation/process",
            headers=self._headers(settings),
            json={"text": text, "language": "en"},
        )
        response.raise_for_status()
        return response.json()

    async def discover(self, settings: HomeAssistantSettings) -> dict[str, Any]:
        states_response, services_response = await asyncio.gather(
            self.client.get(f"{settings.url}/api/states", headers=self._headers(settings)),
            self.client.get(f"{settings.url}/api/services", headers=self._headers(settings)),
        )
        states_response.raise_for_status()
        services_response.raise_for_status()
        calendars = [
            {
                "entity_id": item["entity_id"],
                "name": item.get("attributes", {}).get("friendly_name", item["entity_id"]),
            }
            for item in states_response.json()
            if item.get("entity_id", "").startswith("calendar.")
        ]
        notify_services = []
        for domain in services_response.json():
            if domain.get("domain") != "notify":
                continue
            notify_services.extend(f"notify.{name}" for name in (domain.get("services") or {}))
        return {
            "calendars": sorted(calendars, key=lambda item: item["name"].casefold()),
            "notify_services": sorted(notify_services),
        }

    async def publish_sensor(
        self,
        settings: HomeAssistantSettings,
        entity_id: str,
        state: str,
        attributes: dict[str, Any],
    ) -> None:
        response = await self.client.post(
            f"{settings.url}/api/states/{quote(entity_id, safe='.')}",
            headers=self._headers(settings),
            json={"state": state[:255], "attributes": attributes},
        )
        response.raise_for_status()
