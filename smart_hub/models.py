"""API and persisted configuration models."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator


class GeneralSettings(BaseModel):
    hub_name: str = Field(default="Home Hub", min_length=1, max_length=60)
    timezone: str = "America/New_York"
    clock_format: Literal["12", "24"] = "12"
    location_name: str = Field(default="New York", max_length=100)
    latitude: float = Field(default=40.7128, ge=-90, le=90)
    longitude: float = Field(default=-74.0060, ge=-180, le=180)
    unit_system: Literal["imperial", "metric"] = "imperial"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Use an IANA timezone such as America/New_York") from exc
        return value


DashboardModuleId = Literal[
    "weather",
    "calendar",
    "tasks",
    "news",
    "sports",
    "market",
    "productivity",
]


class DashboardModuleSettings(BaseModel):
    id: DashboardModuleId
    enabled: bool = True
    columns: Literal[2, 3, 4, 5, 6, 8, 12] = 4


def default_dashboard_modules() -> list[DashboardModuleSettings]:
    return [
        DashboardModuleSettings(id="weather", columns=4),
        DashboardModuleSettings(id="calendar", columns=5),
        DashboardModuleSettings(id="tasks", columns=3),
        DashboardModuleSettings(id="news", columns=4),
        DashboardModuleSettings(id="sports", columns=3),
        DashboardModuleSettings(id="market", columns=2),
        DashboardModuleSettings(id="productivity", columns=3),
    ]


class DisplaySettings(BaseModel):
    theme: Literal["midnight", "slate", "light"] = "midnight"
    accent: str = Field(default="#75e6c8", pattern=r"^#[0-9a-fA-F]{6}$")
    refresh_seconds: int = Field(default=300, ge=30, le=3600)
    dim_enabled: bool = True
    dim_start: str = Field(default="22:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    dim_end: str = Field(default="06:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    modules: list[DashboardModuleSettings] = Field(default_factory=default_dashboard_modules)

    @field_validator("modules")
    @classmethod
    def complete_module_layout(
        cls, values: list[DashboardModuleSettings]
    ) -> list[DashboardModuleSettings]:
        ids = [item.id for item in values]
        if len(ids) != len(set(ids)):
            raise ValueError("dashboard modules may only appear once")
        defaults = default_dashboard_modules()
        values.extend(item for item in defaults if item.id not in ids)
        if not any(item.enabled for item in values):
            raise ValueError("at least one dashboard module must be visible")
        return values


class HomeAssistantSettings(BaseModel):
    url: str = "http://homeassistant.local:8123"
    token: str = ""
    calendar_entities: list[str] = Field(default_factory=list)
    notify_services: list[str] = Field(default_factory=list)
    sync_dashboard_sensors: bool = True

    @field_validator("url")
    @classmethod
    def strip_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("calendar_entities", "notify_services")
    @classmethod
    def clean_entity_lists(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in values if item.strip()))


class NewsFeed(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: HttpUrl
    enabled: bool = True


class NewsSettings(BaseModel):
    feeds: list[NewsFeed] = Field(
        default_factory=lambda: [
            NewsFeed(name="BBC World", url="https://feeds.bbci.co.uk/news/world/rss.xml"),
            NewsFeed(name="NPR", url="https://feeds.npr.org/1001/rss.xml"),
        ]
    )
    headline_limit: int = Field(default=10, ge=1, le=30)


class SportsTeam(BaseModel):
    id: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=100)
    league: str = Field(default="", max_length=80)
    badge_url: str = ""
    provider: Literal["thesportsdb", "espn_college_basketball"] = "thesportsdb"
    sport: str = Field(default="", max_length=50)


class CollegeBasketballSettings(BaseModel):
    mens_division_i: bool = True
    womens_division_i: bool = False


class SportsSettings(BaseModel):
    provider: Literal["thesportsdb"] = "thesportsdb"
    api_key: str = "123"
    teams: list[SportsTeam] = Field(default_factory=list)
    college_basketball: CollegeBasketballSettings = Field(default_factory=CollegeBasketballSettings)


class MarketSettings(BaseModel):
    provider: Literal["twelvedata"] = "twelvedata"
    api_key: str = ""
    symbols: list[str] = Field(default_factory=lambda: ["AAPL"])

    @field_validator("symbols")
    @classmethod
    def clean_symbols(cls, values: list[str]) -> list[str]:
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-^=/")
        cleaned: list[str] = []
        for value in values:
            symbol = value.strip().upper()
            if not symbol or symbol in cleaned:
                continue
            if len(symbol) > 20 or any(character not in allowed for character in symbol):
                raise ValueError(f"Invalid market symbol: {value}")
            cleaned.append(symbol)
        if len(cleaned) > 6:
            raise ValueError("Track no more than 6 market symbols")
        return cleaned


class AppSettings(BaseModel):
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    display: DisplaySettings = Field(default_factory=DisplaySettings)
    home_assistant: HomeAssistantSettings = Field(default_factory=HomeAssistantSettings)
    news: NewsSettings = Field(default_factory=NewsSettings)
    sports: SportsSettings = Field(default_factory=SportsSettings)
    market: MarketSettings = Field(default_factory=MarketSettings)


class PublicHomeAssistantSettings(HomeAssistantSettings):
    token: str = ""
    token_configured: bool = False


class PublicSportsSettings(SportsSettings):
    api_key: str = ""
    api_key_configured: bool = False


class PublicMarketSettings(MarketSettings):
    api_key: str = ""
    api_key_configured: bool = False


class PublicAppSettings(BaseModel):
    general: GeneralSettings
    display: DisplaySettings
    home_assistant: PublicHomeAssistantSettings
    news: NewsSettings
    sports: PublicSportsSettings
    market: PublicMarketSettings


TaskKind = Literal["alarm", "timer", "reminder", "automation"]
Frequency = Literal["none", "daily", "weekdays", "weekly"]
ActionType = Literal["local", "notification", "home_assistant_service"]


class Recurrence(BaseModel):
    frequency: Frequency = "none"
    weekdays: list[int] = Field(default_factory=list)
    timezone: str = "UTC"

    @field_validator("weekdays")
    @classmethod
    def valid_weekdays(cls, values: list[int]) -> list[int]:
        if any(value < 0 or value > 6 for value in values):
            raise ValueError("weekdays use 0=Monday through 6=Sunday")
        return sorted(set(values))

    @model_validator(mode="after")
    def weekdays_required(self) -> Recurrence:
        if self.frequency == "weekdays" and not self.weekdays:
            raise ValueError("at least one weekday is required")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("recurrence timezone must be an IANA timezone") from exc
        return self


class TaskAction(BaseModel):
    type: ActionType = "local"
    message: str = Field(default="", max_length=500)
    notify_services: list[str] = Field(default_factory=list)
    service: str = Field(default="", max_length=120)
    target: dict[str, Any] = Field(default_factory=dict)
    data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def service_required(self) -> TaskAction:
        if self.type == "home_assistant_service" and "." not in self.service:
            raise ValueError("Home Assistant service must look like light.turn_on")
        return self


class TaskCreate(BaseModel):
    kind: TaskKind
    title: str = Field(min_length=1, max_length=120)
    due_at: datetime | None = None
    duration_seconds: int | None = Field(default=None, ge=1, le=604800)
    recurrence: Recurrence = Field(default_factory=Recurrence)
    action: TaskAction = Field(default_factory=TaskAction)

    @model_validator(mode="after")
    def due_or_duration(self) -> TaskCreate:
        if self.kind == "timer":
            if self.duration_seconds is None and self.due_at is None:
                raise ValueError("a timer needs duration_seconds or due_at")
        elif self.due_at is None:
            raise ValueError(f"a {self.kind} needs due_at")
        if self.due_at is not None and self.due_at.tzinfo is None:
            raise ValueError("due_at must include a timezone")
        return self


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    due_at: datetime | None = None
    recurrence: Recurrence | None = None
    action: TaskAction | None = None
    enabled: bool | None = None

    @field_validator("due_at")
    @classmethod
    def aware_due_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("due_at must include a timezone")
        return value


class Task(BaseModel):
    id: str
    kind: TaskKind
    title: str
    due_at: datetime
    recurrence: Recurrence
    action: TaskAction
    enabled: bool
    status: str
    fired_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TodoCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    assignee: str = Field(default="", max_length=80)
    progress: int = Field(default=0, ge=0, le=100)
    due_on: date | None = None
    notes: str = Field(default="", max_length=1000)

    @field_validator("title", "assignee", "notes", mode="before")
    @classmethod
    def clean_text_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class TodoUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    assignee: str | None = Field(default=None, max_length=80)
    progress: int | None = Field(default=None, ge=0, le=100)
    due_on: date | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("title", "assignee", "notes", mode="before")
    @classmethod
    def clean_text_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class TodoItem(BaseModel):
    id: str
    title: str
    assignee: str
    progress: int
    due_on: date | None = None
    notes: str
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class Alert(BaseModel):
    id: str
    task_id: str | None
    title: str
    message: str
    created_at: datetime
    acknowledged: bool


class VoiceQuery(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    kind: Literal["timer", "reminder"] | None = None
    minutes: int | None = Field(default=None, ge=1, le=10080)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    todo_action: Literal["create", "update", "complete", "assign"] | None = None
    assignee: str | None = Field(default=None, min_length=1, max_length=80)
    progress: int | None = Field(default=None, ge=0, le=100)
