"""Dashboard aggregation, caching, and voice briefing generation."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from smart_hub.db import Database
from smart_hub.models import AppSettings
from smart_hub.services.cache import AsyncTTLCache
from smart_hub.services.home_assistant import HomeAssistantService
from smart_hub.services.market import MarketService
from smart_hub.services.news import NewsService
from smart_hub.services.sports import SportsService
from smart_hub.services.weather import WeatherService
from smart_hub.time_utils import UTC

LOGGER = logging.getLogger(__name__)


class DashboardService:
    def __init__(
        self,
        db: Database,
        weather: WeatherService,
        news: NewsService,
        sports: SportsService,
        market: MarketService,
        home_assistant: HomeAssistantService,
    ) -> None:
        self.db = db
        self.weather = weather
        self.news = news
        self.sports = sports
        self.market = market
        self.home_assistant = home_assistant
        self.cache = AsyncTTLCache()

    def invalidate(self) -> None:
        self.cache.clear()

    async def get_dashboard(self, force: bool = False) -> dict[str, Any]:
        if force:
            self.invalidate()
        settings = self.db.get_settings()
        now = datetime.now(UTC)
        calendar_end = now + timedelta(days=35)

        loaders = {
            "weather": self.cache.get_or_load(
                "weather",
                timedelta(minutes=10),
                lambda: self.weather.get_forecast(settings.general),
            ),
            "news": self.cache.get_or_load(
                "news", timedelta(minutes=10), lambda: self.news.get_headlines(settings.news)
            ),
            "sports": self.cache.get_or_load(
                "sports", timedelta(minutes=3), lambda: self.sports.get_scores(settings.sports)
            ),
            "market": self.cache.get_or_load(
                "market", timedelta(minutes=15), lambda: self.market.get_quotes(settings.market)
            ),
            "calendar": self.cache.get_or_load(
                "calendar",
                timedelta(minutes=5),
                lambda: self.home_assistant.get_calendar_events(
                    settings.home_assistant, now - timedelta(days=1), calendar_end
                ),
            ),
        }
        names = list(loaders)
        results = await asyncio.gather(*loaders.values(), return_exceptions=True)
        sections: dict[str, Any] = {}
        for name, result in zip(names, results, strict=True):
            if isinstance(result, Exception):
                LOGGER.warning("Dashboard provider %s failed: %s", name, result)
                sections[name] = {
                    "configured": self._is_configured(name, settings),
                    "error": str(result),
                    "items": [],
                }
            else:
                sections[name] = result

        todos = self.db.list_todos()
        overall_progress = (
            round(sum(item.progress for item in todos) / len(todos)) if todos else 0
        )
        return {
            "generated_at": now.isoformat(),
            "hub_name": settings.general.hub_name,
            "timezone": settings.general.timezone,
            "clock_format": settings.general.clock_format,
            "display": settings.display.model_dump(),
            **sections,
            "tasks": [task.model_dump(mode="json") for task in self.db.list_tasks()],
            "productivity": {
                "items": [item.model_dump(mode="json") for item in todos],
                "overall_progress": overall_progress,
                "completed_count": sum(item.progress == 100 for item in todos),
                "total_count": len(todos),
                "assignees": sorted({item.assignee for item in todos if item.assignee}),
            },
        }

    async def voice_answer(self, query: str) -> dict[str, Any]:
        dashboard = await self.get_dashboard()
        normalized = query.casefold()
        if any(word in normalized for word in ("headline", "news")):
            headlines = dashboard.get("news", {}).get("headlines", [])[:5]
            speech = (
                "Here are the top headlines. "
                + " ".join(f"{index + 1}: {item['title']}." for index, item in enumerate(headlines))
                if headlines
                else "I don't have any news headlines right now."
            )
            category = "news"
        elif "weather" in normalized or "forecast" in normalized:
            weather = dashboard.get("weather", {})
            current = weather.get("current", {})
            unit = weather.get("temperature_unit", "degrees")
            speech = (
                f"In {weather.get('location', 'your area')}, it is "
                f"{current.get('temperature')} {unit}, {current.get('condition', 'unknown')}. "
                f"It feels like {current.get('feels_like')} {unit}."
                if current
                else "I can't reach the weather service right now."
            )
            category = "weather"
        elif any(word in normalized for word in ("score", "game", "sports")):
            events = dashboard.get("sports", {}).get("events", [])
            completed = [event for event in events if event.get("home_score") is not None][-3:]
            upcoming = [event for event in events if event.get("home_score") is None][:3]
            chosen = completed or upcoming
            speech = (
                " ".join(self._speak_event(event) for event in chosen)
                if chosen
                else "I don't have any team scores configured yet."
            )
            category = "sports"
        elif any(word in normalized for word in ("stock", "market", "share price")):
            quotes = dashboard.get("market", {}).get("quotes", [])
            speech = (
                " ".join(
                    f"{quote['symbol']} is {quote['price']} {quote.get('currency', 'USD')}, "
                    f"{(quote.get('percent_change') or 0):+.2f} percent today."
                    for quote in quotes[:5]
                )
                if quotes
                else "I don't have any market quotes configured right now."
            )
            category = "market"
        elif any(
            phrase in normalized
            for phrase in ("to do", "to-do", "todo", "productivity", "project progress")
        ):
            productivity = dashboard.get("productivity", {})
            items = productivity.get("items", [])
            active = [item for item in items if item.get("progress", 0) < 100]
            speech = (
                f"Your to-do list is {productivity.get('overall_progress', 0)} percent complete. "
                + " ".join(
                    f"{item['title']} is assigned to {item.get('assignee') or 'no one'} "
                    f"and is {item.get('progress', 0)} percent complete."
                    for item in active[:5]
                )
                if items
                else "Your productivity list is empty."
            )
            category = "productivity"
        elif any(word in normalized for word in ("calendar", "schedule", "appointment")):
            events = dashboard.get("calendar", {}).get("events", [])[:5]
            speech = (
                "Your next events are "
                + "; ".join(f"{item['title']} at {item['start']}" for item in events)
                if events
                else "There are no upcoming calendar events on the hub."
            )
            category = "calendar"
        elif any(word in normalized for word in ("timer", "alarm", "reminder")):
            tasks = dashboard.get("tasks", [])[:5]
            speech = (
                "Your next hub items are "
                + "; ".join(f"{item['title']} at {item['due_at']}" for item in tasks)
                if tasks
                else "There are no active timers, alarms, or reminders."
            )
            category = "tasks"
        else:
            speech = (
                "I can report the hub's headlines, weather, sports scores, stock prices, "
                "calendar, productivity, alarms, timers, and reminders."
            )
            category = "help"
        return {"speech": speech, "category": category, "generated_at": dashboard["generated_at"]}

    async def sync_to_home_assistant(
        self, dashboard: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        settings = self.db.get_settings()
        ha = settings.home_assistant
        if not ha.sync_dashboard_sensors or not ha.token:
            return {"published": 0, "errors": [], "skipped": True}
        dashboard = dashboard or await self.get_dashboard()
        weather = dashboard.get("weather", {})
        current_weather = weather.get("current") or {}
        calendar_events = dashboard.get("calendar", {}).get("events", [])
        tasks = dashboard.get("tasks", [])
        headlines = dashboard.get("news", {}).get("headlines", [])
        sports = dashboard.get("sports", {}).get("events", [])
        quotes = dashboard.get("market", {}).get("quotes", [])
        productivity = dashboard.get("productivity", {})
        results = await asyncio.gather(
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_status",
                "online",
                {
                    "friendly_name": "Smart Hub Status",
                    "hub_name": dashboard.get("hub_name", "Smart Hub"),
                    "generated_at": dashboard.get("generated_at"),
                    "dashboard_url": "http://smart-hub.local:8080",
                },
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_weather",
                str(current_weather.get("temperature", "unavailable")),
                {
                    "friendly_name": "Smart Hub Weather",
                    "unit_of_measurement": weather.get("temperature_unit", "°F"),
                    "location": weather.get("location", ""),
                    "current": current_weather,
                    "daily": weather.get("daily", [])[:7],
                },
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_calendar",
                str(len(calendar_events)),
                {
                    "friendly_name": "Smart Hub Calendar",
                    "events": calendar_events[:20],
                },
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_tasks",
                str(len(tasks)),
                {"friendly_name": "Smart Hub Tasks", "items": tasks[:20]},
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_headlines",
                str(len(headlines)),
                {"friendly_name": "Smart Hub Headlines", "headlines": headlines[:10]},
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_sports",
                str(len(sports)),
                {"friendly_name": "Smart Hub Sports", "events": sports[:10]},
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_market",
                str(len(quotes)),
                {"friendly_name": "Smart Hub Market", "quotes": quotes[:6]},
            ),
            self.home_assistant.publish_sensor(
                ha,
                "sensor.smart_hub_productivity",
                str(productivity.get("overall_progress", 0)),
                {
                    "friendly_name": "Smart Hub Productivity",
                    "unit_of_measurement": "%",
                    "completed_count": productivity.get("completed_count", 0),
                    "total_count": productivity.get("total_count", 0),
                    "items": productivity.get("items", [])[:20],
                },
            ),
            return_exceptions=True,
        )
        failures = [type(result).__name__ for result in results if isinstance(result, Exception)]
        return {
            "published": len(results) - len(failures),
            "errors": failures,
            "skipped": False,
        }

    @staticmethod
    def _is_configured(name: str, settings: AppSettings) -> bool:
        if name == "calendar":
            return bool(settings.home_assistant.token and settings.home_assistant.calendar_entities)
        if name == "sports":
            college = settings.sports.college_basketball
            return bool(
                settings.sports.teams or college.mens_division_i or college.womens_division_i
            )
        if name == "news":
            return any(feed.enabled for feed in settings.news.feeds)
        if name == "market":
            return bool(settings.market.symbols)
        return True

    @staticmethod
    def _speak_event(event: dict[str, Any]) -> str:
        if event.get("home_score") is not None:
            return (
                f"{event['away_team']} {event['away_score']}, "
                f"{event['home_team']} {event['home_score']}, {event['status']}."
            )
        return f"{event['away_team']} plays {event['home_team']} on {event.get('starts_at')}."
