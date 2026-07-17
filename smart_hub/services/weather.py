"""Open-Meteo weather adapter."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from smart_hub.models import GeneralSettings
from smart_hub.time_utils import UTC

WEATHER_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear", "sun"),
    1: ("Mostly clear", "sun"),
    2: ("Partly cloudy", "partly-cloudy"),
    3: ("Overcast", "cloud"),
    45: ("Fog", "fog"),
    48: ("Icy fog", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "sleet"),
    57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"),
    67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Light showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorms", "storm"),
    96: ("Thunderstorms with hail", "storm"),
    99: ("Severe thunderstorms", "storm"),
}


def describe(code: int | None) -> tuple[str, str]:
    return WEATHER_CODES.get(code if code is not None else -1, ("Unknown", "cloud"))


class WeatherService:
    endpoint = "https://api.open-meteo.com/v1/forecast"
    geocoding_endpoint = "https://geocoding-api.open-meteo.com/v1/search"

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def search_locations(self, query: str) -> list[dict[str, Any]]:
        response = await self.client.get(
            self.geocoding_endpoint,
            params={"name": query, "count": 8, "language": "en", "format": "json"},
        )
        response.raise_for_status()
        results = response.json().get("results") or []
        locations: list[dict[str, Any]] = []
        for item in results:
            name = item.get("name", "")
            region = item.get("admin1", "")
            country = item.get("country", "")
            label_parts = [name]
            if region and region.casefold() != name.casefold():
                label_parts.append(region)
            if country:
                label_parts.append(country)
            locations.append(
                {
                    "id": str(item.get("id", "")),
                    "name": name,
                    "label": ", ".join(label_parts),
                    "latitude": item.get("latitude"),
                    "longitude": item.get("longitude"),
                    "timezone": item.get("timezone") or "UTC",
                    "country_code": item.get("country_code", ""),
                }
            )
        return locations

    async def get_forecast(self, settings: GeneralSettings) -> dict[str, Any]:
        imperial = settings.unit_system == "imperial"
        params = {
            "latitude": settings.latitude,
            "longitude": settings.longitude,
            "timezone": "auto",
            "forecast_days": 7,
            "current": ",".join(
                [
                    "temperature_2m",
                    "apparent_temperature",
                    "relative_humidity_2m",
                    "weather_code",
                    "wind_speed_10m",
                ]
            ),
            "daily": ",".join(
                [
                    "weather_code",
                    "temperature_2m_max",
                    "temperature_2m_min",
                    "precipitation_probability_max",
                    "sunrise",
                    "sunset",
                ]
            ),
            "temperature_unit": "fahrenheit" if imperial else "celsius",
            "wind_speed_unit": "mph" if imperial else "kmh",
            "precipitation_unit": "inch" if imperial else "mm",
        }
        response = await self.client.get(self.endpoint, params=params)
        response.raise_for_status()
        raw = response.json()
        current = raw.get("current", {})
        daily = raw.get("daily", {})
        current_label, current_icon = describe(current.get("weather_code"))
        days: list[dict[str, Any]] = []
        for index, day in enumerate(daily.get("time", [])):
            code = _at(daily, "weather_code", index)
            label, icon = describe(code)
            days.append(
                {
                    "date": day,
                    "condition": label,
                    "icon": icon,
                    "high": _at(daily, "temperature_2m_max", index),
                    "low": _at(daily, "temperature_2m_min", index),
                    "precipitation_probability": _at(daily, "precipitation_probability_max", index),
                    "sunrise": _at(daily, "sunrise", index),
                    "sunset": _at(daily, "sunset", index),
                }
            )
        return {
            "configured": True,
            "location": settings.location_name,
            "timezone": raw.get("timezone", settings.timezone),
            "temperature_unit": "°F" if imperial else "°C",
            "wind_unit": "mph" if imperial else "km/h",
            "current": {
                "temperature": current.get("temperature_2m"),
                "feels_like": current.get("apparent_temperature"),
                "humidity": current.get("relative_humidity_2m"),
                "wind_speed": current.get("wind_speed_10m"),
                "condition": current_label,
                "icon": current_icon,
            },
            "daily": days,
            "updated_at": datetime.now(UTC).isoformat(),
            "attribution": "Weather data by Open-Meteo.com",
        }


def _at(values: dict[str, list[Any]], key: str, index: int) -> Any:
    items = values.get(key, [])
    return items[index] if index < len(items) else None
