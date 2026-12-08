import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import dotenv  # noqa: F401
except ImportError:
    dotenv_mock = types.ModuleType("dotenv")
    dotenv_mock.load_dotenv = lambda *a, **kw: False
    sys.modules["dotenv"] = dotenv_mock

try:
    import fastapi  # noqa: F401
except ImportError:
    fastapi_mock = types.ModuleType("fastapi")
    fastapi_mock.HTTPException = Exception
    fastapi_mock.Request = object
    fastapi_mock.WebSocket = object
    fastapi_mock.WebSocketDisconnect = Exception
    fastapi_mock.status = types.SimpleNamespace(
        HTTP_400_BAD_REQUEST=400,
        HTTP_401_UNAUTHORIZED=401,
        HTTP_403_FORBIDDEN=403,
        HTTP_404_NOT_FOUND=404,
        HTTP_429_TOO_MANY_REQUESTS=429,
    )
    sys.modules["fastapi"] = fastapi_mock

from app.services import persistent_pty_service as pty_mod
from app.services.persistent_pty_service import PtyTerminalService, _TerminalSession


class TerminalPromptStateTests(unittest.TestCase):
    def test_is_shell_prompt_active_true_when_shell_is_fg_and_non_canonical(self):
        fake_proc = mock.MagicMock()
        fake_proc.pid = 1234
        fake_proc.poll.return_value = None
        session = _TerminalSession(
            session_id="00000000-0000-4000-8000-000000000001",
            cwd=Path("."),
            process=fake_proc,
            master_fd=10,
            loop=mock.MagicMock(),
        )
        fake_termios = types.SimpleNamespace(
            ICANON=2,
            error=OSError,
            tcgetattr=lambda fd: [0, 0, 0, 0],
        )
        stat_line = "1234 (bash) S 1000 1234 1234 34816 1234 4194304 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0"
        with mock.patch.object(pty_mod.os, "name", "posix"), \
             mock.patch.object(pty_mod, "termios", fake_termios, create=True), \
             mock.patch.object(Path, "read_text", return_value=stat_line):
            self.assertTrue(PtyTerminalService._is_shell_prompt_active(session))

    def test_is_shell_prompt_active_false_when_child_process_owns_tty(self):
        fake_proc = mock.MagicMock()
        fake_proc.pid = 1234
        fake_proc.poll.return_value = None
        session = _TerminalSession(
            session_id="00000000-0000-4000-8000-000000000002",
            cwd=Path("."),
            process=fake_proc,
            master_fd=10,
            loop=mock.MagicMock(),
        )
        fake_termios = types.SimpleNamespace(
            ICANON=2,
            error=OSError,
            tcgetattr=lambda fd: [0, 0, 0, 0],
        )
        # tpgid=1547 (e.g., uvicorn) != bash pid 1234
        stat_line = "1234 (bash) S 1000 1234 1234 34816 1547 4194304 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0"
        with mock.patch.object(pty_mod.os, "name", "posix"), \
             mock.patch.object(pty_mod, "termios", fake_termios, create=True), \
             mock.patch.object(Path, "read_text", return_value=stat_line):
            self.assertFalse(PtyTerminalService._is_shell_prompt_active(session))

    def test_is_shell_prompt_active_false_when_canonical_mode_is_enabled(self):
        fake_proc = mock.MagicMock()
        fake_proc.pid = 1234
        fake_proc.poll.return_value = None
        session = _TerminalSession(
            session_id="00000000-0000-4000-8000-000000000003",
            cwd=Path("."),
            process=fake_proc,
            master_fd=10,
            loop=mock.MagicMock(),
        )
        fake_termios = types.SimpleNamespace(
            ICANON=2,
            error=OSError,
            tcgetattr=lambda fd: [0, 0, 0, 2],
        )
        stat_line = "1234 (bash) S 1000 1234 1234 34816 1234 4194304 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0"
        with mock.patch.object(pty_mod.os, "name", "posix"), \
             mock.patch.object(pty_mod, "termios", fake_termios, create=True), \
             mock.patch.object(Path, "read_text", return_value=stat_line):
            self.assertFalse(PtyTerminalService._is_shell_prompt_active(session))


if __name__ == "__main__":
    unittest.main()
