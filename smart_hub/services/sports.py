"""Team search, schedule, and score adapters for the dashboard."""

from __future__ import annotations

import asyncio
from datetime import datetime
from time import monotonic
from typing import Any

import httpx

from smart_hub.models import SportsSettings, SportsTeam
from smart_hub.time_utils import UTC


class SportsService:
    endpoint = "https://www.thesportsdb.com/api/v1/json"
    ncaa_endpoint = "https://ncaa-api.henrygd.me"
    espn_endpoint = "https://site.api.espn.com/apis/site/v2/sports/basketball"
    college_catalog_ttl_seconds = 6 * 60 * 60
    college_sports = {
        "mens-college-basketball": {
            "prefix": "mcb",
            "league": "NCAA Men's Division I",
            "label": "Men's basketball",
        },
        "womens-college-basketball": {
            "prefix": "wcb",
            "league": "NCAA Women's Division I",
            "label": "Women's basketball",
        },
    }

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self._college_catalog_cache: dict[
            str, tuple[float, list[dict[str, Any]]]
        ] = {}

    async def search_teams(self, query: str, api_key: str = "123") -> list[dict[str, Any]]:
        results = await asyncio.gather(
            self._search_thesportsdb(query, api_key),
            self._search_college_teams(query, "mens-college-basketball"),
            self._search_college_teams(query, "womens-college-basketball"),
            return_exceptions=True,
        )
        if all(isinstance(result, Exception) for result in results):
            raise RuntimeError("Sports team search is temporarily unavailable")

        pro_teams = [] if isinstance(results[0], Exception) else results[0]
        college_teams: list[dict[str, Any]] = []
        for result in results[1:]:
            if not isinstance(result, Exception):
                college_teams.extend(result)

        combined = college_teams[:8] + pro_teams[:8]
        deduplicated: list[dict[str, Any]] = []
        seen: set[str] = set()
        for team in combined:
            identity = f"{team.get('provider')}:{team.get('id')}"
            if not team.get("id") or identity in seen:
                continue
            seen.add(identity)
            deduplicated.append(team)
        return deduplicated

    async def _search_thesportsdb(
        self, query: str, api_key: str
    ) -> list[dict[str, Any]]:
        response = await self.client.get(
            f"{self.endpoint}/{api_key or '123'}/searchteams.php", params={"t": query}
        )
        response.raise_for_status()
        teams = response.json().get("teams") or []
        return [
            {
                "id": team.get("idTeam", ""),
                "name": team.get("strTeam", ""),
                "league": team.get("strLeague", ""),
                "sport": team.get("strSport", ""),
                "badge_url": team.get("strBadge", "") or "",
                "provider": "thesportsdb",
            }
            for team in teams[:12]
        ]

    async def _search_college_teams(
        self, query: str, sport: str
    ) -> list[dict[str, Any]]:
        catalog = await self._college_catalog(sport)
        query_text = " ".join(query.casefold().split())
        metadata = self.college_sports[sport]
        matches: list[tuple[int, str, dict[str, Any]]] = []
        for team in catalog:
            if not team.get("isActive", True):
                continue
            rank = self._college_match_rank(team, query_text)
            if rank is None:
                continue
            name = team.get("displayName") or team.get("shortDisplayName") or ""
            logos = team.get("logos") or []
            logo = next(
                (
                    item.get("href", "")
                    for item in logos
                    if "default" in (item.get("rel") or [])
                ),
                logos[0].get("href", "") if logos else "",
            )
            normalized = {
                "id": f"espn:{metadata['prefix']}:{team.get('id', '')}",
                "name": name,
                "league": metadata["league"],
                "sport": sport,
                "sport_name": metadata["label"],
                "badge_url": logo,
                "provider": "espn_college_basketball",
            }
            matches.append((rank, name.casefold(), normalized))
        matches.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in matches[:6]]

    async def _college_catalog(self, sport: str) -> list[dict[str, Any]]:
        cached = self._college_catalog_cache.get(sport)
        if cached and monotonic() - cached[0] < self.college_catalog_ttl_seconds:
            return cached[1]
        response = await self.client.get(
            f"{self.espn_endpoint}/{sport}/teams", params={"limit": 1000}
        )
        response.raise_for_status()
        sports = response.json().get("sports") or []
        leagues = sports[0].get("leagues") or [] if sports else []
        entries = leagues[0].get("teams") or [] if leagues else []
        catalog = [entry.get("team") or entry for entry in entries]
        self._college_catalog_cache[sport] = (monotonic(), catalog)
        return catalog

    @staticmethod
    def _college_match_rank(team: dict[str, Any], query: str) -> int | None:
        if not query:
            return None
        fields = [
            team.get("displayName", ""),
            team.get("shortDisplayName", ""),
            team.get("location", ""),
            team.get("name", ""),
            team.get("nickname", ""),
            team.get("abbreviation", ""),
        ]
        normalized = [" ".join(str(field).casefold().split()) for field in fields if field]
        if query in normalized:
            return 0
        if any(field.startswith(query) for field in normalized):
            return 1
        if any(query in field for field in normalized):
            return 2
        words = query.split()
        haystack = " ".join(normalized)
        return 3 if words and all(word in haystack for word in words) else None

    async def get_scores(self, settings: SportsSettings) -> dict[str, Any]:
        college = settings.college_basketball
        college_scoreboards: list[tuple[str, str]] = []
        if college.mens_division_i:
            college_scoreboards.append(("basketball-men", "NCAA Men's D1"))
        if college.womens_division_i:
            college_scoreboards.append(("basketball-women", "NCAA Women's D1"))
        if not settings.teams and not college_scoreboards:
            return {
                "configured": False,
                "events": [],
                "teams": [],
                "updated_at": datetime.now(UTC).isoformat(),
            }

        key = settings.api_key or "123"
        requests = [self._team_events(team, key) for team in settings.teams]
        requests.extend(
            self._college_scoreboard(sport, league)
            for sport, league in college_scoreboards
        )
        results = await asyncio.gather(*requests, return_exceptions=True)
        team_results = results[: len(settings.teams)]
        scoreboard_results = results[len(settings.teams) :]
        events_by_id: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for team, result in zip(settings.teams, team_results, strict=True):
            if isinstance(result, Exception):
                errors.append(f"{team.name}: scores unavailable")
                continue
            for event in result:
                identity = event.get("id") or (
                    f"{event.get('date')}:{event.get('home_team')}:{event.get('away_team')}"
                )
                existing = events_by_id.get(identity)
                if existing:
                    existing["followed_team_ids"] = sorted(
                        set(existing["followed_team_ids"] + event["followed_team_ids"])
                    )
                else:
                    events_by_id[identity] = event

        for (_sport, league), result in zip(
            college_scoreboards, scoreboard_results, strict=True
        ):
            if isinstance(result, Exception):
                errors.append(f"{league}: scoreboard unavailable")
                continue
            for event in result:
                events_by_id[event["id"]] = event

        events = sorted(events_by_id.values(), key=lambda event: event.get("starts_at") or "")
        attributions: list[str] = []
        if any(team.provider == "thesportsdb" for team in settings.teams):
            attributions.append("TheSportsDB.com")
        if any(team.provider == "espn_college_basketball" for team in settings.teams):
            attributions.append("ESPN")
        if college_scoreboards:
            attributions.append("NCAA.com via ncaa-api")
        return {
            "configured": True,
            "events": events,
            "teams": [team.model_dump() for team in settings.teams],
            "college_basketball": college.model_dump(),
            "errors": errors,
            "updated_at": datetime.now(UTC).isoformat(),
            "attribution": f"Sports data by {' and '.join(attributions)}",
        }

    async def _team_events(self, team: SportsTeam, api_key: str) -> list[dict[str, Any]]:
        if team.provider == "espn_college_basketball":
            return await self._espn_team_events(team)
        return await self._thesportsdb_team_events(team, api_key)

    async def _thesportsdb_team_events(
        self, team: SportsTeam, api_key: str
    ) -> list[dict[str, Any]]:
        last_url = f"{self.endpoint}/{api_key}/eventslast.php"
        next_url = f"{self.endpoint}/{api_key}/eventsnext.php"
        last_response, next_response = await asyncio.gather(
            self.client.get(last_url, params={"id": team.id}),
            self.client.get(next_url, params={"id": team.id}),
        )
        last_response.raise_for_status()
        next_response.raise_for_status()
        last_events = (
            last_response.json().get("results") or last_response.json().get("events") or []
        )
        next_events = next_response.json().get("events") or []
        return [self._normalize_event(event, team.id) for event in (last_events + next_events)]

    async def _espn_team_events(self, team: SportsTeam) -> list[dict[str, Any]]:
        if team.sport not in self.college_sports:
            raise ValueError("College basketball team is missing its league")
        provider_id = team.id.rsplit(":", 1)[-1]
        current_year = datetime.now(UTC).year
        results = await asyncio.gather(
            *(
                self._espn_schedule(team.sport, provider_id, season)
                for season in (current_year, current_year + 1)
            ),
            return_exceptions=True,
        )
        if all(isinstance(result, Exception) for result in results):
            raise RuntimeError("College basketball schedule is unavailable")
        events_by_id: dict[str, dict[str, Any]] = {}
        for result in results:
            if isinstance(result, Exception):
                continue
            for event in result:
                normalized = self._normalize_espn_event(event, team)
                events_by_id[normalized["id"]] = normalized
        return list(events_by_id.values())

    async def _espn_schedule(
        self, sport: str, team_id: str, season: int
    ) -> list[dict[str, Any]]:
        response = await self.client.get(
            f"{self.espn_endpoint}/{sport}/teams/{team_id}/schedule",
            params={"season": season},
        )
        response.raise_for_status()
        return response.json().get("events") or []

    async def _college_scoreboard(self, sport: str, league: str) -> list[dict[str, Any]]:
        response = await self.client.get(f"{self.ncaa_endpoint}/scoreboard/{sport}/d1")
        response.raise_for_status()
        games = response.json().get("games") or []
        return [self._normalize_college_event(item.get("game") or {}, league) for item in games]

    @staticmethod
    def _normalize_event(event: dict[str, Any], followed_team_id: str) -> dict[str, Any]:
        home_score = event.get("intHomeScore")
        away_score = event.get("intAwayScore")
        status = event.get("strStatus") or event.get("strProgress") or ""
        if not status:
            status = "Final" if home_score is not None and away_score is not None else "Scheduled"
        timestamp = event.get("strTimestamp") or ""
        if timestamp and not timestamp.endswith("Z") and "+" not in timestamp[10:]:
            timestamp = f"{timestamp}+00:00"
        if not timestamp and event.get("dateEvent"):
            event_time = (event.get("strTime") or "00:00:00").replace("Z", "")
            timestamp = f"{event['dateEvent']}T{event_time}+00:00"
        return {
            "id": event.get("idEvent", ""),
            "name": event.get("strEvent", ""),
            "league": event.get("strLeague", ""),
            "season": event.get("strSeason", ""),
            "home_team": event.get("strHomeTeam", ""),
            "away_team": event.get("strAwayTeam", ""),
            "home_score": home_score,
            "away_score": away_score,
            "status": status,
            "starts_at": timestamp,
            "date": event.get("dateEvent", ""),
            "followed_team_ids": [followed_team_id],
            "thumbnail_url": event.get("strThumb", "") or "",
            "provider": "thesportsdb",
        }

    @classmethod
    def _normalize_espn_event(
        cls, event: dict[str, Any], followed_team: SportsTeam
    ) -> dict[str, Any]:
        competition = (event.get("competitions") or [{}])[0]
        competitors = competition.get("competitors") or []
        home = next(
            (item for item in competitors if item.get("homeAway") == "home"), {}
        )
        away = next(
            (item for item in competitors if item.get("homeAway") == "away"), {}
        )
        status_type = (competition.get("status") or {}).get("type") or {}
        state = status_type.get("state", "pre")
        has_score = state in {"in", "post"}
        starts_at = event.get("date") or competition.get("date") or ""
        event_id = event.get("id") or competition.get("id") or ""
        season = event.get("season") or {}
        return {
            "id": f"espn-{followed_team.sport}-{event_id}",
            "name": event.get("name") or event.get("shortName") or "",
            "league": followed_team.league,
            "season": str(season.get("year", "")) if isinstance(season, dict) else str(season),
            "home_team": cls._espn_team_name(home, "Home"),
            "away_team": cls._espn_team_name(away, "Away"),
            "home_score": cls._espn_score(home) if has_score else None,
            "away_score": cls._espn_score(away) if has_score else None,
            "status": status_type.get("shortDetail")
            or status_type.get("description")
            or ("Scheduled" if state == "pre" else "In progress"),
            "starts_at": starts_at,
            "date": starts_at[:10],
            "followed_team_ids": [followed_team.id],
            "thumbnail_url": followed_team.badge_url,
            "provider": "espn",
        }

    @staticmethod
    def _espn_team_name(competitor: dict[str, Any], fallback: str) -> str:
        team = competitor.get("team") or {}
        return team.get("displayName") or team.get("shortDisplayName") or fallback

    @staticmethod
    def _espn_score(competitor: dict[str, Any]) -> str | None:
        score = competitor.get("score")
        if isinstance(score, dict):
            value = score.get("displayValue")
            return str(value) if value is not None else None
        return str(score) if score is not None else None

    @staticmethod
    def _normalize_college_event(game: dict[str, Any], league: str) -> dict[str, Any]:
        home = game.get("home") or {}
        away = game.get("away") or {}
        home_names = home.get("names") or {}
        away_names = away.get("names") or {}
        state = (game.get("gameState") or "").casefold()
        if state == "final":
            status = game.get("finalMessage") or "Final"
        elif state == "live":
            status = " ".join(
                part for part in (game.get("currentPeriod"), game.get("contestClock")) if part
            )
        else:
            status = game.get("startTime") or "Scheduled"
        starts_at = ""
        try:
            starts_at = datetime.fromtimestamp(int(game.get("startTimeEpoch")), UTC).isoformat()
        except (TypeError, ValueError, OSError):
            starts_at = game.get("startDate") or ""
        return {
            "id": f"ncaa-{game.get('gameID', '')}",
            "name": game.get("title", ""),
            "league": league,
            "season": "",
            "home_team": home_names.get("short") or home_names.get("full") or "Home",
            "away_team": away_names.get("short") or away_names.get("full") or "Away",
            "home_score": home.get("score") if state in {"final", "live"} else None,
            "away_score": away.get("score") if state in {"final", "live"} else None,
            "status": status,
            "starts_at": starts_at,
            "date": game.get("startDate", ""),
            "followed_team_ids": [],
            "thumbnail_url": "",
            "provider": "ncaa",
        }
