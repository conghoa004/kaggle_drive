import os
import re
import json
import queue
import threading
import time
import platform
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path
from typing import Optional
from app.config import settings

class CloudflareTunnelService:
    def __init__(self):
        self.process: Optional[subprocess.Popen] = None
        self.public_url: Optional[str] = None
        self.url_verified = False
        self.output_queue = queue.Queue(maxsize=500)
        self.reader_thread: Optional[threading.Thread] = None
        self.binary_path = self._get_binary_path()

    def _get_binary_path(self) -> Path:
        """Determine platform-appropriate binary name and path."""
        system = platform.system().lower()
        if "windows" in system:
            return settings.CLOUDFLARED_DIR / "cloudflared.exe"
        return settings.CLOUDFLARED_DIR / "cloudflared"

    def _get_download_url(self) -> str:
        """Select appropriate cloudflared release asset URL."""
        system = platform.system().lower()
        machine = platform.machine().lower()

        base_url = "https://github.com/cloudflare/cloudflared/releases/latest/download"

        if "linux" in system:
            if "arm" in machine or "aarch64" in machine:
                return f"{base_url}/cloudflared-linux-arm64"
            return f"{base_url}/cloudflared-linux-amd64"
        elif "windows" in system:
            return f"{base_url}/cloudflared-windows-amd64.exe"
        elif "darwin" in system:
            if "arm" in machine:
                return f"{base_url}/cloudflared-darwin-arm64"
            return f"{base_url}/cloudflared-darwin-amd64"
        else:
            return f"{base_url}/cloudflared-linux-amd64"

    def ensure_binary(self) -> Path:
        """Download cloudflared with bounded retries and publish it atomically."""
        if self.binary_path.exists() and self.binary_path.stat().st_size:
            return self.binary_path
        self.binary_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"[*] Downloading Cloudflare Tunnel binary to {self.binary_path}...")
        url = self._get_download_url()
        last_error = None
        for attempt in range(3):
            temp = self.binary_path.with_name(self.binary_path.name + ".download")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "KaggleCloudDrive/2.0"})
                size = 0
                with urllib.request.urlopen(req, timeout=60) as response, open(temp, "wb") as out:
                    length = response.headers.get("Content-Length")
                    if length and int(length) > 150 * 1024 * 1024:
                        raise RuntimeError("Cloudflared binary response is unexpectedly large.")
                    while True:
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > 150 * 1024 * 1024:
                            raise RuntimeError("Cloudflared binary response is unexpectedly large.")
                        out.write(chunk)
                if size == 0:
                    raise RuntimeError("Cloudflared download was empty.")
                os.replace(temp, self.binary_path)
                if platform.system().lower() != "windows":
                    os.chmod(self.binary_path, 0o755)
                print("[OK] Cloudflare Tunnel binary downloaded.")
                return self.binary_path
            except Exception as exc:
                last_error = exc
                try:
                    temp.unlink(missing_ok=True)
                except Exception:
                    pass
                if attempt < 2:
                    time.sleep(2 ** attempt)
        raise RuntimeError(f"Could not download Cloudflare Tunnel binary after 3 attempts: {last_error}")

    def _wait_for_public_health(self, public_url: str, timeout: int = 30) -> bool:
        """Wait until the public tunnel serves this app's health endpoint."""
        health_url = f"{public_url.rstrip('/')}/health"
        deadline = time.monotonic() + timeout
        last_error = "no response"

        while time.monotonic() < deadline:
            if not self.process or self.process.poll() is not None:
                last_error = "tunnel process exited"
                break

            request = urllib.request.Request(
                health_url,
                headers={"User-Agent": "KaggleCloudDrive/2.0"},
            )
            remaining = max(0.1, deadline - time.monotonic())
            try:
                with urllib.request.urlopen(request, timeout=min(5, remaining)) as response:
                    status = response.status
                    body = response.read(4096)
                if status == 200:
                    try:
                        health = json.loads(body)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        health = None
                    if (
                        isinstance(health, dict)
                        and health.get("status") == "online"
                        and health.get("service") == "Kaggle Cloud Drive"
                    ):
                        return True
                    last_error = "health endpoint returned unexpected content"
                else:
                    last_error = f"health endpoint returned HTTP {status}"
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = str(exc)

            time.sleep(min(0.5, max(0, deadline - time.monotonic())))

        print(f"[!] Public tunnel health check failed: {last_error}", flush=True)
        return False

    def _drain_reader_and_errors(self, error_lines: list[str], wait_for_reader: bool = False) -> None:
        """Collect remaining cloudflared log lines without dropping trailing errors."""
        if wait_for_reader and self.reader_thread and self.reader_thread.is_alive():
            self.reader_thread.join(timeout=1.0)
        while True:
            try:
                error_lines.append(self.output_queue.get_nowait())
            except queue.Empty:
                break

    @staticmethod
    def _format_tunnel_failure(prefix: str, error_lines: list[str]) -> str:
        """Build a concise, actionable error message from cloudflared output."""
        tail = "\n".join(error_lines[-20:])
        lower_tail = tail.lower()
        if "429" in tail or "too many requests" in lower_tail:
            return (
                f"{prefix} Cloudflare Quick Tunnel was rate-limited (HTTP 429). "
                "Wait a few minutes or use a Named Tunnel (--token / CLOUDFLARE_TUNNEL_TOKEN).\n"
                f"{tail}"
            ).strip()
        if "unauthorized" in lower_tail or "invalid tunnel" in lower_tail or "token" in lower_tail and "err" in lower_tail:
            return (
                f"{prefix} Check that your Cloudflare Tunnel token is valid.\n"
                f"{tail}"
            ).strip()
        return f"{prefix} {tail}".strip()

    def start_tunnel(
        self,
        port: int,
        quick: bool = False,
        verify_public_health: bool = True,
        origin_url: Optional[str] = None,
    ) -> Optional[str]:
        """Start cloudflared and optionally verify public application health."""
        self.ensure_binary()
        self.stop_tunnel()
        origin_url = origin_url or f"http://127.0.0.1:{port}"
        use_named_tunnel = bool(settings.TUNNEL_TOKEN and not quick)
        configured_url: Optional[str] = None

        if use_named_tunnel and settings.TUNNEL_URL:
            parsed = urlsplit(settings.TUNNEL_URL)
            if parsed.scheme.lower() != "https" or not parsed.hostname:
                raise RuntimeError("CLOUDFLARE_TUNNEL_URL must be a valid HTTPS URL.")
            configured_url = settings.TUNNEL_URL.rstrip("/")

        print(f"[*] Starting Cloudflare Tunnel for {origin_url}...")
        if use_named_tunnel:
            cmd = [
                str(self.binary_path),
                "tunnel",
                "--no-autoupdate",
                "run",
                "--token",
                settings.TUNNEL_TOKEN,
            ]
        else:
            cmd = [
                str(self.binary_path),
                "tunnel",
                "--no-autoupdate",
                "--url",
                origin_url,
            ]

        self.output_queue = queue.Queue(maxsize=500)
        self.process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def drain():
            if not self.process or not self.process.stdout:
                return
            for line in self.process.stdout:
                if self.output_queue.full():
                    try:
                        self.output_queue.get_nowait()
                    except queue.Empty:
                        pass
                try:
                    self.output_queue.put_nowait(line.rstrip())
                except queue.Full:
                    pass

        self.reader_thread = threading.Thread(target=drain, daemon=True)
        self.reader_thread.start()
        self.public_url = None
        self.url_verified = False

        connected_pattern = re.compile(
            r"Registered tunnel connection|Connection [0-9a-f-]+ registered",
            re.IGNORECASE,
        )

        if use_named_tunnel:
            deadline = time.monotonic() + 20
            error_lines: list[str] = []
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    self._drain_reader_and_errors(error_lines, wait_for_reader=True)
                    raise RuntimeError(
                        self._format_tunnel_failure(
                            "Named Cloudflare Tunnel process exited:", error_lines
                        )
                    )
                try:
                    line = self.output_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                error_lines.append(line)
                if connected_pattern.search(line):
                    if configured_url:
                        self.public_url = configured_url
                        if verify_public_health:
                            print("[*] Named tunnel connected; checking public /health...", flush=True)
                            self.url_verified = self._wait_for_public_health(
                                configured_url, timeout=15
                            )
                    return self.public_url

            if self.process.poll() is not None:
                self._drain_reader_and_errors(error_lines, wait_for_reader=True)
                raise RuntimeError(
                    self._format_tunnel_failure(
                        "Named Cloudflare Tunnel process exited:", error_lines
                    )
                )
            self.stop_tunnel()
            raise RuntimeError(
                self._format_tunnel_failure(
                    "Timed out waiting for Named Cloudflare Tunnel to connect:",
                    error_lines,
                )
            )

        deadline = time.monotonic() + 40
        error_lines = []
        registered = False
        pattern = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self._drain_reader_and_errors(error_lines, wait_for_reader=True)
                raise RuntimeError(
                    self._format_tunnel_failure(
                        "Cloudflare Tunnel exited:", error_lines
                    )
                )
            try:
                line = self.output_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            error_lines.append(line)
            if connected_pattern.search(line):
                registered = True
            match = pattern.search(line)
            if match:
                public_url = match.group(0)
                self.public_url = public_url
                if verify_public_health:
                    # Wait briefly for cloudflared to register its edge connection before
                    # querying the new trycloudflare.com hostname (avoids premature NXDOMAIN caching).
                    reg_deadline = time.monotonic() + 5
                    while (
                        not registered
                        and time.monotonic() < reg_deadline
                        and self.process.poll() is None
                        and self.reader_thread
                        and self.reader_thread.is_alive()
                    ):
                        try:
                            next_line = self.output_queue.get(timeout=0.25)
                        except queue.Empty:
                            continue
                        error_lines.append(next_line)
                        if connected_pattern.search(next_line):
                            registered = True

                    if self.process.poll() is not None:
                        self._drain_reader_and_errors(error_lines, wait_for_reader=True)
                        raise RuntimeError(
                            self._format_tunnel_failure(
                                "Cloudflare Tunnel exited:", error_lines
                            )
                        )

                    print("[*] Tunnel URL received; checking public /health...", flush=True)
                    if self._wait_for_public_health(public_url, timeout=20):
                        self.url_verified = True
                    elif self.process.poll() is not None:
                        self._drain_reader_and_errors(error_lines, wait_for_reader=True)
                        raise RuntimeError(
                            self._format_tunnel_failure(
                                "Cloudflare Tunnel exited:", error_lines
                            )
                        )
                    else:
                        print(
                            "[!] Keeping tunnel active with unverified public /health "
                            "(host DNS or outbound probe could not reach it).",
                            flush=True,
                        )
                return self.public_url
        self.stop_tunnel()
        raise RuntimeError(
            self._format_tunnel_failure(
                "Timed out waiting for a verified trycloudflare.com URL.", error_lines
            )
        )

    def read_output(self, timeout: float = 0.2) -> Optional[str]:
        """Read a line already drained from cloudflared's stdout."""
        try:
            return self.output_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop_tunnel(self):
        """Terminate cloudflared and clear its URL state."""
        if self.process:
            try:
                self.process.terminate()
                self.process.wait(timeout=3)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            finally:
                try:
                    if self.process.stdout:
                        self.process.stdout.close()
                except Exception:
                    pass
                self.process = None
        self.public_url = None
        self.url_verified = False

tunnel_service = CloudflareTunnelService()
