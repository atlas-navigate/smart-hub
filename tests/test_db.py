from datetime import datetime
from zoneinfo import ZoneInfo

from smart_hub.db import Database, next_occurrence
from smart_hub.models import Recurrence, TaskCreate
from smart_hub.time_utils import UTC


def test_daily_recurrence_preserves_wall_time_across_dst():
    eastern = ZoneInfo("America/New_York")
    due = datetime(2025, 11, 1, 8, 0, tzinfo=eastern)
    following = next_occurrence(
        due,
        Recurrence(frequency="daily", timezone="America/New_York"),
        due,
    )
    assert following is not None
    assert following.astimezone(eastern).date().isoformat() == "2025-11-02"
    assert following.astimezone(eastern).hour == 8
    assert following.utcoffset().total_seconds() == 0


def test_weekday_recurrence_skips_weekend():
    eastern = ZoneInfo("America/New_York")
    friday = datetime(2026, 7, 17, 9, 0, tzinfo=eastern)
    following = next_occurrence(
        friday,
        Recurrence(frequency="weekdays", weekdays=[0, 1, 2, 3, 4], timezone="America/New_York"),
        friday,
    )
    assert following.astimezone(eastern).date().isoformat() == "2026-07-20"


def test_claim_due_one_time_task(tmp_path):
    db = Database(tmp_path / "hub.db")
    db.initialize()
    due = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    task = db.create_task(TaskCreate(kind="alarm", title="Wake", due_at=due), due)

    claimed = db.claim_due_tasks(datetime(2026, 1, 1, 12, 0, 1, tzinfo=UTC))
    assert [item.id for item in claimed] == [task.id]
    assert db.list_tasks() == []
    assert db.get_task(task.id).status == "fired"
    assert db.claim_due_tasks(datetime(2026, 1, 1, 12, 1, tzinfo=UTC)) == []
