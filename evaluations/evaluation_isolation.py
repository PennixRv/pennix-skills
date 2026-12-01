"""Filesystem/PID/environment boundary for the existing native case runner."""

import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


def _private_directory(value):
    path = Path(value)
    if (not path.is_absolute() or not path.is_dir()
            or Path(tempfile.gettempdir()) not in path.parents
            or any(parent.is_symlink() for parent in (path, *path.parents))
            or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("unsafe_evaluation_directory")
    return path


def command(argv, home, workspace, *, frozen=(), codex_binary=None, evaluation_token=None):
    home, workspace = _private_directory(home), _private_directory(workspace)
    if home == workspace or home in workspace.parents or workspace in home.parents:
        raise ValueError("overlapping_evaluation_directories")
    binary = shutil.which("bwrap")
    if binary is None:
        raise ValueError("bubblewrap_required_no_unisolated_fallback")
    binary = Path(binary).resolve(strict=True)
    if binary.stat().st_uid != 0 or binary.stat().st_mode & 0o022:
        raise ValueError("untrusted_bubblewrap_binary")
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(v, str) for v in argv):
        raise ValueError("invalid_native_command")
    if evaluation_token is not None and (
            not isinstance(evaluation_token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", evaluation_token)):
        raise ValueError("invalid_evaluation_capability")
    result = [str(binary), "--die-with-parent", "--new-session", "--unshare-all", "--share-net",
              "--cap-drop", "ALL", "--clearenv"]
    # Only immutable OS runtime roots, not host HOME, /run, /sys or /tmp contents.
    for root in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(root).exists():
            result.extend(("--ro-bind", root, root))
    for path in ("/etc/ssl/certs", "/etc/resolv.conf", "/etc/hosts"):
        if Path(path).exists():
            result.extend(("--ro-bind", path, path))
    if codex_binary is not None:
        binary_path = Path(codex_binary).resolve(strict=True)
        info = binary_path.stat()
        if (binary_path.name != "codex" or not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0 or info.st_mode & 0o022 or not info.st_mode & 0o111):
            raise ValueError("untrusted_codex_runtime")
        result.extend(("--ro-bind", str(binary_path), str(binary_path)))
        companion = binary_path.with_name("codex-code-mode-host")
        if companion.exists() or companion.is_symlink():
            info = companion.stat()
            if (companion.is_symlink() or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != 0 or info.st_mode & 0o022 or not info.st_mode & 0o111):
                raise ValueError("untrusted_codex_code_mode_host")
            result.extend(("--ro-bind", str(companion), str(companion)))
    result.extend(("--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                   "--bind", str(home), str(home), "--bind", str(workspace), str(workspace)))
    for value in frozen:
        path = Path(value)
        if (not path.is_absolute() or not (path.is_relative_to(home) or path.is_relative_to(workspace))
                or any(parent.is_symlink() for parent in (path, *path.parents))
                or not path.exists() or not (path.is_file() or path.is_dir())):
            raise ValueError("unsafe_frozen_evaluation_asset")
        result.extend(("--ro-bind", str(path), str(path)))
    environment = {"HOME": str(home), "CODEX_HOME": str(home / ".codex"),
                   "PATH": str(home / ".local/bin") + ":/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                   "TZ": "UTC", "PYTHONNOUSERSITE": "1"}
    if evaluation_token is not None:
        environment["PENNIX_WORKFLOW_EVAL_TOKEN"] = evaluation_token
    for key, value in environment.items():
        result.extend(("--setenv", key, value))
    return [*result, "--chdir", str(workspace), "--", *argv]
