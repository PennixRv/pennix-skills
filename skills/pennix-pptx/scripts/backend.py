"""Run the fixed PPT Master tools using the Lifecycle-owned offline runtime."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

TOOLS = {
    name: f"scripts/{name}.py" for name in (
        "text_measure", "data_visual_svg", "svg_quality_checker", "svg_to_pptx",
        "pptx_to_svg", "pptx_delivery_check", "attribution_guard",
    )
}
SKILL = Path(__file__).resolve().parents[1]


def runtime() -> dict:
    expected = json.loads((SKILL / "backend.json").read_text())
    result = subprocess.run(
        ["pennix", "status", "--component", "pennix-skills", "--json"],
        text=True, capture_output=True, timeout=60, check=False)
    if result.returncode:
        raise ValueError("Lifecycle 定向状态不可用；请通过 pennix 原生入口核验，不安装临时后端")
    value = json.loads(result.stdout)["pptx_runtime"]
    if value["state"] != "ready":
        raise ValueError(f"制作运行时 {value['state']}: {value.get('detail', '')}")
    for key in ("contract_version", "bundle_id", "engine_version", "python_abi"):
        if value.get(key) != expected[key]:
            raise ValueError(f"Skill 与制作运行时不配对: {key}")
    for key in ("python", "engine", "fonts", "root", "fontconfig"):
        path = Path(value["paths"][key])
        if not path.is_absolute() or not path.exists():
            raise ValueError(f"owner 未提供有效绝对路径: {key}")
    return value


def sandbox(value: dict, workspace: Path, tool: str, arguments: list[str]) -> list[str]:
    paths = value["paths"]
    return [
        "bwrap", "--unshare-net", "--unshare-ipc", "--unshare-pid",
        "--die-with-parent", "--new-session", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
        "--ro-bind-try", "/etc/fonts", "/etc/fonts",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--ro-bind", paths["root"], paths["root"],
        "--bind", str(workspace), "/work", "--chdir", "/work",
        "--setenv", "HOME", "/work", "--setenv", "PATH", "/usr/bin",
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--setenv", "FONTCONFIG_FILE", paths["fontconfig"],
        "--setenv", "XDG_CACHE_HOME", "/work/.cache",
        "--setenv", "SAL_USE_VCLPLUGIN", "svp",
        paths["python"], "-B", str(Path(paths["engine"]) / TOOLS[tool]), *arguments,
    ]


def export_report(workspace: Path, arguments: list[str]) -> None:
    if not arguments or "-o" not in arguments:
        raise ValueError("export requires an explicit project and -o output")
    project = Path(arguments[0])
    output = Path(arguments[arguments.index("-o") + 1])
    if not project.is_relative_to("/work") or not output.is_relative_to("/work"):
        raise ValueError("export project and output must be inside /work")
    report = workspace / project.relative_to("/work") / "validation" / f"{output.stem}.report.json"
    if not report.resolve().is_relative_to(workspace):
        raise ValueError("export report escapes workspace")
    value = json.loads(report.read_text())
    if (value.get("schema") != "ppt-master.pptx-postflight-report.v1"
            or value.get("status") not in {"passed", "passed-with-warnings"}
            or value.get("output", {}).get("path") != str(output)):
        raise ValueError("export final report is missing, unknown or failed; do not deliver")
    if "--quick-generate" in arguments and (
            value.get("checks", {}).get("quality_gate") != "passed"
            or value.get("quality", {}).get("source_match") != "passed"):
        raise ValueError("export quality gate or current source match failed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=["status", "docs", "render", *TOOLS])
    parser.add_argument("--workspace", type=Path)
    # Keep upstream arguments after --; the adapter does not parse or rewrite their schema.
    argv = sys.argv[1:]
    index = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:index])
    arguments = argv[index + 1:] if index < len(argv) else []
    value = runtime()
    if args.tool == "status":
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    if args.workspace is None:
        parser.error("--workspace is required")
    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_dir() or workspace == Path.home() or workspace == Path("/"):
        raise ValueError("expected a dedicated existing workspace")
    if args.tool == "docs":
        if len(arguments) != 1:
            raise ValueError("docs requires one backend-relative Markdown path")
        engine = Path(value["paths"]["engine"])
        target = (engine / arguments[0]).resolve(strict=True)
        if not target.is_relative_to(engine) or target.suffix != ".md":
            raise ValueError("expected a backend Markdown document")
        print(target.read_text())
        return 0
    if args.tool == "render":
        from office.soffice import run_soffice
        local = []
        for item in arguments:
            if item == "/work" or item.startswith("/work/"):
                path = workspace / item.removeprefix("/work").lstrip("/")
                if not path.resolve().is_relative_to(workspace):
                    raise ValueError("render path escapes workspace")
                local.append(str(path))
            else:
                local.append(item)
        return run_soffice(local, font_directory=Path(value["paths"]["fonts"]),
                           timeout=180).returncode
    help_only = any(option in arguments for option in ("-h", "--help"))
    if args.tool == "svg_to_pptx" and not help_only:
        if not arguments or "-o" not in arguments:
            raise ValueError("export requires an explicit project and -o output")
        if "--native-charts-and-tables" not in arguments:
            raise ValueError("export requires --native-charts-and-tables, including roundtrip edits")
    result = subprocess.run(sandbox(value, workspace, args.tool, arguments),
                            check=False, timeout=600)
    if not result.returncode and args.tool == "svg_to_pptx" and not help_only:
        export_report(workspace, arguments)
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Error: {error}")
