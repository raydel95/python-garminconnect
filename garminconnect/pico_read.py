"""Bounded read-only Garmin summaries for explicitly requested operations."""

import argparse
import json
import math
import sys
from datetime import UTC, date, datetime
from typing import Any, Never
from zoneinfo import ZoneInfo

from . import Garmin
from .pico_session import open_session

type Row = dict[str, Any]


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> Never:
        raise ValueError


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Verify saved access")
    for name in ("last", "metrics"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--tz", default="America/Los_Angeles", help="IANA zone")
        if name == "metrics":
            sub.add_argument("--date", type=date.fromisoformat, metavar="YYYY-MM-DD")
    for name in ("workouts", "calendar"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--limit", type=int, required=True, help="1 to 20")
        if name == "calendar":
            for flag in ("--start", "--end"):
                sub.add_argument(flag, required=True, type=date.fromisoformat)
    args = parser.parse_args(argv)
    if not 1 <= getattr(args, "limit", 1) <= 20:
        raise ValueError
    if args.command == "calendar" and not 0 <= (args.end - args.start).days < 31:
        raise ValueError
    if hasattr(args, "tz"):
        args.zone = ZoneInfo(args.tz)
    return args


def _numbers(row: Row, **fields: str) -> Row:
    def clean(value: object) -> int | float | None:
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            return value
        return None

    return {key: clean(row.get(field)) for key, field in fields.items()}


def _label(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _activity(row: Row, zone: ZoneInfo) -> Row:
    stamp = _label(row.get("startTimeGMT"))
    start = None
    if stamp:
        try:
            parsed = datetime.fromisoformat(stamp)
            start = (
                parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            )
        except ValueError:
            pass
    return {
        "name": _label(row.get("activityName")),
        "sport": _label((row.get("activityType") or {}).get("typeKey")),
        "start_utc": start.isoformat() if start else None,
        "start_local": start.astimezone(zone).isoformat() if start else None,
        **_numbers(
            row,
            activity_id="activityId",
            elapsed_s="elapsedDuration",
            moving_s="movingDuration",
            distance_m="distance",
            avg_hr_bpm="averageHR",
            max_hr_bpm="maxHR",
            calories_kcal="calories",
            aerobic_effect="aerobicTrainingEffect",
            anaerobic_effect="anaerobicTrainingEffect",
            training_load="activityTrainingLoad",
        ),
    }


def _rows(value: object) -> list[Row]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError
    return value


def _workout(row: Row) -> Row:
    item = row.get("workout", row)
    result = {
        "name": _label(item.get("workoutName")),
        "sport": _label((item.get("sportType") or {}).get("sportTypeKey")),
        **_numbers(item, workout_id="workoutId"),
    }
    if result["name"] is None and result["workout_id"] is None:
        raise ValueError
    return result


def _scheduled(row: Row, start: date, end: date) -> Row:
    result = _workout(row)
    days = {
        date.fromisoformat(row[key])
        for key in ("calendarDate", "date", "scheduledDate")
        if row.get(key) is not None
    }
    if len(days) != 1:
        raise ValueError
    day = days.pop()
    if not start <= day <= end:
        raise ValueError
    key = "workoutScheduleId" if "workoutScheduleId" in row else "scheduleId"
    return {**result, "date": day.isoformat(), **_numbers(row, schedule_id=key)}


def _read(client: Garmin, args: argparse.Namespace) -> Row | list[Row] | None:
    match args.command:
        case "status":
            _rows(client.get_workouts(limit=1))
            return {"connected": True}
        case "last":
            rows = _rows(client.get_activities(0, 1))
            if not rows:
                return None
            activity = _activity(rows[0], args.zone)
            if all(value is None for value in activity.values()):
                raise ValueError
            return activity
        case "metrics":
            day = (args.date or datetime.now(args.zone).date()).isoformat()
            summary = client.get_user_summary(day)
            metrics = {
                "date": day,
                **_numbers(
                    summary,
                    steps="totalSteps",
                    distance_m="totalDistanceMeters",
                    resting_hr_bpm="restingHeartRate",
                    active_kcal="activeKilocalories",
                    total_kcal="totalKilocalories",
                ),
            }
            if summary.get("calendarDate", day) != day or all(
                value is None for key, value in metrics.items() if key != "date"
            ):
                raise ValueError
            return metrics
        case "workouts":
            return [
                _workout(row)
                for row in _rows(client.get_workouts(limit=args.limit))[: args.limit]
            ]
        case "calendar":
            items = client.get_scheduled_workouts_by_period(
                args.start.isoformat(), args.end.isoformat()
            )
            return [_scheduled(row, args.start, args.end) for row in _rows(items)]
        case _:
            raise ValueError


def main(argv: list[str] | None = None) -> int:
    """Emit one JSON result without exposing upstream errors."""
    try:
        args = _parse(argv)
    except Exception:
        sys.stdout.write('{"ok":false,"error":"invalid_arguments"}' + "\n")
        return 2
    try:
        with open_session() as client:
            data = _read(client, args)
        response: Row = {"ok": True, "data": data}
        if args.command == "calendar" and isinstance(data, list):
            response["coverage"] = {
                "start": args.start.isoformat(),
                "end": args.end.isoformat(),
                "limit": args.limit,
                "truncated": len(data) > args.limit,
                "source": "workoutScheduleByPeriod",
                "adaptive_plans_included": False,
            }
            response["data"] = data[: args.limit]
        sys.stdout.write(json.dumps(response, allow_nan=False) + "\n")
    except Exception:
        sys.stdout.write('{"ok":false,"error":"read_failed"}' + "\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
