"""Run LibreOffice with an isolated profile; respect environment restrictions.

Modified from Anthropic's Office helper: no AF_UNIX shim or LD_PRELOAD injection.
"""

import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path


def isolated_office(work: Path, command: list[str], *, font_directory: Path | None = None,
                    **kwargs) -> subprocess.CompletedProcess:
    """Run a known Office command with access to only the staged work tree."""
    fonts = []
    if font_directory is not None:
        font_directory = font_directory.resolve(strict=True)
        if not font_directory.is_dir():
            raise ValueError("expected a managed font directory")
        (work / "fonts.conf").write_text(
            '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
            '<fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
            '<dir>/fonts</dir><cachedir>/work/font-cache</cachedir></fontconfig>',
            encoding="utf-8")
        fonts = ["--ro-bind", str(font_directory), "/fonts",
                 "--setenv", "FONTCONFIG_FILE", "/work/fonts.conf"]
    return subprocess.run([
        "bwrap", "--unshare-net", "--unshare-ipc", "--unshare-pid",
        "--die-with-parent", "--new-session", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
        "--ro-bind-try", "/etc/fonts", "/etc/fonts",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--bind", str(work), "/work", "--chdir", "/work",
        "--setenv", "HOME", "/work", "--setenv", "PATH", "/usr/bin",
        "--setenv", "SAL_USE_VCLPLUGIN", "svp", *fonts, *command,
    ], **kwargs)


def run_soffice(args: Iterable[str], *, font_directory: Path | None = None,
                **kwargs) -> subprocess.CompletedProcess:
    args = list(args)
    if len(args) != 6 or args[:2] != ["--headless", "--convert-to"] or args[3] != "--outdir":
        raise ValueError("expected --headless --convert-to FORMAT --outdir DIRECTORY INPUT")
    destination = Path(args[4]).resolve(strict=True)
    source = Path(args[5]).resolve(strict=True)
    extension = args[2].split(":", 1)[0]
    if not extension.isascii() or not extension.isalnum():
        raise ValueError("invalid output extension")
    target = destination / f"{source.stem}.{extension}"
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix=".office-convert-", dir=destination) as directory:
        work = Path(directory)
        shutil.copyfile(source, work / source.name)
        profile = work / "profile/user"
        profile.mkdir(parents=True)
        (profile / "registrymodifications.xcu").write_text(
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                '</item></oor:items>', encoding="utf-8"
        )
        (work / "converted").mkdir()
        kwargs.setdefault("timeout", 60)
        result = isolated_office(work, [
            "/usr/bin/soffice", "-env:UserInstallation=file:///work/profile",
            *args[:4], "/work/converted", f"/work/{source.name}",
        ], font_directory=font_directory, **kwargs)
        candidate = work / "converted" / target.name
        if not result.returncode:
            if not candidate.is_file() or candidate.is_symlink():
                raise ValueError("LibreOffice produced no regular output")
            target.hardlink_to(candidate)
        return result


if __name__ == "__main__":
    import sys
    try:
        result = run_soffice(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Error: {error}")
    sys.exit(result.returncode)
