"""Render PDF pages to PNG.

Locally modified: use a bounded Poppler invocation, preserve source page
numbers, and publish only to a fresh output directory.
"""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path


def convert(pdf_path, output_dir, max_dim=1000, *, first_page=1, last_page=None, timeout=60):
    source = Path(pdf_path).resolve(strict=True)
    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Output directory already exists: {output}")
    if min(first_page, max_dim, timeout) < 1 or (last_page is not None and last_page < first_page):
        raise ValueError("Use positive dimensions, timeout and an ordered 1-based page range")
    with tempfile.TemporaryDirectory(prefix=".pdf-pages-", dir=output.parent) as temp:
        rendered = Path(temp) / "rendered"
        rendered.mkdir(mode=0o700)
        command = ["pdftoppm", "-png", "-scale-to", str(max_dim), "-f", str(first_page)]
        if last_page is not None:
            command.extend(["-l", str(last_page)])
        result = subprocess.run(
            [*command, str(source), str(rendered / "page")],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip() or f"pdftoppm exited {result.returncode}")
        pages = sorted((int(p.stem.rsplit("-", 1)[1]), p) for p in rendered.glob("page-*.png"))
        numbers = [number for number, _ in pages]
        if (not numbers or numbers[0] != first_page or
                numbers[-1] != (last_page or numbers[-1]) or
                len(numbers) != numbers[-1] - first_page + 1):
            raise ValueError("No complete render for the requested page range")
        output.mkdir(mode=0o700)
        for number, path in pages:
            destination = output / f"page_{number}.png"
            os.link(path, destination)
            print(f"Saved page {number} as {destination}")
    print(f"Converted {len(pages)} pages to PNG images")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input_pdf")
    parser.add_argument("output_directory", help="new directory under an existing parent")
    parser.add_argument("--first-page", type=int, default=1)
    parser.add_argument("--last-page", type=int)
    args = parser.parse_args()
    try:
        convert(args.input_pdf, args.output_directory,
                first_page=args.first_page, last_page=args.last_page)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Error: {error}\n")
