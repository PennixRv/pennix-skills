"""Verify per-slide speech against the actual PPTX, then write a rehearsal script.

usage: speaker_notes.py DECK.pptx PAGES.json OUTPUT.md
PAGES is an ordered array: {part, title, seconds, sources: [str], speech}.
The part is the actual package part (e.g. ppt/slides/slide2.xml), not a page number.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from slide_text import read_slide_text


def script(deck: Path, pages: list[dict]) -> str:
    slides = read_slide_text(deck)
    if not isinstance(pages, list) or not slides or len(pages) != len(slides):
        raise ValueError("page count does not match actual presentation")
    sections = ["# 演示讲稿\n"]
    total = 0
    for number, (slide, page) in enumerate(zip(slides, pages), 1):
        if (not isinstance(page, dict)
                or not isinstance(page.get("title"), str) or not page["title"].strip()
                or type(page.get("seconds")) is not int or page["seconds"] < 0
                or not isinstance(page.get("sources"), list)
                or any(not isinstance(s, str) for s in page["sources"])
                or not isinstance(page.get("speech"), str)):
            raise ValueError(f"invalid page metadata: {number}")
        speech = page["speech"].strip()
        if (page.get("part") != slide["part"] or not speech
                or speech != "\n".join(slide["notes"]).strip()):
            raise ValueError(f"speaker notes mismatch at page {number}: {slide['part']}")
        total += page["seconds"]
        sources = "、".join(page["sources"]) or "本次提供的材料"
        sections.append(f"## {number}. {page['title']}\n\n"
                        f"预计用时：{page['seconds']} 秒。备查：{sources}。\n\n{speech}\n")
    sections.append(f"预计口播：{total} 秒；未作实际排练计时。\n")
    return "\n".join(sections)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("pages", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    text = script(args.deck, json.loads(args.pages.read_text()))
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(text)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Error: {error}")
