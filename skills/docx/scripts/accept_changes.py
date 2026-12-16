"""Accept all tracked changes in a DOCX copy using isolated LibreOffice.

Locally modified: stage privately, require filesystem and network isolation,
and validate the output before publishing it.
"""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from office.soffice import isolated_office

ACCEPT_CHANGES = """
import subprocess
import time

import uno
from com.sun.star.connection import NoConnectException
from com.sun.star.document.MacroExecMode import NEVER_EXECUTE
from com.sun.star.document.UpdateDocMode import NO_UPDATE

endpoint = "pipe,name=pennix_docx;urp;StarOffice.ComponentContext"
with subprocess.Popen([
    "/usr/bin/soffice", "-env:UserInstallation=file:///work/profile",
    "--headless", "--norestore", "--nodefault", "--accept=" + endpoint,
]) as office:
    try:
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext(
            "com.sun.star.bridge.UnoUrlResolver", local
        )
        deadline = time.monotonic() + 8
        while True:
            try:
                remote = resolver.resolve("uno:" + endpoint)
                break
            except NoConnectException:
                if office.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        desktop = remote.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.Desktop", remote
        )
        props = []
        for name, value in [("MacroExecutionMode", NEVER_EXECUTE), ("UpdateDocMode", NO_UPDATE)]:
            prop = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
            prop.Name, prop.Value = name, value
            props.append(prop)
        doc = desktop.loadComponentFromURL("file:///work/document.docx", "_blank", 0, tuple(props))
        if doc is None or not doc.supportsService("com.sun.star.text.TextDocument"):
            raise RuntimeError("LibreOffice did not load a Word document")
        dispatch = remote.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.DispatchHelper", remote
        )
        dispatch.executeDispatch(doc.getCurrentController().getFrame(),
                                 ".uno:AcceptAllTrackedChanges", "", 0, ())
        if doc.getRedlines().hasElements():
            raise RuntimeError("LibreOffice still reports tracked changes")
        doc.store()
        doc.close(True)
        desktop.terminate()
    finally:
        if office.poll() is None:
            office.terminate()
"""

WORD_NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)
REVISION_TAGS = {
    ns + name for ns in WORD_NAMESPACES for name in (
        "ins", "del", "delText", "delInstrText", "moveFrom", "moveTo",
        "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd",
        "customXmlInsRangeStart", "customXmlInsRangeEnd", "customXmlDelRangeStart",
        "customXmlDelRangeEnd", "customXmlMoveFromRangeStart", "customXmlMoveFromRangeEnd",
        "customXmlMoveToRangeStart", "customXmlMoveToRangeEnd", "cellIns", "cellDel",
        "cellMerge", "numberingChange", "rPrChange", "pPrChange", "sectPrChange",
        "tblPrChange", "tblPrExChange", "tblGridChange", "trPrChange", "tcPrChange",
    )
}


def _validate_copy(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("LibreOffice produced no regular DOCX file")
    with ZipFile(path) as bundle:
        entries = bundle.namelist()
        if len(entries) != len(set(entries)) or bundle.testzip() is not None:
            raise ValueError("invalid output archive")
        document = fromstring(bundle.read("word/document.xml"), forbid_dtd=True)
        if not any(document.tag == ns + "document" and document.find(ns + "body") is not None
                   for ns in WORD_NAMESPACES):
            raise ValueError("missing Word document body")
        for name in entries:
            if PurePosixPath(name).suffix.lower() != ".xml" or not name.startswith("word/"):
                continue
            root = document if name == "word/document.xml" else fromstring(
                bundle.read(name), forbid_dtd=True
            )
            if any(node.tag in REVISION_TAGS for node in root.iter()):
                raise ValueError(f"tracked changes remain in {name}")


def accept_changes(
    input_file: str,
    output_file: str,
) -> tuple[None, str]:
    input_path = Path(input_file)
    output_path = Path(output_file)

    if not input_path.is_file():
        return None, f"Error: Input file not found: {input_file}"

    if not input_path.suffix.lower() == ".docx":
        return None, f"Error: Input file is not a DOCX file: {input_file}"

    if output_path.suffix.lower() != ".docx" or output_path.is_symlink():
        return None, "Error: Output must be a regular DOCX path"

    try:
        if input_path.resolve() == output_path.resolve() or (
            output_path.exists() and input_path.samefile(output_path)
        ):
            return None, "Error: Input and output must be different files"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".docx-accept-", dir=output_path.parent) as temp:
            work = Path(temp).resolve()
            staged = work / "document.docx"
            shutil.copyfile(input_path, staged)
            staged.chmod(0o600)
            result = isolated_office(work, ["/usr/bin/python3", "-I", "-c", ACCEPT_CHANGES],
                                     capture_output=True, text=True, timeout=30, check=False)
            if result.returncode != 0:
                return None, f"Error: Isolated LibreOffice failed: {result.stderr.strip()}"
            _validate_copy(staged)
            os.replace(staged, output_path)
    except subprocess.TimeoutExpired:
        return None, "Error: Isolated LibreOffice timed out; no output was published"
    except (OSError, ValueError, KeyError, BadZipFile, ParseError, DefusedXmlException) as error:
        return None, f"Error: No output was published: {error}"

    return (
        None,
        f"Successfully accepted all tracked changes: {input_file} -> {output_file}",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Accept all tracked changes in a DOCX file"
    )
    parser.add_argument("input_file", help="Input DOCX file with tracked changes")
    parser.add_argument(
        "output_file", help="Output DOCX file (clean, no tracked changes)"
    )
    args = parser.parse_args()

    _, message = accept_changes(args.input_file, args.output_file)
    print(message)

    if message.startswith("Error:"):
        raise SystemExit(1)
