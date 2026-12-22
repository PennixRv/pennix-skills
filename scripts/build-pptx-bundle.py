#!/usr/bin/env python3
"""Build the fixed PPT Master payload from verified official materials.

MiSans files are deliberately not included. Lifecycle fetches them for each site.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import urllib.request
import zipfile

SKILL = Path(__file__).resolve().parents[1] / "skills/pennix-pptx"


def fetch(spec: dict, cache: Path) -> Path:
    path = cache / spec["name"]
    if not path.exists():
        with urllib.request.urlopen(spec["url"], timeout=90) as incoming, path.open("xb") as output:
            while chunk := incoming.read(1024 * 1024):
                output.write(chunk)
    if hashlib.sha256(path.read_bytes()).hexdigest() != spec["sha256"]:
        raise ValueError(f"official material differs: {path.name}")
    return path


def engine_files(archive: Path) -> dict[str, bytes]:
    prefix = "ppt-master/skills/ppt-master/"
    files = {}
    with zipfile.ZipFile(archive) as source:
        for item in source.infolist():
            path = PurePosixPath(item.filename)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("unsafe official archive path")
            if not item.filename.startswith(prefix) or item.is_dir():
                continue
            name = item.filename[len(prefix):]
            if "__pycache__" in path.parts or name.endswith(".pyc"):
                continue
            if name in files:
                raise ValueError("duplicate official archive file")
            files[name] = source.read(item)
    target = "scripts/svg_to_pptx/drawingml/utils.py"
    text = files[target].decode()
    changes = [
        ("import math\n", "import math\nimport os\n"),
        ("EA_FONTS = _WINDOWS_EA_FACES | {\n",
         "EA_FONTS = _WINDOWS_EA_FACES | {\n    'MiSans', 'MiSans L3', 'MiSans TC',\n"),
        (") or FONT_FALLBACK_WIN.get(font, font)\n",
         ") or FONT_FALLBACK_WIN.get(font, font)\n"
         "        # Pennix new-authoring only; roundtrip keeps original font mapping.\n"
         "        if os.environ.get('PENNIX_PPTX_AUTHORING') == '1' and font == 'Source Han Serif SC':\n"
         "            win_font = font\n"),
    ]
    for before, after in changes:
        if text.count(before) != 1:
            raise ValueError("font adaptation no longer applies exactly")
        text = text.replace(before, after)
    files[target] = text.encode()
    return {"engine/" + key: value for key, value in files.items()}


def build(cache: Path, output: Path) -> dict:
    specs = json.loads((SKILL / "sources.json").read_text())
    descriptor = json.loads((SKILL / "backend.json").read_text())
    cache.mkdir(parents=True, exist_ok=True)
    files = engine_files(fetch(specs["engine"], cache))
    for spec in specs["wheels"]:
        files["wheels/" + spec["name"]] = fetch(spec, cache).read_bytes()
    for spec in specs["fonts"]:
        if spec["redistribute"]:
            files["font-archives/" + spec["name"]] = fetch(spec, cache).read_bytes()
    files["sources.json"] = (SKILL / "sources.json").read_bytes()
    files["backend.json"] = (SKILL / "backend.json").read_bytes()
    requirements = []
    for spec in specs["wheels"]:
        name, version = spec["name"].split("-")[:2]
        requirements.append(f"{name}=={version} --hash=sha256:{spec['sha256']}")
    files["requirements.txt"] = ("\n".join(requirements) + "\n").encode()
    # Fixed timestamps, ownership, order and modes make the published payload reproducible.
    with output.open("xb") as raw, gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as bundle:
            for name, content in sorted(files.items()):
                entry = tarfile.TarInfo("pennix-pptx/" + name)
                entry.size, entry.mode = len(content), 0o644
                bundle.addfile(entry, io.BytesIO(content))
    return {**descriptor, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "bytes": output.stat().st_size, "files": len(files)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--materials", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.materials, args.output), ensure_ascii=False, indent=2))
