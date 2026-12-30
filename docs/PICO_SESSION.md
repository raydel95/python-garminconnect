# Pico: owner-controlled Garmin session

This optional helper wraps upstream `garminconnect` rather than changing its
workout methods or authentication protocol. It does **not** collect credentials
on a website, copy browser sessions, or make a network-accessible login form.

## One-time login (owner only)

On a trusted macOS/Linux terminal **you control**, stop screen sharing, use
Python 3.12+, and install this fork in a virtual environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[workout]'
.venv/bin/python -m garminconnect.pico_session login
```

The local prompt hides email, password and MFA, refuses piped or non-interactive
input, and stops if the terminal cannot disable echo. Credentials are used
only by the upstream client to authenticate to Garmin over HTTPS; no
credentials are put into command arguments, environment variables or logs.
A read-only workout-list API check must succeed before success is reported.
Do not run live integration tests on a real account.

The upstream library manages its own refresh token in a dedicated local
owner-only session directory, outside source control. Do not share, upload,
commit or print this file; it grants account access. OS permissions are not
encryption by themselves; use a trusted account and full-disk encryption.
The session is not transmitted to ChatGPT or another computer. Only an
authorized runtime on that same host/user account can use it. The default
session handling and full workout API remain available as upstream.

## Verify or remove local session

```sh
.venv/bin/python -m garminconnect.pico_session check
.venv/bin/python -m garminconnect.pico_session logout
```

Check only uses the cached session and never prompts or prints workouts.
Logout removes the local session, not server-side tokens; revoke access in
Garmin if any credential was compromised. If the check fails, do not
automatically retry passwords or defeat an access control.

## Use the full API

```python
from garminconnect.pico_session import open_session

with open_session() as garmin:
    # Read only for this check. Use actual workout methods only on an
    # explicit, authorized request, and verify resulting account state.
    workouts = garmin.get_workouts(limit=1)
```

The context manager never exports the token or asks for a password. Its
nonblocking local lock serializes operations using the same session, including
refresh. Other processes must use this helper or a separate store; otherwise
they may race refreshing the same token. The library's
`upload_workout`, `update_workout`, `schedule_workout`, and
`push_workout_to_device` methods remain unchanged. Verify specific workout,
schedule and device acknowledgements; a request to push is not proof of
physical watch sync.

## Cloud boundary

This is a user-operated local login, not a credential-entry channel for a
hosted assistant. If the assistant runs on a different cloud machine, it needs
a platform-supported private terminal/secret-input handoff or a separately
authorized connector; do not transfer credentials or token files in chat.
For now, a connected trusted host with a user-controlled session can run the
library. Browser access directly on Garmin can still verify or handle tasks.
