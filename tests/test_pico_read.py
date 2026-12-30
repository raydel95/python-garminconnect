"""Synthetic inputs only."""

import json
from unittest.mock import patch

import pytest

from garminconnect import pico_read as cli


@pytest.fixture
def api():
    with patch.object(cli, "open_session") as session:
        yield session.return_value.__enter__.return_value


def run(capsys, command):
    assert cli.main(command.split()) == 0
    out, err = capsys.readouterr()
    assert not err and "PRIVATE" not in out
    return json.loads(out)["data"]


def test_activity(api, capsys):
    api.get_activities.return_value = [
        {
            "startTimeGMT": "2024-07-02 01:00:00",
            "activityType": {"typeKey": "walk"},
            "distance": 0,
            "movingDuration": 10,
            "elapsedDuration": 12,
            "averageHR": 99,
            "aerobicTrainingEffect": 1.5,
            "activityTrainingLoad": 8,
            "other": "PRIVATE",
        }
    ]
    data = run(capsys, "last")
    assert data["start_local"] == "2024-07-01T18:00:00-07:00"
    assert data["start_utc"] == "2024-07-02T01:00:00+00:00"
    assert data["distance_m"] == 0 and data["max_hr_bpm"] is None
    assert data["sport"] == "walk" and data["training_load"] == 8
    assert data["moving_s"] == 10 and data["elapsed_s"] == 12
    api.get_activities.assert_called_once_with(0, 1)
    assert len(api.method_calls) == 1
    api.get_activities.return_value = []
    assert run(capsys, "last") is None


def test_metrics(api, capsys):
    api.get_user_summary.return_value = {
        "totalSteps": 0,
        "activeKilocalories": float("nan"),
        "other": "PRIVATE",
    }
    data = run(capsys, "metrics --date 2024-02-29")
    assert data["steps"] == 0 and data["active_kcal"] is None
    api.get_user_summary.assert_called_once_with("2024-02-29")
    assert (
        run(capsys, "metrics")["date"]
        == cli.datetime.now(cli.ZoneInfo("America/Los_Angeles")).date().isoformat()
    )


def test_lists(api, capsys):
    template = {
        "workoutId": 7,
        "workoutName": "Example",
        "sportType": {"sportTypeKey": "run"},
        "other": "PRIVATE",
    }
    api.get_workouts.return_value = [template, template]
    assert run(capsys, "workouts --limit 1") == [
        {"name": "Example", "sport": "run", "workout_id": 7}
    ]
    api.get_workouts.assert_called_once_with(limit=1)
    api.get_scheduled_workouts_by_period.return_value = [
        {"workout": template, "date": "2024-01-01", "workoutScheduleId": 9}
    ] * 2
    rows = run(capsys, "calendar --start 2024-01-01 --end 2024-01-31 --limit 1")
    assert len(rows) == 1 and rows[0]["schedule_id"] == 9 and rows[0]["workout_id"] == 7
    api.get_scheduled_workouts_by_period.assert_called_once_with(
        "2024-01-01", "2024-01-31"
    )


def test_status(api, capsys):
    api.get_workouts.return_value = [{"other": "PRIVATE"}]
    assert run(capsys, "status") == {"connected": True}
    api.get_workouts.side_effect = RuntimeError("PRIVATE")
    assert cli.main(["status"]) == 1
    out, err = capsys.readouterr()
    assert not err and json.loads(out) == {"ok": False, "error": "read_failed"}


@pytest.mark.parametrize(
    "cmd",
    [
        "delete",
        "workouts",
        "workouts --limit 0",
        "workouts --limit 21",
        "last --tz PRIVATE",
        "metrics --date 2023-02-29",
        "calendar --limit 1",
        "calendar --start 2024-01-01 --end 2024-02-01 --limit 2",
        "calendar --start 2024-01-02 --end 2024-01-01 --limit 2",
    ],
)
def test_invalid(cmd, capsys):
    with patch.object(cli, "open_session") as session:
        assert cli.main(cmd.split()) == 2
        session.assert_not_called()
    out, err = capsys.readouterr()
    assert not err and json.loads(out) == {"ok": False, "error": "invalid_arguments"}


CALENDAR = "calendar --start 2025-02-01 --end 2025-02-02 --limit 1"
ENTRY = {"calendarDate": "2025-02-01", "scheduleId": 8, "workout": {"workoutId": 3}}


def test_empty_status(api, capsys):
    api.get_workouts.return_value = []
    assert run(capsys, "status") == {"connected": True}


@pytest.mark.parametrize(
    ("command", "method", "payload"),
    [
        ("status", "get_workouts", None),
        ("status", "get_workouts", {"error": "PRIVATE"}),
        ("status", "get_workouts", ["PRIVATE"]),
        ("last", "get_activities", {}),
        ("last", "get_activities", [{"error": "PRIVATE"}]),
        ("metrics", "get_user_summary", {"error": "PRIVATE"}),
        (
            "metrics --date 2025-02-01",
            "get_user_summary",
            {"calendarDate": "2025-02-02", "totalSteps": 2},
        ),
        ("workouts --limit 1", "get_workouts", [{}]),
    ],
)
def test_unexpected_shape(api, capsys, command, method, payload):
    getattr(api, method).return_value = payload
    assert cli.main(command.split()) == 1
    assert capsys.readouterr() == ('{"ok":false,"error":"read_failed"}\n', "")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"items": []},
        [{}],
        [ENTRY, {"error": "PRIVATE"}],
        [{"date": "2025-02-01"}],
        [{"workoutName": "PRIVATE"}],
        [{**ENTRY, "workout": []}],
        [{**ENTRY, "calendarDate": "invalid"}],
        [{**ENTRY, "date": "2025-02-02"}],
        [{**ENTRY, "calendarDate": "2025-02-03"}],
    ],
)
def test_bad_calendar(api, capsys, payload):
    api.get_scheduled_workouts_by_period.return_value = payload
    assert cli.main(CALENDAR.split()) == 1
    assert capsys.readouterr() == ('{"ok":false,"error":"read_failed"}\n', "")


@pytest.mark.parametrize("count", [0, 1, 2])
def test_calendar_bounds(api, capsys, count):
    api.get_scheduled_workouts_by_period.return_value = [ENTRY] * count
    assert cli.main(CALENDAR.split()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["coverage"] == {
        "start": "2025-02-01",
        "end": "2025-02-02",
        "limit": 1,
        "truncated": count > 1,
        "source": "workoutScheduleByPeriod",
        "adaptive_plans_included": False,
    }
    assert len(result["data"]) == min(count, 1)
    if count:
        assert result["data"][0]["schedule_id"] == 8
        assert result["data"][0]["date"] == "2025-02-01"


def test_flat_calendar(api, capsys):
    api.get_scheduled_workouts_by_period.return_value = [
        {"scheduledDate": "2025-02-02", "workoutName": "Example"}
    ]
    assert run(capsys, CALENDAR)[0]["name"] == "Example"
