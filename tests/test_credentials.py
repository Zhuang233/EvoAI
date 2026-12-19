"""凭据工具的离线测试。模拟系统服务，不访问本机凭据库。"""
import argparse
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, call, patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools/credentials/evoai-cred"


class TeamCredentials(unittest.TestCase):
    def setUp(self):
        self.cli = runpy.run_path(str(SCRIPT))

    def test_names_cannot_select_other_paths_or_units(self):
        for name in ("", ".", "../key", "a/b", "-option", "a@b", "a b", "x\n", "a" * 64):
            with self.subTest(name=name), self.assertRaises(argparse.ArgumentTypeError):
                self.cli["alias"](name)

    def test_run_passes_secret_only_in_child_environment(self):
        args = self.cli["parse_args"](["run", "repo", "GH_TOKEN", "gh", "repo", "view"])
        with patch.dict(os.environ, {}, clear=True), patch("os.geteuid", return_value=1000), \
                patch("subprocess.run") as decrypt, patch("os.execvpe", side_effect=SystemExit) as execute:
            decrypt.return_value.stdout = b"temporary test value"
            with self.assertRaises(SystemExit):
                self.cli["invoke"](args)
            self.assertNotIn("GH_TOKEN", os.environ)
            execute.assert_called_once_with("gh", ["gh", "repo", "view"], {b"GH_TOKEN": b"temporary test value"})
            self.assertNotIn("temporary test value", str(decrypt.call_args))
            self.assertEqual(decrypt.call_args.kwargs["stdout"], subprocess.PIPE)

    def test_unlock_failure_never_uses_a_personal_token(self):
        args = self.cli["parse_args"](["run", "missing", "GH_TOKEN", "gh", "repo", "view"])
        with patch("os.geteuid", return_value=1000), patch("os.execvpe") as execute, \
                patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "decrypt")):
            with self.assertRaises(subprocess.CalledProcessError):
                self.cli["invoke"](args)
            execute.assert_not_called()

    def test_missing_agent_never_uses_a_personal_key(self):
        for action in ("git", "ssh"):
            args = self.cli["parse_args"]([action, "missing", "example.invalid"])
            with patch("os.geteuid", return_value=1000), patch.object(Path, "is_socket", return_value=False), \
                    patch("os.execv") as execv, self.assertRaises(SystemExit):
                self.cli["invoke"](args)
            execv.assert_not_called()

    def test_failed_rotation_restores_old_ciphertext_and_restarts_agent(self):
        def encrypt(command, *, input, check):
            self.assertEqual(input, b"temporary test input")
            self.assertNotIn("temporary test input", str(command))
            self.assertIn("--name=ssh.build", command)
            Path(command[-1]).write_bytes(b"new ciphertext")

        args = self.cli["parse_args"](["put", "ssh", "build", "--replace"])
        unit = "evoai-ssh@build.service"
        put = self.cli["put"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ssh.build"
            path.write_bytes(b"old ciphertext")
            service = Mock(side_effect=[None, subprocess.CalledProcessError(1, "restart"), None])
            with patch.dict(put.__globals__, STORE=Path(tmp), systemctl=service,
                            read_input=lambda kind: b"temporary test input"), \
                    patch("subprocess.run", side_effect=encrypt):
                with self.assertRaises(subprocess.CalledProcessError):
                    put(path, args, unit)
                self.assertEqual(service.call_args_list, [
                    call("enable", unit), call("restart", unit), call("restart", unit)])
            self.assertEqual(path.read_bytes(), b"old ciphertext")
            self.assertEqual(list(path.parent.iterdir()), [path])
