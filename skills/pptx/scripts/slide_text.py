"""Read slides and speaker notes directly from a PPTX or POTX archive."""

import argparse
import json
from pathlib import Path
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile

import defusedxml.minidom
from defusedxml.common import DefusedXmlException

from office.helpers import (
    PACKAGE_REL_NS, PRESENTATION_REL_NS, listed_slide_parts, opc_target,
    presentation_slide_relationships,
)


def read_slide_text(path: Path) -> list[dict]:
    with ZipFile(path) as package:
        entries = package.namelist()
        names = set(entries)
        if len(names) != len(entries):
            raise ValueError("duplicate archive parts")

        def dom(part):
            return defusedxml.minidom.parseString(package.read(part), forbid_dtd=True)

        def paragraphs(document):
            return ["".join(
                text.data for run in paragraph.getElementsByTagNameNS(drawing, "t")
                for text in run.childNodes if text.nodeType == text.TEXT_NODE
            ) for paragraph in document.getElementsByTagNameNS(drawing, "p")]

        presentation = "ppt/presentation.xml"
        namespace = dom(presentation).documentElement.namespaceURI
        drawing = (
            "http://purl.oclc.org/ooxml/drawingml/main" if namespace ==
            "http://purl.oclc.org/ooxml/presentationml/main" else
            "http://schemas.openxmlformats.org/drawingml/2006/main"
        )
        relations = presentation_slide_relationships(dom("ppt/_rels/presentation.xml.rels"))
        parts = listed_slide_parts(package.read(presentation), relations, names.__contains__)
        slides = []
        for part in parts:
            slide = dom(part)
            part_path = Path(part)
            rel_path = (part_path.parent / "_rels" / (part_path.name + ".rels")).as_posix()
            notes = []
            if rel_path in names:
                for rel in dom(rel_path).getElementsByTagNameNS(PACKAGE_REL_NS, "Relationship"):
                    if rel.getAttribute("Type") != PRESENTATION_REL_NS[namespace] + "/notesSlide":
                        continue
                    target = opc_target(rel.getAttribute("Target"), part, rel.getAttribute("TargetMode"))
                    if target is not None:
                        for shape in dom(target).getElementsByTagNameNS(namespace, "sp"):
                            if any(ph.getAttribute("type") == "body" for ph in
                                   shape.getElementsByTagNameNS(namespace, "ph")):
                                notes.extend(paragraphs(shape))
            slides.append({"part": part, "text": paragraphs(slide), "notes": notes})
        return slides


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.input.suffix.lower() not in {".pptx", ".potx"}:
        parser.error("expected a .pptx or .potx file")
    try:
        print(json.dumps(read_slide_text(args.input), ensure_ascii=False, indent=2))
    except (OSError, ValueError, BadZipFile, KeyError, ExpatError, DefusedXmlException) as error:
        parser.exit(1, f"Error: {error}\n")
