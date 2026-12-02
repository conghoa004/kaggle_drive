import io
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Provide mock fallback if python-dotenv is not installed in minimal test environments
try:
    import dotenv  # noqa: F401
except ImportError:
    dotenv_mock = types.ModuleType("dotenv")
    dotenv_mock.load_dotenv = lambda *a, **kw: False
    sys.modules["dotenv"] = dotenv_mock

from app.config import settings
from app.services.tunnel_service import CloudflareTunnelService
import run as run_module
import start_server as start_server_module

try:
    import psutil  # noqa: F401
except ImportError:
    sys.modules["psutil"] = types.ModuleType("psutil")

from app.services.port_service import PortManager


class FakeProcess:
    def __init__(self, lines, exit_code_after_read=None):
        self._lines = list(lines)
        self._exit_code_after_read = exit_code_after_read
        self._done = False
        self.terminated = False
        self.killed = False
        self.stdout = self._iter_lines()

    def _iter_lines(self):
        for line in self._lines:
            yield line
        self._done = True

    def poll(self):
        if self.terminated or self.killed:
            return 0
        if self._done and self._exit_code_after_read is not None:
            return self._exit_code_after_read
        return None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class CloudflareTunnelServiceTests(unittest.TestCase):
    def setUp(self):
        self.orig_token = settings.TUNNEL_TOKEN
        self.orig_url = settings.TUNNEL_URL
        self.service = CloudflareTunnelService()
        self.service.binary_path = Path("cloudflared")

    def tearDown(self):
        self.service.stop_tunnel()
        settings.TUNNEL_TOKEN = self.orig_token
        settings.TUNNEL_URL = self.orig_url

    def test_quick_tunnel_429_reports_rate_limit(self):
        settings.TUNNEL_TOKEN = ""
        settings.TUNNEL_URL = ""
        fake_proc = FakeProcess(
            [
                "2026-12-01T12:03:38Z INF Requesting new quick Tunnel on trycloudflare.com...\n",
                "quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed\n",
            ],
            exit_code_after_read=1,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc):
            with self.assertRaises(RuntimeError) as ctx:
                self.service.start_tunnel(8000, verify_public_health=False)

        self.assertIn("429", str(ctx.exception))
        self.assertIn("Named Tunnel", str(ctx.exception))

    def test_quick_tunnel_keeps_alive_when_host_dns_health_check_fails(self):
        settings.TUNNEL_TOKEN = ""
        settings.TUNNEL_URL = ""
        fake_proc = FakeProcess(
            [
                "2026-12-01T12:03:38Z INF +-----------------------------------+\n",
                "2026-12-01T12:03:38Z INF |  https://demo-quick-url.trycloudflare.com  |\n",
                "2026-12-01T12:03:39Z INF Registered tunnel connection connIndex=0 connection=uuid-1\n",
            ],
            exit_code_after_read=None,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.service, "_wait_for_public_health", return_value=False):
            result = self.service.start_tunnel(8000, verify_public_health=True)

        self.assertEqual(result, "https://demo-quick-url.trycloudflare.com")
        self.assertFalse(self.service.url_verified)
        self.assertIsNotNone(self.service.process)

    def test_quick_tunnel_without_health_check_still_catches_exit_before_register(self):
        settings.TUNNEL_TOKEN = ""
        settings.TUNNEL_URL = ""
        fake_proc = FakeProcess(
            [
                "2026-12-01T12:03:38Z INF |  https://demo-quick-url.trycloudflare.com  |\n",
                "2026-12-01T12:03:39Z ERR Failed to create new quic connection\n",
            ],
            exit_code_after_read=1,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc):
            with self.assertRaises(RuntimeError) as ctx:
                self.service.start_tunnel(8000, quick=True, verify_public_health=False)

        self.assertIn("Failed to create new quic connection", str(ctx.exception))

    def test_named_tunnel_succeeds_without_tunnel_url(self):
        settings.TUNNEL_TOKEN = "eyJfakeToken"
        settings.TUNNEL_URL = ""
        fake_proc = FakeProcess(
            [
                "2026-12-01T12:10:00Z INF Starting tunnel tunnelID=abc\n",
                "2026-12-01T12:10:01Z INF Registered tunnel connection connIndex=0 connection=uuid-1\n",
            ],
            exit_code_after_read=None,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc) as popen_mock:
            result = self.service.start_tunnel(8000, verify_public_health=True)

        self.assertIsNone(result)
        self.assertFalse(self.service.url_verified)
        cmd = popen_mock.call_args[0][0]
        self.assertIn("--no-autoupdate", cmd)
        self.assertEqual(cmd[-3:], ["run", "--token", "eyJfakeToken"])

    def test_named_tunnel_with_url_verifies_public_health(self):
        settings.TUNNEL_TOKEN = "eyJfakeToken"
        settings.TUNNEL_URL = "https://drive.example.com/"
        fake_proc = FakeProcess(
            [
                "2026-12-01T12:10:01Z INF Registered tunnel connection connIndex=0 connection=uuid-1\n",
            ],
            exit_code_after_read=None,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.service, "_wait_for_public_health", return_value=True) as health_mock:
            result = self.service.start_tunnel(8000, verify_public_health=True)

        self.assertEqual(result, "https://drive.example.com")
        self.assertTrue(self.service.url_verified)
        health_mock.assert_called_once_with("https://drive.example.com", timeout=15)

    def test_named_tunnel_rejects_invalid_tunnel_url_before_spawn(self):
        settings.TUNNEL_TOKEN = "eyJfakeToken"
        settings.TUNNEL_URL = "http://insecure.example.com"

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen") as popen_mock:
            with self.assertRaises(RuntimeError) as ctx:
                self.service.start_tunnel(8000)

        self.assertIn("valid HTTPS URL", str(ctx.exception))
        popen_mock.assert_not_called()

    def test_named_tunnel_early_exit_surfaces_token_hint(self):
        settings.TUNNEL_TOKEN = "bad-token"
        settings.TUNNEL_URL = ""
        fake_proc = FakeProcess(
            ["ERR failed to decode tunnel token: Unauthorized\n"],
            exit_code_after_read=1,
        )

        with mock.patch.object(self.service, "ensure_binary", return_value=Path("cloudflared")), \
             mock.patch("subprocess.Popen", return_value=fake_proc):
            with self.assertRaises(RuntimeError) as ctx:
                self.service.start_tunnel(8000)

        self.assertIn("token", str(ctx.exception).lower())
        self.assertIn("Unauthorized", str(ctx.exception))


class LauncherAndBannerTests(unittest.TestCase):
    def test_print_banner_named_tunnel_without_url_does_not_say_local_only(self):
        buf = io.StringIO()
        with mock.patch.object(run_module, "tunnel_service", types.SimpleNamespace(url_verified=False), create=True), \
             mock.patch.object(run_module, "settings", types.SimpleNamespace(HOST="127.0.0.1", PORT=8000), create=True), \
             mock.patch("sys.stdout", buf):
            run_module.print_banner(
                public_url=None,
                username="admin",
                password="secret",
                root_dir=Path("."),
                lang="en",
                tunnel_active=True,
            )

        output = buf.getvalue()
        self.assertIn("NAMED TUNNEL ACTIVE", output)
        self.assertNotIn("LOCAL ONLY", output)

    def test_has_launch_overrides_detects_token_and_restart(self):
        with mock.patch("sys.argv", ["start_server.py", "--foreground"]):
            args, extra = start_server_module.parse_args()
        self.assertFalse(start_server_module._has_launch_overrides(args, extra))

        with mock.patch("sys.argv", ["start_server.py", "--foreground", "--token", "abc"]):
            args, extra = start_server_module.parse_args()
        self.assertTrue(start_server_module._has_launch_overrides(args, extra))

        with mock.patch("sys.argv", ["start_server.py", "--tunnel-url", "https://a.example.com"]):
            args, extra = start_server_module.parse_args()
        self.assertTrue(start_server_module._has_launch_overrides(args, extra))

    def test_start_server_restarts_existing_when_token_is_passed(self):
        with mock.patch("sys.argv", ["start_server.py", "--token", "new-token", "--tunnel-url", "https://a.example.com"]):
            with mock.patch.object(start_server_module, "get_existing_project_server_pid", return_value=(12345, None)), \
                 mock.patch.object(start_server_module, "stop_existing_server_process", return_value=True) as stop_mock, \
                 mock.patch("time.sleep"), \
                 mock.patch("subprocess.Popen") as popen_mock:
                fake_server = mock.MagicMock()
                fake_server.pid = 67890
                fake_server.poll.return_value = None
                popen_mock.return_value = fake_server
                with mock.patch.object(start_server_module, "LOG_PATH", Path("test_server_tmp.log")), \
                     mock.patch.object(start_server_module, "PID_PATH", Path("test_server_tmp.pid")):
                    try:
                        # Write PUBLIC_READY so wait loop exits on first poll
                        Path("test_server_tmp.log").write_text("PUBLIC_READY https://a.example.com\n", encoding="utf-8")
                        with mock.patch("builtins.open", side_effect=[io.StringIO(), open("test_server_tmp.log", "r", encoding="utf-8"), open("test_server_tmp.log", "r", encoding="utf-8")]):
                            start_server_module.main()
                    finally:
                        Path("test_server_tmp.log").unlink(missing_ok=True)
                        Path("test_server_tmp.pid").unlink(missing_ok=True)

        stop_mock.assert_called_once_with(12345)
        launched_cmd = popen_mock.call_args[0][0]
        self.assertIn("--token", launched_cmd)
        self.assertIn("new-token", launched_cmd)
        self.assertIn("--tunnel-url", launched_cmd)
        self.assertIn("https://a.example.com", launched_cmd)

    def test_start_server_attaches_without_overrides(self):
        with mock.patch("sys.argv", ["start_server.py", "--foreground"]):
            with mock.patch.object(start_server_module, "get_existing_project_server_pid", return_value=(12345, None)), \
                 mock.patch.object(start_server_module, "stop_existing_server_process") as stop_mock, \
                 mock.patch.object(start_server_module, "attach_to_existing_server") as attach_mock:
                start_server_module.main()

        stop_mock.assert_not_called()
        attach_mock.assert_called_once_with(12345, 300)


class PortManagerTests(unittest.TestCase):
    def test_resolve_origin_url_falls_back_to_ipv6_loopback(self):
        ipv4_sock = mock.MagicMock()
        ipv4_sock.connect_ex.return_value = 111
        ipv4_sock.__enter__.return_value = ipv4_sock

        ipv6_sock = mock.MagicMock()
        ipv6_sock.connect_ex.return_value = 0
        ipv6_sock.__enter__.return_value = ipv6_sock

        with mock.patch("socket.socket", side_effect=[ipv4_sock, ipv6_sock]):
            origin = PortManager._resolve_origin_url(3000)

        self.assertEqual(origin, "http://[::1]:3000")


if __name__ == "__main__":
    unittest.main()
