"""Recalculate a workbook's formula caches in isolated LibreOffice.

Locally modified: only copy proven caches into the original package. A
conversion failure never replaces the original workbook.
"""

import argparse
import json
import math
import os
import shutil
import stat
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from lxml import etree
from openpyxl import load_workbook

from office.helpers import opc_target
from office.soffice import isolated_office


SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DOC_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PACKAGE_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_LOCATIONS = 100


def _xml(package, path):
    root = etree.fromstring(package.read(path), etree.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError(f"unexpected DTD in {path}")
    return root


def _worksheets(package):
    root = _xml(package, "xl/workbook.xml")
    relations = _xml(package, "xl/_rels/workbook.xml.rels")
    if root.tag != SHEET_NS + "workbook" or relations.tag != PACKAGE_REL_NS + "Relationships":
        raise ValueError("unexpected workbook or relationship type")
    by_id = {}
    for rel in relations.findall(PACKAGE_REL_NS + "Relationship"):
        relation_id = rel.get("Id")
        if not relation_id or relation_id in by_id:
            raise ValueError("missing or duplicate workbook relationship ID")
        by_id[relation_id] = rel
    names, parts = set(), set()
    for sheet in root.findall(f"{SHEET_NS}sheets/{SHEET_NS}sheet"):
        name = sheet.get("name")
        relation = by_id.get(sheet.get(DOC_REL_NS + "id"))
        if not name or name in names or relation is None:
            raise ValueError("workbook has a missing or ambiguous sheet relationship")
        names.add(name)
        kind = relation.get("Type")
        if kind == DOC_REL_NS[1:-1] + "/chartsheet":
            continue
        if kind != DOC_REL_NS[1:-1] + "/worksheet":
            raise ValueError(f"unsupported sheet relationship for {name}")
        part = opc_target(relation.get("Target", ""), "xl/workbook.xml", relation.get("TargetMode", ""))
        if part in parts:
            raise ValueError(f"duplicate worksheet part: {part}")
        parts.add(part)
        yield name, part


def _read_formula_caches(result, package):
    formulas = load_workbook(result, data_only=False, keep_links=False)
    values = load_workbook(result, data_only=True, keep_links=False)
    changes = {}
    errors = defaultdict(list)
    total = 0
    try:
        for sheet, part in _worksheets(package):
            root = _xml(package, part)
            if root.tag != SHEET_NS + "worksheet":
                raise ValueError(f"unexpected worksheet XML for {sheet}")
            edited = False
            for cell in root.iter(SHEET_NS + "c"):
                formula = cell.find(SHEET_NS + "f")
                if formula is None:
                    continue
                location = cell.get("r")
                expected = "=" + (formula.text or "")
                if formula.attrib or formulas[sheet][location].value != expected:
                    raise ValueError(f"cannot prove an unchanged simple formula at {sheet}!{location}")
                result_cell = values[sheet][location]
                value = result_cell.value
                if value is None:
                    raise ValueError(f"missing or ambiguous formula cache at {sheet}!{location}")
                if result_cell.data_type == "e":
                    kind = "e"
                    errors[value].append(f"{sheet}!{location}")
                elif isinstance(value, bool):
                    kind, value = "b", "1" if value else "0"
                elif isinstance(value, str):
                    kind = "str"
                elif isinstance(value, (float, int)) and math.isfinite(value):
                    kind = "n"
                else:
                    raise ValueError(f"unsupported cache type at {sheet}!{location}")
                cell.set("t", kind)
                cache = cell.find(SHEET_NS + "v")
                if cache is None:
                    cache = etree.Element(SHEET_NS + "v")
                    formula.addnext(cache)
                cache.text = str(value)
                edited = True
                total += 1
            if edited:
                changes[part] = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    finally:
        values.close()
        formulas.close()
    summary = {
        key: {"count": len(locations), "locations": locations[:MAX_LOCATIONS],
              **({"locations_truncated": len(locations) - MAX_LOCATIONS} if len(locations) > MAX_LOCATIONS else {})}
        for key, locations in errors.items()
    }
    return changes, {
        "status": "errors_found" if errors else "success",
        "total_errors": sum(map(len, errors.values())),
        "total_formulas": total,
        "error_summary": summary,
    }


def recalc(filename, timeout=30, force=False):
    # The legacy --force argument is accepted, but cannot bypass link isolation.
    path = Path(filename)
    if path.suffix.lower() != ".xlsx" or path.is_symlink() or not path.is_file() or timeout < 1:
        return {"error": "expected a regular .xlsx file and a positive timeout"}
    try:
        with tempfile.TemporaryDirectory(prefix=".xlsx-recalc-", dir=path.absolute().parent) as directory:
            work = Path(directory).resolve()
            original = work / "source.xlsx"
            shutil.copyfile(path, original)
            original.chmod(0o600)
            with ZipFile(original) as package:
                names = package.namelist()
                if len(names) != len(set(names)):
                    raise ValueError("duplicate archive parts")
                lowered = [name.lower() for name in names]
                if any(name.startswith(("xl/externallinks/", "xl/querytables/", "_xmlsignatures/")) or
                       name in {"xl/connections.xml", "xl/vbaproject.bin"} for name in lowered):
                    raise ValueError("external workbook links, data connections, macros and signatures are not recalculated")
                command = [
                    "/usr/bin/soffice", "-env:UserInstallation=file:///work/profile",
                    "--headless", "--norestore", "--convert-to", "xlsx",
                    "--outdir", "/work/calculated", "/work/source.xlsx",
                ]
                profile = work / "profile/user"
                profile.mkdir(parents=True)
                (profile / "registrymodifications.xcu").write_text(
                    '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                    '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                    '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                    '</item></oor:items>', encoding="utf-8",
                )
                proc = isolated_office(work, command, capture_output=True, text=True,
                                       timeout=timeout, check=False)
                calculated = work / "calculated/source.xlsx"
                if proc.returncode != 0 or not calculated.is_file() or calculated.is_symlink():
                    raise ValueError(proc.stderr.strip() or "isolated LibreOffice produced no regular workbook")
                changes, report = _read_formula_caches(calculated, package)
                if changes:
                    staged = work / "publish.xlsx"
                    with ZipFile(staged, "w") as out:
                        for entry in package.infolist():
                            data = changes[entry.filename] if entry.filename in changes else package.read(entry)
                            out.writestr(entry, data)
                    # Do not replace an edit made after this invocation staged its input.
                    if path.is_symlink() or path.read_bytes() != original.read_bytes():
                        raise ValueError("input changed during recalculation")
                    staged.chmod(stat.S_IMODE(path.stat().st_mode))
                    os.replace(staged, path)
    except (OSError, ValueError, BadZipFile, LookupError, OverflowError,
            subprocess.TimeoutExpired, etree.XMLSyntaxError) as error:
        return {"error": f"Workbook was not replaced: {error}"}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("filename")
    parser.add_argument("timeout", type=int, nargs="?", default=30)
    parser.add_argument("--force", action="store_true", help="accepted for compatibility; never bypasses link checks")
    args = parser.parse_args()
    result = recalc(args.filename, args.timeout, args.force)
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if "error" in result else 0)
