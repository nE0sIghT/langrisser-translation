"""Validate inventoried EXE-prefix/SCEN composites in the built L1/L2 files.

This covers static button prompts, not arbitrary dynamic messages. A new
control or source variant fails instead of receiving a guessed cell width.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from langrisser.engine import load_engine
from langrisser.game import add_game_args, game_from_args
from langrisser.l12_font_slots import string_slots
from langrisser.l12_phrases import expand_references
from langrisser.l12_scen import (Writer, load_assignments, merged_plane,
                                 read_chunks)
from langrisser.l12_sceninsert import read_pack
from langrisser.project import add_language_args, language_from_args
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import load_charmap_csv


def validate_prompt(spec: dict, original_exe: bytes, exe: bytes,
                    original_font: bytes, font: bytes, glyph_bytes: int,
                    original_chunks, chunks, writer: Writer, suffix: str) -> dict:
    offset = int(spec["offset"], 0)
    prefix = bytes.fromhex(spec["expected_hex"])
    if not prefix.endswith(b"\0"):
        raise ValueError("prompt prefix lacks its terminating NUL")
    for label, data in (("original", original_exe), ("built", exe)):
        if data[offset:offset + len(prefix)] != prefix:
            raise ValueError(f"{label} EXE prompt prefix differs from inventory")
    composition = spec["composition"]
    for signature in composition["code_signatures"]:
        at = int(signature["offset"], 0)
        expected = bytes.fromhex(signature["expected_hex"])
        for data in (original_exe, exe):
            if data[at:at + len(expected)] != expected:
                raise ValueError(f"prompt consumer signature differs at {at:#x}")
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
        table = chunk.part(chunk.phrase_part)
        expanded = expand_references(chunk.parts[part][record], table,
                                     set(range(1, len(table) + 1)))
        if expanded != expected_suffix:
            raise ValueError(f"chunk {source.index}: built prompt suffix differs from pack")
        stream = prefix[:-1] + expanded
        slots = list(string_slots(stream))
        if b"".join(writer.slot_bytes(slot) for slot in slots) != stream:
            raise ValueError(f"chunk {source.index}: prompt has unsupported controls")
        if any(slot * glyph_bytes + glyph_bytes > len(font) for slot in slots):
            raise ValueError(f"chunk {source.index}: prompt addresses outside FONT")
        if len(slots) > composition["width_cells"]:
            raise ValueError(f"chunk {source.index}: assembled prompt is {len(slots)} "
                             f"cells; window is {composition['width_cells']}")
        checked.append(source.index)
        widths.add(len(slots))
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
            shared[(comp["part"], comp["record"])]))
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"game": game.code, "composites": reports,
                                 "inventory_complete": inventory["inventory_complete"]},
                                indent=2) + "\n")
    print(f"{game.code}: {len(reports)} inventoried composite(s) OK; "
          "not a complete consumer audit")


if __name__ == "__main__":
    main()
