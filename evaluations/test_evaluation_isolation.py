import json
import os
from pathlib import Path
import subprocess
import shutil
import socket
import tempfile
import unittest

import evaluation_isolation


class EvaluationIsolationTests(unittest.TestCase):
    def test_code_mode_companion_is_bound_individually_without_opening_its_install_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            home, workspace = Path(directory) / "home", Path(directory) / "workspace"
            home.mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            binary = Path(shutil.which("codex")).resolve(strict=True)
            companion = binary.with_name("codex-code-mode-host")
            self.assertTrue(companion.is_file())
            argv = evaluation_isolation.command(["true"], home, workspace, codex_binary=binary)
            self.assertIn(["--ro-bind", str(companion), str(companion)],
                          [argv[index:index + 3] for index in range(len(argv) - 2)])
            self.assertNotIn(["--ro-bind", str(binary.parent), str(binary.parent)],
                             [argv[index:index + 3] for index in range(len(argv) - 2)])

    def test_only_the_ephemeral_evaluation_capability_reaches_the_private_client(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, workspace = root / "home", root / "fixture"
            home.mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            script = "import json,os;print(json.dumps({'token':os.getenv('PENNIX_WORKFLOW_EVAL_TOKEN'),'path':os.environ['PATH']}))"
            token = "A" * 43
            argv = evaluation_isolation.command(["python3", "-c", script], home, workspace, evaluation_token=token)
            result = subprocess.run(argv, env={**os.environ, "PENNIX_WORKFLOW_EVAL_TOKEN": "host-sentinel"},
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"token": token,
                "path": str(home / ".local/bin") + ":/usr/bin:/bin"})
            for invalid in ("host-sentinel", "sk-" + "x" * 43, token + "\n"):
                with self.assertRaisesRegex(ValueError, "capability"):
                    evaluation_isolation.command(["true"], home, workspace, evaluation_token=invalid)

    def test_native_codex_tool_sandbox_denies_network_while_the_isolated_client_can_reach_loopback(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket() as listener:
            root = Path(directory)
            home, workspace = root / "home", root / "fixture"
            home.mkdir(mode=0o700)
            (home / ".codex").mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            script = (
                "import json,socket\n"
                "connected=False\n"
                f"try:\n s=socket.create_connection(('127.0.0.1',{port}),timeout=1);s.close();connected=True\n"
                "except OSError: pass\n"
                "print(json.dumps({'connected':connected}))\n"
            )
            codex = Path(shutil.which("codex")).resolve(strict=True)
            plain = evaluation_isolation.command(["python3", "-c", script], home, workspace)
            client = subprocess.run(plain, capture_output=True, text=True, timeout=15)
            self.assertEqual(client.returncode, 0, client.stderr)
            self.assertTrue(json.loads(client.stdout)["connected"])
            listener.settimeout(2)
            accepted, _ = listener.accept()
            accepted.close()
            native = evaluation_isolation.command(
                [str(codex), "sandbox", "-c", 'sandbox_mode="read-only"',
                 "-c", "sandbox_read_only.network_access=false", "--", "python3", "-c", script],
                home, workspace, codex_binary=codex)
            tool = subprocess.run(native, capture_output=True, text=True, timeout=20)
            self.assertEqual(tool.returncode, 0, tool.stderr)
            self.assertFalse(json.loads(tool.stdout)["connected"])
            listener.settimeout(0.1)
            with self.assertRaises(TimeoutError):
                listener.accept()

    def test_real_namespace_hides_sentinels_environment_parent_process_and_writes_to_frozen_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, workspace, hidden = root / "home", root / "fixture", root / "outside-sentinel"
            home.mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            hidden.write_text("not a real credential")
            config = home / "config.json"
            config.write_text('{"fixed":true}')
            script = (
                "import json,os,pathlib\n"
                f"hidden=pathlib.Path({str(hidden)!r})\n"
                f"config=pathlib.Path({str(config)!r})\n"
                "blocked=False\n"
                "try: config.write_text('changed')\n"
                "except OSError: blocked=True\n"
                "print(json.dumps({'hidden':hidden.exists(),'secret_env':'SECRET_SENTINEL' in os.environ,"
                "'thread_env':'CODEX_THREAD_ID' in os.environ,'config_read':config.read_text(),"
                "'frozen_write_blocked':blocked,'parent_pid':os.getppid(),"
                f"'host_parent_visible':pathlib.Path('/proc/{os.getpid()}/environ').exists(),"
                "'pid_count':sum(p.name.isdigit() for p in pathlib.Path('/proc').iterdir())}))\n"
            )
            argv = evaluation_isolation.command(["python3", "-c", script], home, workspace, frozen=[config])
            result = subprocess.run(argv, env={**os.environ, "SECRET_SENTINEL": "not-a-real-key",
                                               "CODEX_THREAD_ID": "not-a-real-session"},
                                    text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            observed = json.loads(result.stdout)
            self.assertFalse(observed["hidden"])
            self.assertFalse(observed["secret_env"])
            self.assertFalse(observed["thread_env"])
            self.assertFalse(observed["host_parent_visible"])
            self.assertTrue(observed["frozen_write_blocked"])
            self.assertEqual(observed["config_read"], '{"fixed":true}')
            self.assertLess(observed["pid_count"], 6)
            self.assertEqual(config.read_text(), '{"fixed":true}')

    def test_rejects_broad_or_symlinked_frozen_assets_and_overlapping_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, workspace = root / "home", root / "fixture"
            home.mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            (home / "link").symlink_to(root)
            for asset in (root, home / "link"):
                with self.assertRaisesRegex(ValueError, "frozen"):
                    evaluation_isolation.command(["true"], home, workspace, frozen=[asset])
            with self.assertRaisesRegex(ValueError, "overlapping"):
                evaluation_isolation.command(["true"], home, home)


if __name__ == "__main__":
    unittest.main()
