import asyncio
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Provide minimal fastapi/dotenv fallbacks when running without full runtime deps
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
    fastapi_mock.WebSocket = object
    class WebSocketDisconnect(Exception):
        pass
    fastapi_mock.WebSocketDisconnect = WebSocketDisconnect
    fastapi_mock.HTTPException = Exception
    fastapi_mock.Request = object
    fastapi_mock.status = types.SimpleNamespace(
        HTTP_400_BAD_REQUEST=400,
        HTTP_401_UNAUTHORIZED=401,
        HTTP_403_FORBIDDEN=403,
        HTTP_404_NOT_FOUND=404,
        HTTP_500_INTERNAL_SERVER_ERROR=500,
    )
    sys.modules["fastapi"] = fastapi_mock

from app.services.persistent_pty_service import PtyTerminalService, _TerminalSession


class FakeWebSocket:
    def __init__(self, messages):
        self._messages = list(messages)
        self._index = 0
        self.sent = []

    async def receive_json(self):
        if self._index >= len(self._messages):
            raise RuntimeError("done")
        msg = self._messages[self._index]
        self._index += 1
        return msg

    async def send_json(self, payload):
        self.sent.append(payload)


class TerminalCursorGuardTests(unittest.TestCase):
    def _make_session(self):
        proc = mock.MagicMock()
        proc.pid = 1001
        proc.poll.return_value = None
        return _TerminalSession(
            session_id="test-session",
            cwd=Path("."),
            process=proc,
            master_fd=10,
            loop=None,
            owner="admin",
        )

    def test_cursor_move_blocked_when_foreground_child_runs(self):
        session = self._make_session()
        ws = FakeWebSocket([
            {"type": "cursor_move", "data": "\x1b[D\x1b[D"},
            {"type": "input", "data": "\x03"},
        ])
        written = []

        async def run_test():
            with mock.patch.object(PtyTerminalService, "_is_shell_readline_active", return_value=False), \
                 mock.patch.object(PtyTerminalService, "_write_pty", side_effect=lambda s, d: written.append(d)):
                with self.assertRaises(RuntimeError):
                    await PtyTerminalService._receive_input(ws, session)

        asyncio.run(run_test())
        self.assertEqual(written, [b"\x03"])

    def test_cursor_move_allowed_when_shell_readline_active(self):
        session = self._make_session()
        ws = FakeWebSocket([
            {"type": "cursor_move", "data": "\x1b[D\x1b[D"},
        ])
        written = []

        async def run_test():
            with mock.patch.object(PtyTerminalService, "_is_shell_readline_active", return_value=True), \
                 mock.patch.object(PtyTerminalService, "_write_pty", side_effect=lambda s, d: written.append(d)):
                with self.assertRaises(RuntimeError):
                    await PtyTerminalService._receive_input(ws, session)

        asyncio.run(run_test())
        self.assertEqual(written, [b"\x1b[D\x1b[D"])

    def test_is_shell_readline_active_checks_pgid_and_termios(self):
        session = self._make_session()
        fake_termios = types.SimpleNamespace(
            ICANON=2,
            ECHO=8,
            error=OSError,
            tcgetattr=mock.MagicMock(return_value=[0, 0, 0, 0]),
        )
        with mock.patch("app.services.persistent_pty_service.os.name", "posix"), \
             mock.patch("app.services.persistent_pty_service.os.tcgetpgrp", create=True, return_value=1001), \
             mock.patch("app.services.persistent_pty_service.os.getpgid", create=True, return_value=1001), \
             mock.patch("app.services.persistent_pty_service.termios", fake_termios, create=True):
            self.assertTrue(PtyTerminalService._is_shell_readline_active(session))

            # Child process owns PTY -> must be False
            with mock.patch("app.services.persistent_pty_service.os.tcgetpgrp", create=True, return_value=2002):
                self.assertFalse(PtyTerminalService._is_shell_readline_active(session))

            # Cooked mode (ICANON | ECHO) -> must be False
            fake_termios.tcgetattr.return_value = [0, 0, 0, 10]
            self.assertFalse(PtyTerminalService._is_shell_readline_active(session))

    def test_frontend_active_input_region_ignores_old_prompt_above_logs(self):
        app_js = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "app.js"
        js_script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const start = code.indexOf("getTerminalLogicalLineRange(");
const end = code.indexOf("terminalCursorMoveSequence(");
if (start === -1 || end === -1) throw new Error("Helpers not found");
const snippet = "const App = {\n" + code.slice(start, end) + "};\nApp;";
const App = vm.runInNewContext(snippet, {});

function makeLine(text, wrapped = false) {
  return {
    isWrapped: wrapped,
    length: text.length,
    translateToString(trimRight, from = 0, to = text.length) {
      const slice = text.slice(from, to);
      return trimRight ? slice.replace(/\s+$/, "") : slice;
    },
    getCell(col) {
      return { getWidth: () => 1, getChars: () => text[col] || " " };
    },
  };
}

// Case 1: Uvicorn logs below an old shell prompt -> must return null
const logLines = [
  makeLine("kaggle@drive:/workspace$ python app.py"),
  makeLine("INFO:     Uvicorn running on http://0.0.0.0:7860 (Press CTRL+C to quit)"),
  makeLine(""),
];
const logBuffer = {
  type: "normal",
  baseY: 0,
  cursorY: 2,
  cursorX: 0,
  length: logLines.length,
  getLine: (i) => logLines[i],
};
const logRegion = App.getTerminalActiveInputRegion(logBuffer);

// Case 2: Active shell prompt on the current line -> must return active region
const promptLines = [
  makeLine("kaggle@drive:/workspace$ echo hello"),
];
const promptBuffer = {
  type: "normal",
  baseY: 0,
  cursorY: 0,
  cursorX: 35,
  length: promptLines.length,
  getLine: (i) => promptLines[i],
};
const promptRegion = App.getTerminalActiveInputRegion(promptBuffer);

console.log(JSON.stringify({
  logRegionIsNull: logRegion === null,
  promptRegion,
}));
"""
        proc = subprocess.run(
            ["node", "-e", js_script, str(app_js)],
            capture_output=True,
            text=True,
            check=True,
        )
        result = json.loads(proc.stdout.strip())
        self.assertTrue(result["logRegionIsNull"])
        self.assertIsNotNone(result["promptRegion"])
        self.assertEqual(result["promptRegion"]["activeStartRow"], 0)
        self.assertEqual(result["promptRegion"]["activeEndRow"], 0)
        self.assertEqual(result["promptRegion"]["cursorOffset"], 10)


if __name__ == "__main__":
    unittest.main()
