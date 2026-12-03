import os
import sys
import tempfile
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

from app.config import Settings, settings
from app.services.code_server_service import CodeServerService


class CodeServerServiceTests(unittest.TestCase):
    def setUp(self):
        self.orig_workdir = settings.CODE_SERVER_WORKDIR
        self.orig_dir = settings.CODE_SERVER_DIR
        self.orig_enabled = settings.CODE_SERVER_ENABLED
        self.orig_port = settings.CODE_SERVER_PORT

    def tearDown(self):
        settings.CODE_SERVER_WORKDIR = self.orig_workdir
        settings.CODE_SERVER_DIR = self.orig_dir
        settings.CODE_SERVER_ENABLED = self.orig_enabled
        settings.CODE_SERVER_PORT = self.orig_port

    def test_default_code_server_workdir_is_workspaces(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            cfg = Settings()
        self.assertEqual(cfg.CODE_SERVER_WORKDIR, Path("/workspaces"))

    def test_start_creates_and_uses_code_server_workdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target_workdir = tmp_path / "workspaces"
            cs_dir = tmp_path / ".code_server_bin"

            settings.CODE_SERVER_ENABLED = True
            settings.CODE_SERVER_PORT = 18081
            settings.CODE_SERVER_WORKDIR = target_workdir
            settings.CODE_SERVER_DIR = cs_dir

            service = CodeServerService()
            fake_proc = mock.MagicMock()
            fake_proc.poll.return_value = None
            fake_sock = mock.MagicMock()
            fake_sock.connect_ex.return_value = 1
            fake_sock.__enter__.return_value = fake_sock

            try:
                with mock.patch("socket.socket", return_value=fake_sock), \
                     mock.patch.object(service, "ensure_binary", return_value=Path("/usr/bin/code-server")), \
                     mock.patch("subprocess.Popen", return_value=fake_proc) as popen_mock, \
                     mock.patch("urllib.request.urlopen") as urlopen_mock:
                    urlopen_mock.return_value.__enter__.return_value = mock.MagicMock()
                    started = service.start()
            finally:
                service.stop()

            self.assertTrue(started)
            self.assertTrue(target_workdir.is_dir())
            self.assertTrue((target_workdir / "services" / "video2x" / "install.sh").is_file())
            expected_workdir = str(target_workdir.resolve())
            cmd, kwargs = popen_mock.call_args[0][0], popen_mock.call_args[1]
            self.assertEqual(cmd[-1], expected_workdir)
            self.assertEqual(kwargs["cwd"], expected_workdir)

    def test_ensure_workdir_copies_services_without_overwriting_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_workdir = Path(tmp) / "workspaces"
            existing_file = target_workdir / "services" / "video2x" / "install.sh"
            existing_file.parent.mkdir(parents=True, exist_ok=True)
            existing_file.write_text("# custom user edit\n", encoding="utf-8")

            settings.CODE_SERVER_WORKDIR = target_workdir
            service = CodeServerService()
            resolved = service.ensure_workdir()

            self.assertEqual(resolved, target_workdir.resolve())
            self.assertEqual(existing_file.read_text(encoding="utf-8"), "# custom user edit\n")
            self.assertTrue((target_workdir / "services" / "coder" / "install.sh").is_file())
            self.assertFalse(any(p.name == "__pycache__" for p in (target_workdir / "services").rglob("*")))


if __name__ == "__main__":
    unittest.main()
