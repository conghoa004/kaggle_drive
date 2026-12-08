import asyncio
import os
import signal
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Deque, Dict, List, Optional
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect

from app.security import get_safe_path

if os.name != "nt":
    import fcntl
    import pty
    import termios


MAX_TERMINAL_SESSIONS = 10
TERMINAL_HISTORY_LIMIT_BYTES = 512 * 1024
TERMINAL_OUTPUT_QUEUE_CHUNKS = 64
_TERMINAL_SESSIONS: Dict[str, "_TerminalSession"] = {}


@dataclass
class _TerminalConnection:
    output_queue: asyncio.Queue


@dataclass
class _TerminalSession:
    session_id: str
    cwd: Path
    process: subprocess.Popen
    master_fd: Optional[int]
    loop: asyncio.AbstractEventLoop
    owner: str = ""
    write_lock: threading.Lock = field(default_factory=threading.Lock)
    created_at: float = field(default_factory=time.monotonic)
    history: Deque[bytes] = field(default_factory=deque)
    history_bytes: int = 0
    history_truncated: bool = False
    connections: Dict[int, _TerminalConnection] = field(default_factory=dict)
    reader_paused: bool = False
    exited: bool = False
    closed: bool = False
    prompt_active: Optional[bool] = None


class PtyTerminalService:
    @staticmethod
    def _ensure_inputrc() -> Optional[str]:
        """Disable Readline active-region highlighting on bracketed paste."""
        if os.name == "nt":
            return None
        lines = []
        if Path("/etc/inputrc").is_file():
            lines.append("$include /etc/inputrc")
        user_inputrc = Path.home() / ".inputrc"
        if user_inputrc.is_file():
            lines.append(f"$include {user_inputrc}")
        lines.append("set enable-active-region off")
        content = "\n".join(lines) + "\n"

        inputrc_path = Path(tempfile.gettempdir()) / f"kaggle-drive-inputrc-{os.getuid()}"
        try:
            if (
                not inputrc_path.is_symlink()
                and inputrc_path.is_file()
                and inputrc_path.read_text(encoding="utf-8") == content
            ):
                return str(inputrc_path)
            fd, temp_name = tempfile.mkstemp(
                prefix=".kaggle-drive-inputrc-", dir=inputrc_path.parent
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content)
                os.chmod(temp_name, 0o600)
                os.replace(temp_name, inputrc_path)
            except Exception:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
            return str(inputrc_path)
        except OSError:
            return None

    @staticmethod
    async def serve(websocket: WebSocket) -> None:
        if websocket.scope.get("session", {}).get("authenticated") is not True:
            await websocket.close(code=1008)
            return
        owner = str(websocket.scope.get("session", {}).get("username", "")).strip()
        if not owner:
            await websocket.close(code=1008)
            return

        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host", "")
        if origin and urlsplit(origin).netloc.lower() != host.lower():
            await websocket.close(code=1008)
            return

        if os.name == "nt":
            await websocket.accept()
            await websocket.send_json({
                "type": "error",
                "message": "Interactive PTY terminal is supported on Linux/Kaggle only.",
            })
            await websocket.close(code=1011)
            return

        requested_id = websocket.query_params.get("session_id", "")
        try:
            session_id = str(uuid.UUID(requested_id)) if requested_id else str(uuid.uuid4())
        except (ValueError, TypeError, AttributeError):
            await websocket.close(code=1008)
            return

        session = _TERMINAL_SESSIONS.get(session_id)
        if session is not None:
            if session.owner != owner:
                await websocket.close(code=1008)
                return
        resumed = session is not None and not session.closed
        if session is not None and session.closed:
            _TERMINAL_SESSIONS.pop(session_id, None)
            session = None

        if session is None:
            while len(_TERMINAL_SESSIONS) >= MAX_TERMINAL_SESSIONS:
                # Keep exited sessions briefly for reconnect/history replay, but
                # evict the oldest detached one when a new shell needs a slot.
                expired_candidates = [
                    item
                    for item in _TERMINAL_SESSIONS.values()
                    if item.exited and not item.connections
                ]
                if not expired_candidates:
                    break
                oldest = min(expired_candidates, key=lambda item: item.created_at)
                await PtyTerminalService._terminate_session(oldest)

            if len(_TERMINAL_SESSIONS) >= MAX_TERMINAL_SESSIONS:
                await websocket.accept()
                await websocket.send_json({
                    "type": "error",
                    "message": "All terminal sessions are busy.",
                })
                await websocket.close(code=1013)
                return

            requested_cwd = websocket.query_params.get("cwd", "")
            try:
                cwd = get_safe_path(requested_cwd, must_exist=True)
                if not cwd.is_dir():
                    raise ValueError("The selected working directory is not a directory.")
                session = PtyTerminalService._create_session(session_id, cwd, owner)
            except Exception:
                await websocket.close(code=1008)
                return

        await websocket.accept()
        try:
            await PtyTerminalService._serve_session(
                websocket,
                session,
                replay=websocket.query_params.get("replay") == "1",
                resumed=resumed,
            )
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass
        except Exception as exc:
            try:
                await websocket.send_json({
                    "type": "error",
                    "message": f"Terminal connection failed: {exc}",
                })
            except Exception:
                pass
        finally:
            try:
                await websocket.close(code=1000)
            except Exception:
                pass

    @staticmethod
    def _create_session(session_id: str, cwd: Path, owner: str = "") -> _TerminalSession:
        master_fd = None
        slave_fd = None
        try:
            master_fd, slave_fd = pty.openpty()
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))

            shell = os.environ.get("SHELL", "/bin/bash")
            if not Path(shell).is_file():
                shell = "/bin/bash" if Path("/bin/bash").is_file() else "/bin/sh"
            argv = [shell, "--noprofile", "--norc", "-i"] if Path(shell).name == "bash" else [shell, "-i"]

            env = os.environ.copy()
            env["TERM"] = "xterm-256color"
            env["COLORTERM"] = "truecolor"
            env["PS1"] = r"\[\e[1;32m\]kaggle@drive\[\e[0m\]:\[\e[1;34m\]\w\[\e[0m\]\$ "
            if "INPUTRC" not in env:
                inputrc = PtyTerminalService._ensure_inputrc()
                if inputrc:
                    env["INPUTRC"] = inputrc

            def set_controlling_terminal():
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

            process = subprocess.Popen(
                argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(cwd),
                env=env,
                close_fds=True,
                start_new_session=True,
                preexec_fn=set_controlling_terminal,
            )
            os.close(slave_fd)
            slave_fd = None
            loop = asyncio.get_running_loop()
            session = _TerminalSession(session_id, cwd, process, master_fd, loop, owner=owner)
            _TERMINAL_SESSIONS[session_id] = session
            loop.add_reader(master_fd, PtyTerminalService._read_pty, session)
            return session
        except Exception:
            for fd in (slave_fd, master_fd):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            raise

    @staticmethod
    def _append_history(session: _TerminalSession, chunk: bytes) -> None:
        if len(chunk) >= TERMINAL_HISTORY_LIMIT_BYTES:
            session.history.clear()
            session.history.append(chunk[-TERMINAL_HISTORY_LIMIT_BYTES:])
            session.history_bytes = TERMINAL_HISTORY_LIMIT_BYTES
            session.history_truncated = True
            return

        session.history.append(chunk)
        session.history_bytes += len(chunk)
        while session.history_bytes > TERMINAL_HISTORY_LIMIT_BYTES and session.history:
            overflow = session.history_bytes - TERMINAL_HISTORY_LIMIT_BYTES
            oldest = session.history[0]
            if len(oldest) <= overflow:
                session.history.popleft()
                session.history_bytes -= len(oldest)
            else:
                session.history[0] = oldest[overflow:]
                session.history_bytes -= overflow
            session.history_truncated = True

    @staticmethod
    def _write_pty(session: _TerminalSession, data: bytes) -> None:
        """Write all terminal input without blocking the asyncio event loop."""
        with session.write_lock:
            fd = session.master_fd
            if fd is None or session.closed or session.exited:
                return

            remaining = memoryview(data)
            while remaining:
                written = os.write(fd, remaining)
                if written <= 0:
                    raise OSError("PTY accepted no input bytes.")
                remaining = remaining[written:]

    @staticmethod
    def _close_pty_fd(session: _TerminalSession, fd: int) -> None:
        """Close the PTY only after any in-flight input write has finished."""
        with session.write_lock:
            if session.master_fd != fd:
                return
            session.master_fd = None
            try:
                os.close(fd)
            except OSError:
                pass

    @staticmethod
    def _is_shell_prompt_active(session: _TerminalSession) -> bool:
        """Return True only when the shell itself owns the PTY in non-canonical mode."""
        if os.name == "nt" or session.closed or session.exited or session.master_fd is None:
            return False
        if session.process.poll() is not None:
            return False
        try:
            attrs = termios.tcgetattr(session.master_fd)
            if attrs[3] & termios.ICANON:
                return False
            stat_text = Path(f"/proc/{session.process.pid}/stat").read_text(
                encoding="ascii", errors="replace"
            )
            rparen = stat_text.rfind(")")
            if rparen < 0:
                return False
            fields = stat_text[rparen + 2 :].split()
            if len(fields) <= 5:
                return False
            return int(fields[5]) == session.process.pid
        except (OSError, ValueError, termios.error):
            return False

    @staticmethod
    def _read_pty(session: _TerminalSession) -> None:
        fd = session.master_fd
        if fd is None or session.closed or session.exited:
            return

        if any(
            connection.output_queue.full()
            for connection in session.connections.values()
        ):
            try:
                session.loop.remove_reader(fd)
            except Exception:
                pass
            session.reader_paused = True
            return

        try:
            chunk = os.read(fd, 65536)
        except OSError:
            chunk = b""

        if not chunk:
            session.exited = True
            try:
                session.loop.remove_reader(fd)
            except Exception:
                pass
            session.reader_paused = False
            session.loop.create_task(
                asyncio.to_thread(PtyTerminalService._close_pty_fd, session, fd)
            )
            for connection in list(session.connections.values()):
                if not connection.output_queue.full():
                    connection.output_queue.put_nowait(None)
            session.loop.create_task(asyncio.to_thread(session.process.wait))
            return

        PtyTerminalService._append_history(session, chunk)
        for connection in list(session.connections.values()):
            connection.output_queue.put_nowait(chunk)

        if not any(connection.output_queue.full() for connection in session.connections.values()):
            prompt_active = PtyTerminalService._is_shell_prompt_active(session)
            if prompt_active != session.prompt_active:
                session.prompt_active = prompt_active
                state_event = {"type": "shell_state", "prompt_active": prompt_active}
                for connection in list(session.connections.values()):
                    connection.output_queue.put_nowait(state_event)

    @staticmethod
    def _resume_reader(session: _TerminalSession) -> None:
        if not session.reader_paused or session.master_fd is None or session.closed or session.exited:
            return
        session.reader_paused = False
        try:
            session.loop.add_reader(
                session.master_fd, PtyTerminalService._read_pty, session
            )
        except (RuntimeError, OSError):
            session.reader_paused = True

    @staticmethod
    async def _send_output(
        websocket: WebSocket,
        session: _TerminalSession,
        connection: _TerminalConnection,
    ) -> None:
        queue = connection.output_queue
        while True:
            chunk = await queue.get()
            if chunk is None:
                await websocket.send_json({"type": "exit"})
                return
            if isinstance(chunk, dict):
                await websocket.send_json(chunk)
            else:
                await websocket.send_bytes(chunk)
            # EOF can arrive while the bounded queue is full, leaving no room
            # for the sentinel. Once buffered output drains, send the exit event.
            if session.exited and queue.empty():
                await websocket.send_json({"type": "exit"})
                return
            if session.reader_paused and not any(
                item.output_queue.full() for item in session.connections.values()
            ):
                PtyTerminalService._resume_reader(session)

    @staticmethod
    async def _receive_input(
        websocket: WebSocket,
        session: _TerminalSession,
    ) -> None:
        while True:
            message = await websocket.receive_json()
            kind = message.get("type")
            if kind == "input":
                data = message.get("data", "")
                if isinstance(data, str) and data and session.master_fd is not None:
                    if "\r" in data or "\n" in data:
                        session.prompt_active = None
                    await asyncio.to_thread(
                        PtyTerminalService._write_pty,
                        session,
                        data.encode("utf-8"),
                    )
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})
            elif kind == "clear":
                session.history.clear()
                session.history_bytes = 0
                session.history_truncated = False
            elif kind == "resize" and session.master_fd is not None:
                try:
                    cols = max(20, min(int(message.get("cols", 80)), 300))
                    rows = max(2, min(int(message.get("rows", 24)), 120))
                    fcntl.ioctl(
                        session.master_fd,
                        termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0),
                    )
                except (TypeError, ValueError, OSError):
                    pass
            elif kind == "terminate":
                await PtyTerminalService._terminate_session(session)
                return

    @staticmethod
    async def _serve_session(
        websocket: WebSocket,
        session: _TerminalSession,
        replay: bool,
        resumed: bool,
    ) -> None:
        connection = _TerminalConnection(
            output_queue=asyncio.Queue(maxsize=TERMINAL_OUTPUT_QUEUE_CHUNKS),
        )
        connection_key = id(websocket)
        session.connections[connection_key] = connection
        history = b"".join(session.history) if replay or not resumed else b""
        was_truncated = session.history_truncated and replay

        try:
            await websocket.send_json({
                "type": "session",
                "session_id": session.session_id,
                "resumed": resumed,
            })
            if was_truncated:
                await websocket.send_json({"type": "history_truncated"})
            if history:
                await websocket.send_bytes(history)

            if session.exited or session.closed:
                await websocket.send_json({"type": "exit"})
                return

            session.prompt_active = PtyTerminalService._is_shell_prompt_active(session)
            await websocket.send_json({
                "type": "shell_state",
                "prompt_active": session.prompt_active,
            })

            if session.reader_paused:
                PtyTerminalService._resume_reader(session)

            output_task = asyncio.create_task(
                PtyTerminalService._send_output(websocket, session, connection)
            )
            input_task = asyncio.create_task(
                PtyTerminalService._receive_input(websocket, session)
            )
            done, pending = await asyncio.wait(
                {output_task, input_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                try:
                    task.result()
                except Exception:
                    pass
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        finally:
            session.connections.pop(connection_key, None)
            if session.reader_paused:
                PtyTerminalService._resume_reader(session)

    @staticmethod
    def list_sessions(owner: str) -> List[Dict[str, object]]:
        """List terminal sessions owned by a user for cross-browser recovery."""
        if not owner:
            return []
        return [
            {
                "session_id": session.session_id,
                "cwd": str(session.cwd),
            }
            for session in sorted(
                _TERMINAL_SESSIONS.values(),
                key=lambda item: item.created_at,
            )
            if session.owner == owner and not session.closed
        ]

    @staticmethod
    async def _terminate_session(session: _TerminalSession) -> None:
        if session.closed:
            return
        session.closed = True
        _TERMINAL_SESSIONS.pop(session.session_id, None)

        if session.master_fd is not None:
            try:
                session.loop.remove_reader(session.master_fd)
            except Exception:
                pass

        for connection in list(session.connections.values()):
            queue = connection.output_queue
            while queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            queue.put_nowait(None)

        if session.process.poll() is None:
            try:
                os.killpg(session.process.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(session.process.wait), timeout=2
                )
            except asyncio.TimeoutError:
                try:
                    os.killpg(session.process.pid, signal.SIGKILL)
                except OSError:
                    pass
                await asyncio.to_thread(session.process.wait)

        if session.master_fd is not None:
            await asyncio.to_thread(
                PtyTerminalService._close_pty_fd,
                session,
                session.master_fd,
            )

    @staticmethod
    async def close_session(session_id: str, owner: Optional[str] = None) -> Dict[str, str]:
        try:
            normalized_id = str(uuid.UUID(session_id))
        except (ValueError, TypeError, AttributeError):
            return {"status": "closed"}
        session = _TERMINAL_SESSIONS.get(normalized_id)
        if session is not None and (owner is None or session.owner == owner):
            await PtyTerminalService._terminate_session(session)
        return {"status": "closed"}

    @staticmethod
    async def stop_all() -> None:
        sessions = list(_TERMINAL_SESSIONS.values())
        if sessions:
            await asyncio.gather(
                *(PtyTerminalService._terminate_session(session) for session in sessions),
                return_exceptions=True,
            )
