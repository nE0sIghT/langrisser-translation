"""Validate known assembled messages in the built L1/L2 resources.

This covers button prompts and level-notification rows, not arbitrary dynamic
messages. Unknown controls fail instead of receiving a guessed cell width.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from langrisser.engine import load_engine
from langrisser.game import add_game_args, game_from_args
from langrisser.l12_phrases import expand_references
from langrisser.l12_scen import (Writer, load_assignments, merged_plane,
                                 read_chunks, script_tokens, string_slots)
from langrisser.l12_sceninsert import read_pack
from langrisser.project import add_language_args, language_from_args
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import load_charmap_csv


def static_cells(stream: bytes) -> tuple[int, list[int]]:
    """Count actual glyph tiles and blank controls; reject dynamic/layout controls."""
    cells, slots = 0, []
    for name, arg in script_tokens(stream):
        if name == "blank":
            cells += 1
        elif name == "glyph":
            slots.append(arg)
            cells += 1
        else:
            raise ValueError(f"prompt has unsupported {name} control")
    return cells, slots


def check_code_signatures(signatures: list[dict], *images: bytes) -> None:
    for signature in signatures:
        at = int(signature["offset"], 0)
        expected = bytes.fromhex(signature["expected_hex"])
        if any(data[at:at + len(expected)] != expected for data in images):
            raise ValueError(f"consumer signature differs at {at:#x}")


def expanded_record(chunk, part: int, record: int) -> bytes:
    records = chunk.part(part)
    if not 0 <= record < len(records):
        raise ValueError(f"chunk {chunk.index}: missing record {part}/{record}")
    table = chunk.part(chunk.phrase_part)
    return expand_references(records[record], table, set(range(1, len(table) + 1)))


def validate_level_rows(spec: dict, chunks, original_chunks) -> dict:
    """Bound rows without assuming which character supplies the name macro.

    All records in the selected name table are checked, a superset of the
    producer's selections. Fragments are tiled separately by the inserter;
    concatenate their bytes, never re-encode their joined Unicode text.
    """
    checked, absent = [], []
    maxima = {"name": 0, "level": 0, "stat": 0}
    total_names = 0
    sources = {chunk.index: chunk for chunk in original_chunks}
    if set(sources) != {chunk.index for chunk in chunks}:
        raise ValueError("SCEN chunk identities changed")
    for chunk in chunks:
        source = sources[chunk.index]
        if not source.part(spec["part"]) or not source.part(spec["name_part"]):
            absent.append(chunk.index)
            continue
        def expanded(record):
            return expanded_record(chunk, spec["part"], record)
        if expanded(spec["name_record"]) != b"\x02":
            raise ValueError(f"chunk {chunk.index}: level name is not the sole pair control")
        rows = [("level", expanded(spec["level_record"]))]
        names = chunk.part(spec["name_part"])
        if len(names) < 3 or len(names) != len(source.part(spec["name_part"])):
            raise ValueError(f"chunk {chunk.index}: level name table size changed")
        for index in range(len(names)):
            rows.append(("name", expanded_record(chunk, spec["name_part"], index)))
        total_names += len(names)
        for label in spec["stat_records"]:
            for delta in spec["delta_records"]:
                rows.append(("stat", expanded(label) + expanded(delta)))
        for role, stream in rows:
            cells, _slots = static_cells(stream)
            if cells > spec["width_cells"]:
                raise ValueError(f"chunk {chunk.index}: level {role} row uses "
                                 f"{cells}/{spec['width_cells']} cells")
            maxima[role] = max(maxima[role], cells)
        checked.append(chunk.index)
    if not checked:
        raise ValueError("no level-notification rows checked")
    return {"id": "level_notification_rows", "checked_chunks": checked,
            "source_record_absent": absent, "name_records_checked": total_names,
            "max_cells": maxima,
            "scope": "row widths only; assembly buffer and pagination are separate contracts"}


def validate_learned_skills(spec: dict, class_data: bytes, chunks) -> dict:
    """Measure the independently encoded fragments concatenated by the caller."""
    size = spec["class_record_bytes"]
    offset, count = spec["skill_offset"], spec["skill_count"]
    if not class_data or len(class_data) % size or offset + count > size:
        raise ValueError("CLASS.DAT does not match the learned-skill record layout")
    ids = sorted({value for start in range(0, len(class_data), size)
                  for value in class_data[start + offset:start + offset + count]
                  if value != 0xFF})
    checked, absent, maximum = [], [], 0
    for chunk in chunks:
        part = chunk.part(spec["part"])
        if not part:
            absent.append(chunk.index)
            continue
        def expanded(record):
            return expanded_record(chunk, spec["part"], record)
        suffix = expanded(spec["suffix_record"])
        for skill in ids:
            stream = expanded(spec["first_skill_record"] + skill) + suffix
            cells, _slots = static_cells(stream)
            if cells > spec["width_cells"]:
                raise ValueError(f"chunk {chunk.index}: learned skill {skill} uses "
                                 f"{cells}/{spec['width_cells']} cells")
            maximum = max(maximum, cells)
        checked.append(chunk.index)
    if not ids or not checked:
        raise ValueError("no learned-skill rows checked")
    return {"id": "learned_skill_rows", "class_records": len(class_data) // size,
            "skill_ids": ids, "checked_chunks": checked,
            "source_record_absent": absent, "max_cells": maximum}


def validate_prompt(spec: dict, original_exe: bytes, exe: bytes,
                    original_font: bytes, font: bytes, glyph_bytes: int,
                    original_chunks, chunks, writer: Writer, suffix: str,
                    standalone: bool = False) -> dict:
    offset = int(spec["offset"], 0)
    prefix = bytes.fromhex(spec["expected_hex"])
    if not prefix.endswith(b"\0"):
        raise ValueError("prompt prefix lacks its terminating NUL")
    for label, data, expected in (("original", original_exe, prefix),
                                  ("built", exe, bytes(len(prefix)) if standalone else prefix)):
        if data[offset:offset + len(prefix)] != expected:
            raise ValueError(f"{label} EXE prompt prefix differs from inventory")
    composition = spec["composition"]
    check_code_signatures(composition["code_signatures"], original_exe, exe)
    if len(original_font) != len(font):
        raise ValueError("FONT size changed")
    for slot in spec["slots"]:
        at = slot * glyph_bytes
        if at + glyph_bytes > len(font):
            raise ValueError(f"prompt slot {slot} is outside FONT")
        if font[at:at + glyph_bytes] != original_font[at:at + glyph_bytes]:
            raise ValueError(f"preserved prompt glyph {slot} was overwritten")
    if list(string_slots(prefix[:-1])) != spec["slots"]:
        raise ValueError("prompt slot inventory differs from encoded prefix")

    part, record = composition["part"], composition["record"]
    source_suffix = bytes.fromhex(composition["source_hex"])
    expected_suffix = writer.encode(suffix)
    checked, absent, widths = [], [], set()
    built = {chunk.index: chunk for chunk in chunks}
    if set(built) != {chunk.index for chunk in original_chunks}:
        raise ValueError("SCEN chunk identities changed")
    for source in original_chunks:
        if part >= len(source.parts) or record >= len(source.parts[part]):
            absent.append(source.index)
            continue
        if source.parts[part][record] != source_suffix:
            raise ValueError(f"chunk {source.index}: unmodelled prompt source variant")
        chunk = built[source.index]
        # Without a proven allocation bound, do not exceed the source message's
        # actual byte footprint in the global assembly buffer (including NUL).
        stored_size = (0 if standalone else len(prefix) - 1) + len(chunk.parts[part][record]) + 1
        if stored_size > len(prefix) + len(source_suffix):
            raise ValueError(f"chunk {source.index}: prompt exceeds original buffer footprint")
        table = chunk.part(chunk.phrase_part)
        expanded = expand_references(chunk.parts[part][record], table,
                                     set(range(1, len(table) + 1)))
        if expanded != expected_suffix:
            raise ValueError(f"chunk {source.index}: built prompt suffix differs from pack")
        stream = (b"" if standalone else prefix[:-1]) + expanded
        cells, slots = static_cells(stream)
        if standalone and any(slots.count(slot) != 1 for slot in composition["icon_slots"]):
            raise ValueError(f"chunk {source.index}: standalone prompt must retain both icons once")
        if any(slot * glyph_bytes + glyph_bytes > len(font) for slot in slots):
            raise ValueError(f"chunk {source.index}: prompt addresses outside FONT")
        if cells > composition["width_cells"]:
            raise ValueError(f"chunk {source.index}: assembled prompt is {cells} "
                             f"cells; window is {composition['width_cells']}")
        checked.append(source.index)
        widths.add(cells)
    if not checked:
        raise ValueError("no prompt suffixes checked")
    return {"id": spec["id"], "checked_chunks": checked,
            "source_record_absent": absent, "widths": sorted(widths)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    add_language_args(ap)
    add_game_args(ap, default="l1")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--exe", required=True)
    ap.add_argument("--scen", required=True)
    ap.add_argument("--font-dat", required=True)
    ap.add_argument("--assignments", required=True)
    ap.add_argument("--translation-root")
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    game, release = game_from_args(args), release_from_args(args, platform="ps1")
    lang = language_from_args(args)
    root = Path(args.translation_root) if args.translation_root else lang.script_dir
    shared = read_pack(root / "shared.txt")
    writer = Writer(merged_plane(load_charmap_csv(game.font_map),
                                load_assignments(Path(args.assignments))),
                    fullwidth_units=set(lang.fullwidth_units))
    inventory = json.loads((release.root / "l12_plane_consumers.json").read_text())
    source = Path("work") / game.code / "extracted"
    reports = []
    for spec in inventory["games"][game.code]:
        if "composition" not in spec:
            raise ValueError(f"missing composite contract: {spec['id']}")
        comp = spec["composition"]
        reports.append(validate_prompt(
            spec, (source / spec["file"]).read_bytes(), Path(args.exe).read_bytes(),
            (source / "FONT.DAT").read_bytes(), Path(args.font_dat).read_bytes(),
            load_engine(game.engine).glyph.bytes_per_glyph,
            read_chunks((source / "SCEN.DAT").read_bytes()),
            read_chunks(Path(args.scen).read_bytes()), writer,
            shared[(comp["part"], comp["record"])],
            standalone=spec["id"] in lang.standalone_script_prompts))
    layout = json.loads(release.l12_exe_layout.read_text())["games"][game.code]
    learned = layout["learned_skill_message"]
    check_code_signatures(learned["code_signatures"],
                          (source / (Path(release.game_root(game.code)).name + ".EXE")).read_bytes(),
                          Path(args.exe).read_bytes())
    reports.append(validate_learned_skills(learned, (source / "CLASS.DAT").read_bytes(),
                                         read_chunks(Path(args.scen).read_bytes())))
    level = layout["level_notification"]
    check_code_signatures(level["code_signatures"],
                          (source / (Path(release.game_root(game.code)).name + ".EXE")).read_bytes(),
                          Path(args.exe).read_bytes())
    reports.append(validate_level_rows(level, read_chunks(Path(args.scen).read_bytes()),
                                       read_chunks((source / "SCEN.DAT").read_bytes())))
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"game": game.code, "composites": reports,
                                 "inventory_complete": inventory["inventory_complete"]},
                                indent=2) + "\n")
    print(f"{game.code}: {len(reports)} inventoried composite(s) OK; "
          "not a complete consumer audit")


if __name__ == "__main__":
    main()
