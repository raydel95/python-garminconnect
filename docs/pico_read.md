# Read-only Garmin summaries

Run only the command requested by the owner, from the fork root on the
authenticated host as the same user. The existing session helper needs access
to its local lock. These commands never prompt for credentials.

```sh
.venv/bin/python -m garminconnect.pico_read --help
.venv/bin/python -m garminconnect.pico_read status
.venv/bin/python -m garminconnect.pico_read last
.venv/bin/python -m garminconnect.pico_read metrics
.venv/bin/python -m garminconnect.pico_read metrics --date 2025-01-01
.venv/bin/python -m garminconnect.pico_read workouts --limit 5
.venv/bin/python -m garminconnect.pico_read calendar --start 2025-01-01 --end 2025-01-07 --limit 10
```

- status probes one workout and returns only connectivity.
- last requests the newest recorded activity once. It skips detail requests.
  UTC and local start times include offsets. Both last and metrics accept
  --tz with an IANA zone, defaulting to America/Los_Angeles. This determines
  the local display time and the default day for metrics.
- workouts lists saved templates. calendar lists scheduled workouts for up to
  31 inclusive days. The period endpoint returns the range before the CLI
  caps output. Both lists require a limit from 1 through 20.
- Successful JSON has ok=true and data. Missing fields and an absent last
  activity use null. Empty lists use []. Units include seconds (_s), meters
  (_m), beats per minute (_bpm) and kilocalories (_kcal). Training effects
  and load use Garmin scores. Errors contain ok=false and error with
  invalid_arguments (exit 2) or read_failed (exit 1). Help is plain text.

## Offline verification

With pytest and pytest-socket installed, run
`.venv/bin/python -m pytest -q --disable-socket tests/test_pico_read.py`.

For requests that previously needed a separate signature lookup, the CLI
eliminates one Python process. On the development host the median cost of
that step was 288 ms across seven offline launches measured with
time.perf_counter around subprocess.run of the following command.

```sh
.venv/bin/python -c 'from garminconnect import Garmin; import inspect; inspect.signature(Garmin.get_activities)'
```

This measures only the omitted lookup. End-to-end and Garmin network
latency were not benchmarked.

## Response validation and calendar coverage

Status accepts a list of workout objects, including an empty list. Unexpected
response shapes fail with read_failed. An empty activity list still yields
null. A daily summary must contain at least one usable metric.

Calendar keeps the data list and adds a top-level coverage object. Its start
and end are the inclusive requested dates. limit caps the output. truncated
is true only when the endpoint returned more rows than that limit. A false
value cannot guarantee a complete Garmin calendar. The
[period endpoint](API_ENDPOINTS.md) has omitted adaptive-plan sessions in
observed use, so adaptive_plans_included is conservatively false. An empty
list means this endpoint returned no entries for the range.

The upstream period method passes through a list without specifying a full
row schema. The parser supports calendarDate and a nested workout as used
by the upstream rescheduling code, plus date or scheduledDate and flat
workout fields. Every row, including those beyond the display limit, needs
an unambiguous in-range date and a workout ID or name. Unknown envelopes,
unusable entries and conflicting dates fail the entire request. These
variants were tested with synthetic fixtures only.
