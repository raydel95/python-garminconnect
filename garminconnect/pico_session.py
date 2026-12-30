"""Opt-in, owner-controlled local Garmin authentication for Pico.

No credential input over chat, HTTP form, environment variables, CLI flags or
stdin pipes. Garmin's upstream client handles authentication and token storage.
This module never reads, exports or prints the token contents.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from getpass import GetPassWarning, getpass
import logging
import os
from pathlib import Path
import stat
import sys
import warnings

from garminconnect import Garmin

DEFAULT_SESSION_DIR = Path.home() / ".local" / "share" / "pico-garmin" / "session"
TOKEN_NAME = "garmin_tokens.json"


class SessionError(RuntimeError):
    """A local session setup or validation error; intentionally no secret values."""


def _check_path(path: Path, *, directory: bool) -> None:
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    required_mode = 0o700 if directory else 0o600
    if (
        not kind(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != required_mode
        or (not directory and info.st_nlink != 1)
    ):
        raise SessionError("Session storage must be an owner-only regular path.")


def _check_token(path: Path, *, required: bool) -> None:
    token = path / TOKEN_NAME
    try:
        _check_path(token, directory=False)
    except FileNotFoundError:
        if required:
            raise SessionError("No saved session. The owner must run login locally.") from None


@contextmanager
def _locked_session_dir(path: Path, *, create: bool = False) -> Iterator[Path]:
    """Hold a POSIX advisory lock for the entire operation, including refresh.

    The directory is user-owned and private. Other programs that do not
    cooperate with this lock must use a different token store.
    """
    if os.name != "posix":
        raise SessionError("This helper requires a trusted macOS or Linux host.")
    import fcntl

    path = path.expanduser().absolute()
    if path.is_symlink():
        raise SessionError("Session directory must not be a symlink.")
    path = path.resolve()
    # A Git worktree has a .git file or a .git directory with HEAD. Empty
    # sentinel directories are not a repository.
    if any(
        (parent / ".git").is_file() or (parent / ".git" / "HEAD").is_file()
        for parent in (path, *path.parents)
    ):
        raise SessionError("Choose a session directory outside Git checkouts.")
    if create:
        old = os.umask(0o077)
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        finally:
            os.umask(old)
    _check_path(path, directory=True)
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    fd = os.open(path / ".pico-session.lock", flags, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
        ):
            raise SessionError("Unsafe local lock file.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SessionError("Session is busy; finish the other operation first.") from None
        yield path
    finally:
        os.close(fd)


@contextmanager
def _quiet_auth() -> Iterator[None]:
    # Avoid upstream diagnostics containing user profile or response details.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


def _secret(prompt: str) -> str:
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise SessionError("Login must run in the owner's private interactive terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            value = getpass(prompt)
        except GetPassWarning:
            raise SessionError("Unable to hide input; login cancelled.") from None
    if not value:
        raise SessionError("Empty credential; login cancelled.")
    return value


def _probe(client: Garmin) -> None:
    # A real read-only call against the workout API; never display account data.
    client.get_workouts(limit=1)


def interactive_login(session_dir: Path = DEFAULT_SESSION_DIR) -> None:
    """The owner runs this locally, with a private terminal and no screen sharing."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise SessionError("Login requires the owner's private interactive terminal.")
    with _locked_session_dir(session_dir, create=True) as path:
        _check_token(path, required=False)
        if (path / TOKEN_NAME).exists():
            raise SessionError("A session already exists; check it or explicitly log out first.")
        email = _secret("Garmin email (hidden): ").strip()
        password = _secret("Garmin password (hidden): ")
        with _quiet_auth():
            client = Garmin(email, password, prompt_mfa=lambda: _secret("Garmin MFA (hidden): "), retry_attempts=1)
            try:
                client.login(str(path))
                _probe(client)
                _check_token(path, required=True)
            finally:
                # No credential is saved by this helper; the library alone
                # handles the session token. Python strings cannot be zeroed.
                del client
                del password
                del email


@contextmanager
def open_session(session_dir: Path = DEFAULT_SESSION_DIR) -> Iterator[Garmin]:
    """Use a previously authenticated session, without prompting for credentials.

    This works only on the same trusted host and user account. Hold the context
    for the full API operation so a concurrent caller cannot refresh its token.
    Callers must request only authorized operations and verify writes.
    """
    with _locked_session_dir(session_dir) as path:
        _check_token(path, required=True)
        with _quiet_auth():
            client = Garmin(retry_attempts=1)
            client.login(str(path))
            _check_token(path, required=True)
            try:
                yield client
            finally:
                _check_token(path, required=True)


def check(session_dir: Path = DEFAULT_SESSION_DIR) -> None:
    with open_session(session_dir) as client, _quiet_auth():
        _probe(client)


def logout(session_dir: Path = DEFAULT_SESSION_DIR) -> None:
    """Remove the local token file only, on explicit owner request."""
    with _locked_session_dir(session_dir) as path:
        _check_token(path, required=False)
        # Never read or expose contents. This does not revoke server-side access.
        (path / TOKEN_NAME).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("login", "check", "logout"))
    parser.add_argument("--session-dir", type=Path, default=DEFAULT_SESSION_DIR)
    args = parser.parse_args(argv)
    try:
        if args.command == "login":
            interactive_login(args.session_dir)
            print("Login and read-only workout API check passed. Session stays on this host.")
        elif args.command == "check":
            check(args.session_dir)
            print("Read-only workout API check passed.")
        else:
            logout(args.session_dir)
            print("Local session removed. Revoke access in Garmin if compromise is suspected.")
        return 0
    except SessionError as exc:
        print(str(exc), file=sys.stderr)  # messages are fixed, non-secret
        return 1
    except (Exception, KeyboardInterrupt):
        print("Operation did not complete. No credentials or account data displayed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
