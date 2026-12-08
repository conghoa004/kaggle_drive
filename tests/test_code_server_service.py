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
            self.assertTrue((target_workdir / "services").is_dir())
            self.assertTrue(any((target_workdir / "services").rglob("*.sh")))
            expected_workdir = str(target_workdir.resolve())
            cmd, kwargs = popen_mock.call_args[0][0], popen_mock.call_args[1]
            self.assertEqual(cmd[-1], expected_workdir)
            self.assertEqual(kwargs["cwd"], expected_workdir)

    def test_ensure_workdir_copies_services_without_overwriting_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target_workdir = tmp_path / "workspaces"
            existing_file = target_workdir / "services" / "video2x" / "install.sh"
            existing_file.parent.mkdir(parents=True, exist_ok=True)
            existing_file.write_text("# custom user edit\n", encoding="utf-8")

            settings.CODE_SERVER_WORKDIR = target_workdir
            service = CodeServerService()
            resolved = service.ensure_workdir()

            self.assertEqual(resolved, target_workdir.resolve())
            self.assertEqual(existing_file.read_text(encoding="utf-8"), "# custom user edit\n")
            source_services = Path(__file__).resolve().parent.parent / "services"
            for src_file in source_services.rglob("*"):
                if src_file.is_file() and "__pycache__" not in src_file.parts and not src_file.name.endswith(".pyc"):
                    rel = src_file.relative_to(source_services)
                    self.assertTrue((target_workdir / "services" / rel).is_file(), f"Missing copied file: {rel}")
            self.assertFalse(any(p.name == "__pycache__" for p in (target_workdir / "services").rglob("*")))

    def test_copy_missing_tree_skips_pycache_and_preserves_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src_services"
            dst = tmp_path / "dst_services"
            (src / "demo" / "__pycache__").mkdir(parents=True)
            (src / "demo" / "__pycache__" / "mod.pyc").write_bytes(b"pyc")
            (src / "demo" / "run.py").write_text("print('new')\n", encoding="utf-8")
            (src / "demo" / "extra.sh").write_text("echo ok\n", encoding="utf-8")

            (dst / "demo").mkdir(parents=True)
            (dst / "demo" / "run.py").write_text("print('custom')\n", encoding="utf-8")

            CodeServerService._copy_missing_tree(src, dst)

            self.assertEqual((dst / "demo" / "run.py").read_text(encoding="utf-8"), "print('custom')\n")
            self.assertEqual((dst / "demo" / "extra.sh").read_text(encoding="utf-8"), "echo ok\n")
            self.assertFalse((dst / "demo" / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
