"""Exercise the checked-in inner Bash entry without Docker or package installation."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class CiFailurePropagationTests(unittest.TestCase):
    def test_nested_find_failure_is_not_hidden_by_the_successful_pipeline_tail(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/verify.yml").read_text())
        step = next(item for item in workflow["jobs"]["verify"]["steps"]
                    if item.get("name") == "Run Python Skill tests")
        outer = shlex.split(step["run"])
        body = shlex.split(outer[-1])
        second = body.index("runuser", body.index("runuser") + 1)
        nested = body[body.index("bash", second):]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, command in (("find", "exit 29"), ("xargs", "exit 0")):
                path = root / name
                path.write_text("#!/bin/bash\n" + command + "\n")
                path.chmod(0o700)
            nested[-1] = nested[-1].replace("cd /workspace", "cd " + shlex.quote(directory))
            result = subprocess.run(nested, env={**os.environ, "PATH": directory + ":" + os.environ["PATH"]},
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(result.returncode, 29, result.stderr)

    def test_container_shell_preserves_the_first_failed_step(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/verify.yml").read_text())
        step = next(item for item in workflow["jobs"]["verify"]["steps"]
                    if item.get("name") == "Run Python Skill tests")
        command = shlex.split(step["run"])
        shell = command[command.index("bash"):]
        for failure, expected, called in (("package", 21, ["package"]),
                                          ("first", 22, ["package", "runuser", "first"]),
                                          ("second", 23, ["package", "runuser", "first", "runuser", "second"]),
                                          ("none", 0, ["package", "runuser", "first", "runuser", "second"])):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                # A login shell may replace PATH, so bind fixture tools inside the shell.
                for name, body in {
                    "pacman": 'echo package >> "$TRACE"; [ "$FAILURE" != package ] || exit 21',
                    "runuser": 'echo runuser >> "$TRACE"; case "$*" in *find\\ skills*) name=second; code=23;; *) name=first; code=22;; esac; echo "$name" >> "$TRACE"; [ "$FAILURE" != "$name" ] || exit "$code"',
                }.items():
                    path = root / name
                    path.write_text("#!/bin/bash\n" + body + "\n")
                    path.chmod(0o700)
                inner = [*shell[:-1], "export PATH=" + shlex.quote(directory) + ':\"$PATH\"; ' + shell[-1]]
                result = subprocess.run(inner, env={**os.environ, "TRACE": str(root / "trace"),
                    "FAILURE": failure}, capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual((root / "trace").read_text().splitlines(), called)

    def test_sync_does_not_install_retired_search_dependencies(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/sync-collection.yml").read_text())
        commands = "\n".join(step.get("run", "") for step in workflow["jobs"]["sync"]["steps"])
        self.assertNotIn("pennix-grok-search", commands)
        self.assertNotIn("tavily", commands.lower())


if __name__ == "__main__":
    unittest.main()
