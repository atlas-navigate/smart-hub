import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from smart_hub.config import RuntimeConfig
from smart_hub.main import create_app
from smart_hub.time_utils import UTC


def make_client(tmp_path, *, update_enabled=False):
    runtime = RuntimeConfig(
        data_dir=tmp_path,
        host="127.0.0.1",
        port=8080,
        log_level="info",
        update_enabled=update_enabled,
    )
    return TestClient(create_app(runtime))


def test_health_and_static_dashboard(tmp_path):
    with make_client(tmp_path) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        page = client.get("/")
        assert page.status_code == 200
        assert "Smart Hub" in page.text
        assert 'data-close-dialog="task-dialog"' in page.text
        assert 'data-close-dialog="settings-dialog"' in page.text
        assert 'id="market-list"' in page.text
        assert 'id="todo-list"' in page.text
        assert 'id="todo-dialog"' in page.text
        assert 'data-module="weather"' in page.text
        assert 'id="module-layout-editor"' in page.text
        assert 'data-settings-panel="software"' in page.text
        assert 'id="software-update-button"' in page.text


def test_managed_software_update_status_and_request(tmp_path):
    with make_client(tmp_path) as client:
        status = client.get("/api/system/update")
        assert status.status_code == 200
        assert status.json()["enabled"] is False
        assert client.post("/api/system/update").status_code == 503

    with make_client(tmp_path, update_enabled=True) as client:
        initial = client.get("/api/system/update").json()
        assert initial["enabled"] is True
        assert initial["state"] == "idle"

        queued = client.post("/api/system/update")
        assert queued.status_code == 202
        assert queued.json()["queued"] is True
        assert queued.json()["state"] == "queued"
        assert (tmp_path / "update-request").is_file()

        (tmp_path / "update-status.json").write_text(
            '{"state":"current","message":"Smart Hub is up to date",'
            '"checked_at":"2026-07-17T00:00:00+00:00","current_commit":"abc123"}',
            encoding="utf-8",
        )
        (tmp_path / "update-request").unlink()
        current = client.get("/api/system/update").json()
        assert current["state"] == "current"
        assert current["current_commit"] == "abc123"


def test_settings_mask_and_preserve_secrets(tmp_path):
    with make_client(tmp_path) as client:
        initial = client.get("/api/settings").json()
        assert initial["home_assistant"]["token"] == ""
        assert initial["home_assistant"]["token_configured"] is False
        assert initial["home_assistant"]["url"] == "http://127.0.0.1:8123"

        saved = client.patch(
            "/api/settings",
            json={
                "general": {"hub_name": "Kitchen Hub"},
                "home_assistant": {"token": "super-secret-token"},
                "sports": {"api_key": "sports-secret"},
                "market": {"api_key": "market-secret", "symbols": ["aapl", "msft"]},
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["general"]["hub_name"] == "Kitchen Hub"
        assert body["home_assistant"]["token"] == ""
        assert body["home_assistant"]["token_configured"] is True
        assert body["sports"]["api_key"] == ""
        assert body["sports"]["api_key_configured"] is True
        assert body["market"]["api_key"] == ""
        assert body["market"]["api_key_configured"] is True
        assert body["market"]["symbols"] == ["AAPL", "MSFT"]

        preserved = client.patch(
            "/api/settings",
            json={
                "home_assistant": {"token": ""},
                "sports": {"api_key": ""},
                "market": {"api_key": ""},
            },
        )
        assert preserved.status_code == 200
        persisted = client.app.state.db.get_settings()
        assert persisted.home_assistant.token == "super-secret-token"
        assert persisted.sports.api_key == "sports-secret"
        assert persisted.market.api_key == "market-secret"


def test_dashboard_module_layout_is_persistent_and_complete(tmp_path):
    with make_client(tmp_path) as client:
        saved = client.patch(
            "/api/settings",
            json={
                "display": {
                    "modules": [
                        {"id": "productivity", "enabled": True, "columns": 12},
                        {"id": "weather", "enabled": False, "columns": 6},
                    ]
                }
            },
        )
        assert saved.status_code == 200
        modules = saved.json()["display"]["modules"]
        assert modules[0] == {"id": "productivity", "enabled": True, "columns": 12}
        assert modules[1] == {"id": "weather", "enabled": False, "columns": 6}
        assert {module["id"] for module in modules} == {
            "weather",
            "calendar",
            "tasks",
            "news",
            "sports",
            "market",
            "productivity",
        }

        all_hidden = [{**module, "enabled": False} for module in modules]
        rejected = client.patch("/api/settings", json={"display": {"modules": all_hidden}})
        assert rejected.status_code == 422


def test_home_assistant_sync_publishes_every_module(tmp_path):
    with make_client(tmp_path) as client:
        configured = client.patch(
            "/api/settings",
            json={
                "home_assistant": {
                    "url": "http://homeassistant.local:8123",
                    "token": "test-token",
                    "sync_dashboard_sensors": True,
                }
            },
        )
        assert configured.status_code == 200

        dashboard = client.app.state.dashboard
        dashboard.weather.get_forecast = AsyncMock(
            return_value={
                "location": "Test Home",
                "temperature_unit": "°F",
                "current": {"temperature": 72, "condition": "Clear"},
                "daily": [],
            }
        )
        dashboard.news.get_headlines = AsyncMock(return_value={"headlines": []})
        dashboard.sports.get_scores = AsyncMock(return_value={"events": []})
        dashboard.market.get_quotes = AsyncMock(return_value={"quotes": []})
        dashboard.home_assistant.get_calendar_events = AsyncMock(return_value={"events": []})
        dashboard.home_assistant.publish_sensor = AsyncMock()

        response = client.post("/api/dashboard/sync-home-assistant")
        assert response.status_code == 202
        assert response.json()["published"] == 8
        entity_ids = {
            call.args[1] for call in dashboard.home_assistant.publish_sensor.await_args_list
        }
        assert entity_ids == {
            "sensor.smart_hub_status",
            "sensor.smart_hub_weather",
            "sensor.smart_hub_calendar",
            "sensor.smart_hub_tasks",
            "sensor.smart_hub_headlines",
            "sensor.smart_hub_sports",
            "sensor.smart_hub_market",
            "sensor.smart_hub_productivity",
        }


def test_task_lifecycle(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post(
            "/api/tasks",
            json={
                "kind": "timer",
                "title": "Tea",
                "duration_seconds": 600,
                "action": {"type": "local", "message": "Tea is ready"},
            },
        )
        assert created.status_code == 201
        task = created.json()
        assert task["kind"] == "timer"
        assert task["enabled"] is True

        tasks = client.get("/api/tasks").json()
        assert [item["id"] for item in tasks] == [task["id"]]

        updated = client.patch(f"/api/tasks/{task['id']}", json={"title": "Green tea"})
        assert updated.status_code == 200
        assert updated.json()["title"] == "Green tea"

        deleted = client.delete(f"/api/tasks/{task['id']}")
        assert deleted.status_code == 204
        assert client.get("/api/tasks").json() == []


def test_assigned_todo_lifecycle_and_dashboard_progress(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post(
            "/api/todos",
            json={
                "title": "Finish the project brief",
                "assignee": "Alex",
                "progress": 35,
                "due_on": "2026-07-24",
                "notes": "Review the final outline",
            },
        )
        assert created.status_code == 201
        todo = created.json()
        assert todo["assignee"] == "Alex"
        assert todo["progress"] == 35
        assert todo["completed_at"] is None

        assert client.get("/api/todos?include_completed=false").json()[0]["id"] == todo["id"]

        completed = client.patch(f"/api/todos/{todo['id']}", json={"progress": 100})
        assert completed.status_code == 200
        assert completed.json()["completed_at"] is not None
        assert client.get("/api/todos?include_completed=false").json() == []

        dashboard = client.app.state.dashboard
        dashboard.weather.get_forecast = AsyncMock(return_value={"current": None})
        dashboard.news.get_headlines = AsyncMock(return_value={"headlines": []})
        dashboard.sports.get_scores = AsyncMock(return_value={"events": []})
        dashboard.market.get_quotes = AsyncMock(return_value={"quotes": []})
        dashboard.home_assistant.get_calendar_events = AsyncMock(return_value={"events": []})
        productivity = client.get("/api/dashboard").json()["productivity"]
        assert productivity["overall_progress"] == 100
        assert productivity["completed_count"] == 1
        assert productivity["assignees"] == ["Alex"]

        reopened = client.patch(f"/api/todos/{todo['id']}", json={"progress": 60})
        assert reopened.json()["completed_at"] is None

        deleted = client.delete(f"/api/todos/{todo['id']}")
        assert deleted.status_code == 204
        assert client.get("/api/todos").json() == []


def test_rejects_past_one_time_task(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/tasks",
            json={
                "kind": "reminder",
                "title": "Already missed",
                "due_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            },
        )
        assert response.status_code == 422


def test_recurring_schedule_is_saved(tmp_path):
    with make_client(tmp_path) as client:
        due_at = datetime.now(UTC) + timedelta(hours=2)
        response = client.post(
            "/api/tasks",
            json={
                "kind": "automation",
                "title": "Turn on porch lights",
                "due_at": due_at.isoformat(),
                "recurrence": {
                    "frequency": "weekdays",
                    "weekdays": [0, 2, 4],
                    "timezone": "America/New_York",
                },
                "action": {"type": "home_assistant_service", "service": "light.turn_on"},
            },
        )
        assert response.status_code == 201
        schedule = response.json()
        assert schedule["kind"] == "automation"
        assert schedule["recurrence"]["weekdays"] == [0, 2, 4]
        assert schedule["action"]["service"] == "light.turn_on"


def test_voice_can_create_display_timer(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/voice/query",
            json={
                "query": "Create a hub timer",
                "kind": "timer",
                "minutes": 5,
                "title": "Pasta",
            },
        )
        assert response.status_code == 200
        assert response.json()["category"] == "task_created"
        tasks = client.get("/api/tasks").json()
        assert tasks[0]["title"] == "Pasta"
        assert tasks[0]["kind"] == "timer"


def test_voice_can_manage_and_report_assigned_todos(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post(
            "/api/voice/query",
            json={
                "query": "Add prepare slides for Jordan",
                "todo_action": "create",
                "title": "Prepare slides",
                "assignee": "Jordan",
            },
        )
        assert created.status_code == 200
        assert created.json()["category"] == "productivity_created"

        updated = client.post(
            "/api/voice/query",
            json={
                "query": "Set prepare slides to 45 percent",
                "todo_action": "update",
                "title": "Prepare slides",
                "progress": 45,
            },
        )
        assert updated.json()["category"] == "productivity_updated"
        assert "45 percent" in updated.json()["speech"]

        assigned = client.post(
            "/api/voice/query",
            json={"query": "What is Jordan working on?", "assignee": "Jordan"},
        )
        assert assigned.json()["category"] == "productivity_assignee"
        assert "Prepare slides" in assigned.json()["speech"]

        completed = client.post(
            "/api/voice/query",
            json={
                "query": "Mark prepare slides complete",
                "todo_action": "complete",
                "title": "Prepare slides",
            },
        )
        assert completed.json()["category"] == "productivity_updated"
        assert client.get("/api/todos").json()[0]["progress"] == 100

        dashboard = client.app.state.dashboard
        dashboard.weather.get_forecast = AsyncMock(return_value={"current": None})
        dashboard.news.get_headlines = AsyncMock(return_value={"headlines": []})
        dashboard.sports.get_scores = AsyncMock(return_value={"events": []})
        dashboard.market.get_quotes = AsyncMock(return_value={"quotes": []})
        dashboard.home_assistant.get_calendar_events = AsyncMock(return_value={"events": []})
        report = client.post(
            "/api/voice/query", json={"query": "What is on my hub to-do list?"}
        )
        assert report.json()["category"] == "productivity"
        assert "100 percent complete" in report.json()["speech"]


def test_scheduler_fires_timer_and_creates_alert(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post(
            "/api/tasks",
            json={"kind": "timer", "title": "Quick timer", "duration_seconds": 1},
        )
        assert created.status_code == 201

        deadline = time.monotonic() + 3
        alerts = []
        while time.monotonic() < deadline:
            alerts = client.get("/api/alerts?unacknowledged=true").json()
            if alerts:
                break
            time.sleep(0.1)

        assert alerts[0]["title"] == "Quick timer"
        assert client.get("/api/tasks").json() == []
