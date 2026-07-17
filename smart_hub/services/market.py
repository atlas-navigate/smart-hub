"""Small Twelve Data quote adapter for the dashboard market tracker."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from math import ceil
from time import monotonic
from typing import Any

import httpx

from smart_hub.models import MarketSettings
from smart_hub.time_utils import UTC


class MarketService:
    endpoint = "https://api.twelvedata.com/quote"
    refresh_window_seconds = 65.0

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self._last_signature: tuple[str, tuple[str, ...]] | None = None
        self._last_result: dict[str, Any] | None = None
        self._last_request_at = 0.0

    async def get_quotes(self, settings: MarketSettings) -> dict[str, Any]:
        if not settings.symbols:
            return {
                "configured": False,
                "quotes": [],
                "updated_at": datetime.now(UTC).isoformat(),
            }

        api_key = settings.api_key or "demo"
        signature = (
            sha256(api_key.encode("utf-8")).hexdigest(),
            tuple(settings.symbols),
        )
        elapsed = monotonic() - self._last_request_at
        if (
            signature == self._last_signature
            and self._last_result is not None
            and elapsed < self.refresh_window_seconds
        ):
            result = deepcopy(self._last_result)
            result["throttled"] = True
            result["retry_after_seconds"] = max(
                1, ceil(self.refresh_window_seconds - elapsed)
            )
            return result

        result = await self._fetch_quotes(settings.symbols, api_key, not bool(settings.api_key))
        self._last_signature = signature
        self._last_result = deepcopy(result)
        self._last_request_at = monotonic()
        return result

    async def _fetch_quotes(
        self, symbols: list[str], api_key: str, demo_mode: bool
    ) -> dict[str, Any]:
        try:
            response = await self.client.get(
                self.endpoint,
                params={"symbol": ",".join(symbols)},
                headers={"Authorization": f"apikey {api_key}"},
            )
        except httpx.HTTPError:
            return self._result(
                symbols,
                demo_mode,
                errors=["Market provider could not be reached"],
            )

        if response.status_code == 429:
            return self._result(
                symbols,
                demo_mode,
                errors=["Rate limit reached; wait one minute before refreshing"],
                rate_limited=True,
            )
        if response.status_code in {401, 403}:
            return self._result(
                symbols,
                demo_mode,
                errors=["Twelve Data rejected the API key"],
            )
        if response.is_error:
            return self._result(
                symbols,
                demo_mode,
                errors=["Market provider is temporarily unavailable"],
            )

        try:
            raw = response.json()
        except ValueError:
            return self._result(
                symbols,
                demo_mode,
                errors=["Market provider returned an invalid response"],
            )

        if not isinstance(raw, dict):
            return self._result(
                symbols,
                demo_mode,
                errors=["Market provider returned an invalid response"],
            )
        if raw.get("status") == "error":
            code = raw.get("code")
            if code == 429:
                message = "Rate limit reached; wait one minute before refreshing"
            elif code in {401, 403}:
                message = "Twelve Data rejected the API key"
            else:
                message = "No quotes were returned for the configured symbols"
            return self._result(
                symbols,
                demo_mode,
                errors=[message],
                rate_limited=code == 429,
            )

        quotes: list[dict[str, Any]] = []
        errors: list[str] = []
        for symbol in symbols:
            quote = self._find_quote(raw, symbol, len(symbols) == 1)
            if quote is None or quote.get("status") == "error" or not quote.get("symbol"):
                errors.append(f"{symbol}: quote unavailable")
                continue
            quotes.append(self._normalize_quote(quote, symbol))
        return self._result(symbols, demo_mode, quotes=quotes, errors=errors)

    @staticmethod
    def _find_quote(
        raw: dict[str, Any], symbol: str, single_symbol: bool
    ) -> dict[str, Any] | None:
        if single_symbol and raw.get("symbol"):
            return raw
        direct = raw.get(symbol)
        if isinstance(direct, dict):
            return direct
        for key, value in raw.items():
            if isinstance(value, dict) and (
                str(key).casefold() == symbol.casefold()
                or str(value.get("symbol", "")).casefold() == symbol.casefold()
            ):
                return value
        return None

    @staticmethod
    def _normalize_quote(raw: dict[str, Any], symbol: str) -> dict[str, Any]:
        return {
            "symbol": raw.get("symbol", symbol),
            "name": raw.get("name", ""),
            "exchange": raw.get("exchange", ""),
            "currency": raw.get("currency", "USD"),
            "price": _number(raw.get("close")),
            "previous_close": _number(raw.get("previous_close")),
            "change": _number(raw.get("change")),
            "percent_change": _number(raw.get("percent_change")),
            "as_of": raw.get("datetime", ""),
            "is_market_open": bool(raw.get("is_market_open")),
        }

    @staticmethod
    def _result(
        symbols: list[str],
        demo_mode: bool,
        *,
        quotes: list[dict[str, Any]] | None = None,
        errors: list[str] | None = None,
        rate_limited: bool = False,
    ) -> dict[str, Any]:
        quote_items = quotes or []
        error_items = errors or []
        attribution = "Market data by Twelve Data"
        if error_items and quote_items:
            unavailable = ", ".join(error.split(":", 1)[0] for error in error_items)
            attribution += f" · {unavailable} unavailable"
        return {
            "configured": True,
            "quotes": quote_items,
            "symbols": symbols,
            "errors": error_items,
            "demo_mode": demo_mode,
            "rate_limited": rate_limited,
            "throttled": False,
            "updated_at": datetime.now(UTC).isoformat(),
            "attribution": attribution,
        }


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
