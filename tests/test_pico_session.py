"""Credential-free regression tests for the optional owner-controlled helper."""
from pathlib import Path
from contextlib import redirect_stderr
from io import StringIO
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import warnings
from getpass import GetPassWarning

from garminconnect import pico_session as p


@unittest.skipUnless(os.name == "posix", "POSIX session storage only")
class TestPicoSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.path = Path(self.tmp.name) / "owner-session"
        self.path.mkdir(mode=0o700)

    def tearDown(self):
        self.tmp.cleanup()

    def token(self):
        path = self.path / p.TOKEN_NAME
        path.write_text("synthetic placeholder only")
        path.chmod(0o600)
        return path

    def test_noninteractive_never_prompts(self):
        with patch.object(p.sys.stdin, "isatty", return_value=False), patch.object(p, "getpass") as gp:
            with self.assertRaises(p.SessionError):
                p.interactive_login(self.path)
            gp.assert_not_called()

    def test_insecure_getpass_fallback_aborts(self):
        def insecure(_):
            warnings.warn("test", GetPassWarning)
            return "unused"
        with patch.object(p.sys.stdin, "isatty", return_value=True), patch.object(p.sys.stderr, "isatty", return_value=True), patch.object(p, "getpass", side_effect=insecure):
            with self.assertRaises(p.SessionError):
                p._secret("test")

    def test_private_token_and_single_lock(self):
        token = self.token()
        with p._locked_session_dir(self.path):
            p._check_token(self.path, required=True)
            with self.assertRaises(p.SessionError):
                with p._locked_session_dir(self.path):
                    pass
        token.chmod(0o644)
        with self.assertRaises(p.SessionError):
            p._check_token(self.path, required=True)

    def test_symlink_token_refused(self):
        target = self.path / "other"
        target.write_text("synthetic")
        target.chmod(0o600)
        (self.path / p.TOKEN_NAME).symlink_to(target)
        with self.assertRaises(p.SessionError):
            p._check_token(self.path, required=True)

    def test_existing_session_does_not_prompt(self):
        self.token()
        with patch.object(p.sys.stdin, "isatty", return_value=True), patch.object(p.sys.stderr, "isatty", return_value=True), patch.object(p, "_secret") as sec:
            with self.assertRaises(p.SessionError):
                p.interactive_login(self.path)
            sec.assert_not_called()

    def test_login_and_readonly_probe(self):
        mock = MagicMock()
        def simulated_login(_):
            self.token()
        mock.login.side_effect = simulated_login
        with patch.object(p.sys.stdin, "isatty", return_value=True), patch.object(p.sys.stderr, "isatty", return_value=True), patch.object(p, "_secret", side_effect=["synthetic-email","synthetic-password"]), patch.object(p, "Garmin", return_value=mock):
            p.interactive_login(self.path)
        mock.get_workouts.assert_called_once_with(limit=1)
        p._check_token(self.path, required=True)

    def test_saved_session_only(self):
        self.token()
        mock = MagicMock()
        with patch.object(p, "Garmin", return_value=mock) as ctor:
            p.check(self.path)
            ctor.assert_called_once_with(retry_attempts=1)
        mock.login.assert_called_once_with(str(self.path))
        mock.get_workouts.assert_called_once_with(limit=1)

    def test_no_secret_exception_output(self):
        out = StringIO()
        with patch.object(p, "check", side_effect=RuntimeError("SYNTHETIC_SECRET")), redirect_stderr(out):
            self.assertEqual(p.main(["check", "--session-dir", str(self.path)]), 1)
        self.assertNotIn("SYNTHETIC_SECRET", out.getvalue())

    def test_unowned_permissions_and_hardlinks_fail(self):
        token = self.token()
        self.path.chmod(0o755)
        with self.assertRaises(p.SessionError):
            with p._locked_session_dir(self.path):
                pass
        self.path.chmod(0o700)
        os.link(token, self.path / "hardlink")
        with self.assertRaises(p.SessionError):
            p._check_token(self.path, required=True)

    def test_git_checkout_rejected(self):
        folder = self.path / "repository"
        folder.mkdir()
        (folder / ".git").mkdir()
        (folder / ".git" / "HEAD").write_text("ref: refs/heads/main")
        session = folder / "session"
        with self.assertRaises(p.SessionError):
            with p._locked_session_dir(session, create=True):
                pass
        self.assertFalse(session.exists())

    def test_logout_preserves_unrelated_files(self):
        self.token()
        other = self.path / "other"
        other.write_text("keep")
        p.logout(self.path)
        self.assertFalse((self.path / p.TOKEN_NAME).exists())
        self.assertEqual(other.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
