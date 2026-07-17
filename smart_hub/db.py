"""Small SQLite persistence layer optimized for an appliance-style deployment."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from smart_hub.models import (
    AppSettings,
    Recurrence,
    Task,
    TaskAction,
    TaskCreate,
    TaskUpdate,
    TodoCreate,
    TodoItem,
    TodoUpdate,
)
from smart_hub.time_utils import UTC


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def next_occurrence(due_at: datetime, recurrence: Recurrence, after: datetime) -> datetime | None:
    """Return the next local-wall-clock recurrence strictly after ``after``."""
    if recurrence.frequency == "none":
        return None

    zone = ZoneInfo(recurrence.timezone)
    original = due_at.astimezone(zone)
    local_time = time(
        hour=original.hour,
        minute=original.minute,
        second=original.second,
        microsecond=original.microsecond,
    )
    cursor = max(after.astimezone(zone).date(), original.date())

    for offset in range(0, 370):
        candidate_date = cursor + timedelta(days=offset)
        if recurrence.frequency == "daily":
            allowed = True
        elif recurrence.frequency == "weekly":
            allowed = candidate_date.weekday() == original.weekday()
        else:
            allowed = candidate_date.weekday() in recurrence.weekdays
        if not allowed:
            continue
        candidate = datetime.combine(candidate_date, local_time, tzinfo=zone)
        if candidate > after.astimezone(zone) and candidate > original:
            return candidate.astimezone(UTC)
    return None


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS app_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            due_at TEXT NOT NULL,
            recurrence_json TEXT NOT NULL,
            action_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            fired_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(enabled, status, due_at);
        CREATE TABLE IF NOT EXISTS todos (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            assignee TEXT NOT NULL DEFAULT '',
            progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            due_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            completed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_todos_progress_due
            ON todos(progress, due_on, updated_at DESC);
        CREATE TABLE IF NOT EXISTS alerts (
            id TEXT PRIMARY KEY,
            task_id TEXT,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_alerts_created ON alerts(created_at DESC);
        """
        with self._lock, self._connect() as connection:
            connection.executescript(schema)
            existing = connection.execute("SELECT id FROM app_config WHERE id = 1").fetchone()
            if not existing:
                now = to_iso(utc_now())
                connection.execute(
                    "INSERT INTO app_config(id, value, updated_at) VALUES(1, ?, ?)",
                    (AppSettings().model_dump_json(), now),
                )

    def get_settings(self) -> AppSettings:
        with self._lock, self._connect() as connection:
            row = connection.execute("SELECT value FROM app_config WHERE id = 1").fetchone()
        return AppSettings.model_validate_json(row["value"])

    def save_settings(self, settings: AppSettings) -> AppSettings:
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE app_config SET value = ?, updated_at = ? WHERE id = 1",
                (settings.model_dump_json(), to_iso(utc_now())),
            )
        return settings

    def create_task(self, payload: TaskCreate, due_at: datetime) -> Task:
        task_id = str(uuid.uuid4())
        now = utc_now()
        values = (
            task_id,
            payload.kind,
            payload.title,
            to_iso(due_at),
            payload.recurrence.model_dump_json(),
            payload.action.model_dump_json(),
            1,
            "active",
            to_iso(now),
            to_iso(now),
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tasks(
                    id, kind, title, due_at, recurrence_json, action_json,
                    enabled, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_from_row(row)

    def get_task(self, task_id: str) -> Task | None:
        with self._lock, self._connect() as connection:
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_from_row(row) if row else None

    def list_tasks(self, include_inactive: bool = False) -> list[Task]:
        query = "SELECT * FROM tasks"
        if not include_inactive:
            query += " WHERE enabled = 1 AND status = 'active'"
        query += " ORDER BY due_at ASC"
        with self._lock, self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [self._task_from_row(row) for row in rows]

    def update_task(self, task_id: str, payload: TaskUpdate) -> Task | None:
        current = self.get_task(task_id)
        if current is None:
            return None
        changes: dict[str, Any] = payload.model_dump(exclude_unset=True)
        title = changes.get("title", current.title)
        due_at = changes.get("due_at", current.due_at)
        recurrence = changes.get("recurrence", current.recurrence)
        action = changes.get("action", current.action)
        enabled = changes.get("enabled", current.enabled)
        if isinstance(recurrence, dict):
            recurrence = Recurrence.model_validate(recurrence)
        if isinstance(action, dict):
            action = TaskAction.model_validate(action)
        status = "active" if enabled else "paused"
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE tasks SET title = ?, due_at = ?, recurrence_json = ?, action_json = ?,
                    enabled = ?, status = ?, updated_at = ? WHERE id = ?
                """,
                (
                    title,
                    to_iso(due_at),
                    recurrence.model_dump_json(),
                    action.model_dump_json(),
                    int(enabled),
                    status,
                    to_iso(utc_now()),
                    task_id,
                ),
            )
            row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_from_row(row)

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as connection:
            result = connection.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        return result.rowcount > 0

    def create_todo(self, payload: TodoCreate) -> TodoItem:
        todo_id = str(uuid.uuid4())
        now = utc_now()
        completed_at = now if payload.progress == 100 else None
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO todos(
                    id, title, assignee, progress, due_on, notes,
                    completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    todo_id,
                    payload.title,
                    payload.assignee,
                    payload.progress,
                    payload.due_on.isoformat() if payload.due_on else None,
                    payload.notes,
                    to_iso(completed_at) if completed_at else None,
                    to_iso(now),
                    to_iso(now),
                ),
            )
            row = connection.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return self._todo_from_row(row)

    def get_todo(self, todo_id: str) -> TodoItem | None:
        with self._lock, self._connect() as connection:
            row = connection.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return self._todo_from_row(row) if row else None

    def list_todos(self, include_completed: bool = True) -> list[TodoItem]:
        query = "SELECT * FROM todos"
        if not include_completed:
            query += " WHERE progress < 100"
        query += """
            ORDER BY
                CASE WHEN progress = 100 THEN 1 ELSE 0 END,
                CASE WHEN due_on IS NULL THEN 1 ELSE 0 END,
                due_on ASC,
                updated_at DESC
        """
        with self._lock, self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [self._todo_from_row(row) for row in rows]

    def update_todo(self, todo_id: str, payload: TodoUpdate) -> TodoItem | None:
        current = self.get_todo(todo_id)
        if current is None:
            return None
        changes = payload.model_dump(exclude_unset=True)
        title = changes.get("title", current.title)
        assignee = changes.get("assignee", current.assignee)
        progress = changes.get("progress", current.progress)
        due_on = changes.get("due_on", current.due_on)
        notes = changes.get("notes", current.notes)
        now = utc_now()
        completed_at = current.completed_at or now if progress == 100 else None
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE todos SET title = ?, assignee = ?, progress = ?, due_on = ?,
                    notes = ?, completed_at = ?, updated_at = ? WHERE id = ?
                """,
                (
                    title,
                    assignee,
                    progress,
                    due_on.isoformat() if due_on else None,
                    notes,
                    to_iso(completed_at) if completed_at else None,
                    to_iso(now),
                    todo_id,
                ),
            )
            row = connection.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return self._todo_from_row(row)

    def delete_todo(self, todo_id: str) -> bool:
        with self._lock, self._connect() as connection:
            result = connection.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
        return result.rowcount > 0

    def claim_due_tasks(self, now: datetime) -> list[Task]:
        """Claim due work and advance recurrences before actions are performed."""
        claimed: list[Task] = []
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE enabled = 1 AND status = 'active' AND due_at <= ?
                ORDER BY due_at ASC
                """,
                (to_iso(now),),
            ).fetchall()
            for row in rows:
                task = self._task_from_row(row)
                following = next_occurrence(task.due_at, task.recurrence, now)
                if following is None:
                    connection.execute(
                        """
                        UPDATE tasks SET enabled = 0, status = 'fired', fired_at = ?, updated_at = ?
                        WHERE id = ? AND enabled = 1
                        """,
                        (to_iso(now), to_iso(now), task.id),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE tasks SET due_at = ?, fired_at = ?, updated_at = ?
                        WHERE id = ? AND enabled = 1
                        """,
                        (to_iso(following), to_iso(now), to_iso(now), task.id),
                    )
                claimed.append(task)
            connection.commit()
        return claimed

    def create_alert(self, task_id: str | None, title: str, message: str) -> dict[str, Any]:
        alert_id = str(uuid.uuid4())
        created_at = utc_now()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO alerts(id, task_id, title, message, created_at, acknowledged)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (alert_id, task_id, title, message, to_iso(created_at)),
            )
        return {
            "id": alert_id,
            "task_id": task_id,
            "title": title,
            "message": message,
            "created_at": created_at,
            "acknowledged": False,
        }

    def list_alerts(
        self, unacknowledged_only: bool = False, limit: int = 50
    ) -> list[dict[str, Any]]:
        where = "WHERE acknowledged = 0" if unacknowledged_only else ""
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM alerts {where} ORDER BY created_at DESC LIMIT ?",  # noqa: S608
                (limit,),
            ).fetchall()
        return [self._alert_from_row(row) for row in rows]

    def acknowledge_alert(self, alert_id: str) -> bool:
        with self._lock, self._connect() as connection:
            result = connection.execute(
                "UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,)
            )
        return result.rowcount > 0

    def prune_alerts(self, older_than: datetime) -> int:
        with self._lock, self._connect() as connection:
            result = connection.execute(
                "DELETE FROM alerts WHERE acknowledged = 1 AND created_at < ?",
                (to_iso(older_than),),
            )
        return result.rowcount

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> Task:
        return Task(
            id=row["id"],
            kind=row["kind"],
            title=row["title"],
            due_at=from_iso(row["due_at"]),
            recurrence=Recurrence.model_validate_json(row["recurrence_json"]),
            action=TaskAction.model_validate_json(row["action_json"]),
            enabled=bool(row["enabled"]),
            status=row["status"],
            fired_at=from_iso(row["fired_at"]),
            created_at=from_iso(row["created_at"]),
            updated_at=from_iso(row["updated_at"]),
        )

    @staticmethod
    def _alert_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "task_id": row["task_id"],
            "title": row["title"],
            "message": row["message"],
            "created_at": from_iso(row["created_at"]),
            "acknowledged": bool(row["acknowledged"]),
        }

    @staticmethod
    def _todo_from_row(row: sqlite3.Row) -> TodoItem:
        return TodoItem(
            id=row["id"],
            title=row["title"],
            assignee=row["assignee"],
            progress=row["progress"],
            due_on=date.fromisoformat(row["due_on"]) if row["due_on"] else None,
            notes=row["notes"],
            completed_at=from_iso(row["completed_at"]),
            created_at=from_iso(row["created_at"]),
            updated_at=from_iso(row["updated_at"]),
        )

    def seed_tasks(self, tasks: Iterable[tuple[TaskCreate, datetime]]) -> None:
        for payload, due_at in tasks:
            self.create_task(payload, due_at)
