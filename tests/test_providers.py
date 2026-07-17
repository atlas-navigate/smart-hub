from datetime import datetime, timedelta

import httpx
import pytest

from smart_hub.models import GeneralSettings, MarketSettings, NewsSettings, SportsSettings
from smart_hub.services.market import MarketService
from smart_hub.services.news import NewsService, parse_feed
from smart_hub.services.sports import SportsService
from smart_hub.services.weather import WeatherService
from smart_hub.time_utils import UTC


def test_parse_rss_and_clean_html():
    content = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>First &amp; best</title><description><![CDATA[<p>A summary</p>]]></description>
      <link>https://example.com/one</link><pubDate>Thu, 16 Jul 2026 12:00:00 GMT</pubDate></item>
    </channel></rss>"""
    items = parse_feed(content, "Example")
    assert items[0]["title"] == "First & best"
    assert items[0]["summary"] == "A summary"
    assert items[0]["source"] == "Example"
    assert items[0]["published_at"].endswith("+00:00")


@pytest.mark.asyncio
async def test_news_feeds_are_mixed_so_each_source_is_visible():
    async def handler(request: httpx.Request) -> httpx.Response:
        source = request.url.path.strip("/")
        items = "".join(
            f"<item><title>{source} story {index}</title>"
            f"<link>https://example.com/{source}/{index}</link>"
            f"<pubDate>Thu, 16 Jul 2026 {12 - index:02d}:00:00 GMT</pubDate></item>"
            for index in range(5)
        )
        return httpx.Response(200, content=f"<rss><channel>{items}</channel></rss>")

    settings = NewsSettings.model_validate(
        {
            "headline_limit": 6,
            "feeds": [
                {"name": "BBC", "url": "https://example.com/bbc"},
                {"name": "NPR", "url": "https://example.com/npr"},
                {"name": "FRED", "url": "https://example.com/fred"},
            ],
        }
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await NewsService(client).get_headlines(settings)

    sources = [item["source"] for item in result["headlines"]]
    assert sources[:3] == ["BBC", "NPR", "FRED"]
    assert set(sources) == {"BBC", "NPR", "FRED"}


@pytest.mark.asyncio
async def test_weather_adapter_normalizes_forecast():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["temperature_unit"] == "fahrenheit"
        return httpx.Response(
            200,
            json={
                "timezone": "America/New_York",
                "current": {
                    "temperature_2m": 78.5,
                    "apparent_temperature": 80.0,
                    "relative_humidity_2m": 50,
                    "weather_code": 0,
                    "wind_speed_10m": 5.2,
                },
                "daily": {
                    "time": ["2026-07-16"],
                    "weather_code": [2],
                    "temperature_2m_max": [82],
                    "temperature_2m_min": [68],
                    "precipitation_probability_max": [20],
                    "sunrise": ["2026-07-16T05:40"],
                    "sunset": ["2026-07-16T20:25"],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await WeatherService(client).get_forecast(GeneralSettings())
    assert result["current"]["condition"] == "Clear"
    assert result["daily"][0]["condition"] == "Partly cloudy"
    assert result["temperature_unit"] == "°F"


@pytest.mark.asyncio
async def test_location_search_normalizes_city_and_timezone():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["name"] == "27513"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 4460162,
                        "name": "Cary",
                        "latitude": 35.7915,
                        "longitude": -78.7811,
                        "admin1": "North Carolina",
                        "country": "United States",
                        "country_code": "US",
                        "timezone": "America/New_York",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        locations = await WeatherService(client).search_locations("27513")
    assert locations[0]["label"] == "Cary, North Carolina, United States"
    assert locations[0]["timezone"] == "America/New_York"
    assert locations[0]["latitude"] == 35.7915


@pytest.mark.asyncio
async def test_ncaa_mens_basketball_scoreboard_is_normalized():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/scoreboard/basketball-men/d1"
        return httpx.Response(
            200,
            json={
                "games": [
                    {
                        "game": {
                            "gameID": "12345",
                            "title": "UConn vs Michigan",
                            "gameState": "final",
                            "finalMessage": "FINAL",
                            "startTimeEpoch": "1784208600",
                            "startDate": "07/16/2026",
                            "away": {"score": "63", "names": {"short": "UConn"}},
                            "home": {"score": "69", "names": {"short": "Michigan"}},
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await SportsService(client).get_scores(SportsSettings())
    assert result["configured"] is True
    assert result["events"][0]["provider"] == "ncaa"
    assert result["events"][0]["league"] == "NCAA Men's D1"
    assert result["events"][0]["home_team"] == "Michigan"
    assert result["events"][0]["home_score"] == "69"


@pytest.mark.asyncio
async def test_market_quote_adapter_normalizes_daily_change():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["symbol"] == "AAPL"
        assert "apikey" not in request.url.params
        assert request.headers["Authorization"] == "apikey demo"
        return httpx.Response(
            200,
            json={
                "symbol": "AAPL",
                "name": "Apple Inc.",
                "exchange": "NASDAQ",
                "currency": "USD",
                "close": "333.26",
                "previous_close": "327.50",
                "change": "5.76",
                "percent_change": "1.7588",
                "datetime": "2026-07-16",
                "is_market_open": False,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await MarketService(client).get_quotes(MarketSettings())
    assert result["configured"] is True
    assert result["demo_mode"] is True
    assert result["quotes"][0]["price"] == 333.26
    assert result["quotes"][0]["percent_change"] == 1.7588


@pytest.mark.asyncio
async def test_market_quotes_are_batched_and_immediate_refresh_is_throttled():
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.params["symbol"] == "AAPL,MSFT"
        assert request.headers["Authorization"] == "apikey test-key"
        return httpx.Response(
            200,
            json={
                "AAPL": {
                    "symbol": "AAPL",
                    "name": "Apple Inc.",
                    "close": "200.00",
                    "change": "1.00",
                    "percent_change": "0.50",
                },
                "MSFT": {
                    "symbol": "MSFT",
                    "name": "Microsoft Corp.",
                    "close": "500.00",
                    "change": "-2.00",
                    "percent_change": "-0.40",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = MarketService(client)
        settings = MarketSettings(api_key="test-key", symbols=["AAPL", "MSFT"])
        first = await service.get_quotes(settings)
        second = await service.get_quotes(settings)

    assert calls == 1
    assert [quote["symbol"] for quote in first["quotes"]] == ["AAPL", "MSFT"]
    assert second["throttled"] is True
    assert second["retry_after_seconds"] > 0


@pytest.mark.asyncio
async def test_market_errors_never_expose_the_api_key():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"status": "error", "code": 429})

    secret = "stock-key-that-must-not-leak"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await MarketService(client).get_quotes(
            MarketSettings(api_key=secret, symbols=["AAPL", "MSFT"])
        )

    assert result["rate_limited"] is True
    assert "wait one minute" in result["errors"][0].lower()
    assert secret not in str(result)


@pytest.mark.asyncio
async def test_ncaa_basketball_teams_are_searchable():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/searchteams.php"):
            return httpx.Response(
                200,
                json={
                    "teams": [
                        {
                            "idTeam": "137034",
                            "strTeam": "James Madison",
                            "strLeague": "NCAA Division 1",
                            "strSport": "American Football",
                            "strBadge": "",
                        }
                    ]
                },
            )
        if "/mens-college-basketball/teams" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "sports": [
                        {
                            "leagues": [
                                {
                                    "teams": [
                                        {
                                            "team": {
                                                "id": "256",
                                                "displayName": "James Madison Dukes",
                                                "shortDisplayName": "James Madison",
                                                "abbreviation": "JMU",
                                                "name": "Dukes",
                                                "location": "James Madison",
                                                "isActive": True,
                                                "logos": [
                                                    {
                                                        "href": "https://example.com/jmu.png",
                                                        "rel": ["full", "default"],
                                                    }
                                                ],
                                            }
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                },
            )
        if "/womens-college-basketball/teams" in request.url.path:
            return httpx.Response(200, json={"sports": [{"leagues": [{"teams": []}]}]})
        raise AssertionError(f"Unexpected request path: {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        teams = await SportsService(client).search_teams("JMU")

    assert teams[0]["id"] == "espn:mcb:256"
    assert teams[0]["provider"] == "espn_college_basketball"
    assert teams[0]["sport"] == "mens-college-basketball"
    assert teams[0]["league"] == "NCAA Men's Division I"


@pytest.mark.asyncio
async def test_followed_ncaa_team_schedule_is_normalized():
    starts_at = (datetime.now(UTC) - timedelta(days=1)).replace(microsecond=0).isoformat()

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(
            "/mens-college-basketball/teams/256/schedule"
        )
        assert int(request.url.params["season"]) in {
            datetime.now(UTC).year,
            datetime.now(UTC).year + 1,
        }
        return httpx.Response(
            200,
            json={
                "events": [
                    {
                        "id": "401234567",
                        "date": starts_at,
                        "name": "James Madison Dukes at Akron Zips",
                        "competitions": [
                            {
                                "status": {
                                    "type": {
                                        "state": "post",
                                        "shortDetail": "Final",
                                    }
                                },
                                "competitors": [
                                    {
                                        "homeAway": "home",
                                        "team": {"displayName": "Akron Zips"},
                                        "score": {"displayValue": "85"},
                                    },
                                    {
                                        "homeAway": "away",
                                        "team": {"displayName": "James Madison Dukes"},
                                        "score": {"displayValue": "71"},
                                    },
                                ],
                            }
                        ],
                    }
                ]
            },
        )

    settings = SportsSettings.model_validate(
        {
            "teams": [
                {
                    "id": "espn:mcb:256",
                    "name": "James Madison Dukes",
                    "league": "NCAA Men's Division I",
                    "badge_url": "https://example.com/jmu.png",
                    "provider": "espn_college_basketball",
                    "sport": "mens-college-basketball",
                }
            ],
            "college_basketball": {
                "mens_division_i": False,
                "womens_division_i": False,
            },
        }
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await SportsService(client).get_scores(settings)

    assert len(result["events"]) == 1
    event = result["events"][0]
    assert event["provider"] == "espn"
    assert event["away_team"] == "James Madison Dukes"
    assert event["home_score"] == "85"
    assert event["followed_team_ids"] == ["espn:mcb:256"]
    assert "ESPN" in result["attribution"]
