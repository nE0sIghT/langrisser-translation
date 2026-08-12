#!/usr/bin/env python3
"""Translate EXE and MAP.DAT tile-font UI and redraw the glyphs it needs.

The strings `l12_uistrings` finds are laid out by position: the options screen
is fifteen six-character labels in one run, and a cursor lands on a fixed
character column. So a translation may not change a string's length, and each
cell has to stay where it was. A pack therefore gives the Russian as cells
separated by `|`, one per original character.

Sixteen pixels per cell is too little for a Russian word, so a cell holds up
to two letters, drawn side by side into one tile-font character - the same
pair-glyph trick the glyph plane already uses for the script. Each distinct
pair becomes one new character code, taken from the codes the font leaves
empty and then from the Japanese characters no surviving string still needs.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from langrisser import imgdat, l12_map
from langrisser.game import add_game_args, game_from_args
from langrisser.l12_classes import patch_labels
from langrisser.l12_uistrings import (SPACE_CODE, code_runs, decode, harvest,
                                      immediate_codes, load_exe,
                                      load_ui_charmap, pointer_references)
from langrisser.project import add_language_args, language_from_args
from langrisser.release import add_release_args, release_from_args

# Which IMG.DAT asset holds which block of character codes.
FONT_ASSETS = {0: 37, 64: 38, 128: 63}
CODES_PER_ASSET = 64
CELL = 16
INK, OUTLINE, CLEAR = 1, 3, 0
EXE_HEADER = 0x800


def read_pack(path: Path) -> dict[str, str]:
    """Japanese string -> cells separated by `|`."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    with path.open(encoding="utf-8") as fh:
        for row in csv.reader(fh, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue
            if len(row) != 2:
                raise SystemExit(f"{path}: expected two columns, got {row}")
            out[row[0]] = row[1]
    return out


EXPLICIT = "@"


def explicit_record(key: str) -> tuple[int, int] | None:
    """`@<file offset>:<characters>` - a record no scan for strings can find.

    Character code 0 is `ア`, so a run of labels cannot be null-terminated and
    the engine reads these by fixed length instead. The pre-battle menu is one
    such run: four six-character cells laid end to end.
    """
    if not key.startswith(EXPLICIT):
        return None
    offset, _, length = key[1:].partition(":")
    return int(offset, 0), int(length, 0)


def cells_of(value: str) -> list[str]:
    return [c for c in value.split("|")]


def render_pair(text: str, font: ImageFont.FreeTypeFont) -> Image.Image:
    """One tile-font character holding up to two letters, ink plus outline."""
    mask = Image.new("1", (CELL, CELL), 0)
    draw = ImageDraw.Draw(mask)
    draw.fontmode = "1"
    half = CELL // len(text) if text else CELL
    for i, ch in enumerate(text):
        box = draw.textbbox((0, 0), ch, font=font)
        w, h = box[2] - box[0], box[3] - box[1]
        x = i * half + max(0, (half - w) // 2) - box[0]
        y = (CELL - 1 - h) // 2 - box[1]
        draw.text((x, y), ch, font=font, fill=1)
    glyph = Image.new("P", (CELL, CELL))
    pixels = glyph.load()
    on = mask.load()
    for y in range(CELL):
        for x in range(CELL):
            pixels[x, y] = INK if on[x, y] else CLEAR
    for y in range(CELL):
        for x in range(CELL):
            if pixels[x, y] != CLEAR:
                continue
            if any(0 <= x + dx < CELL and 0 <= y + dy < CELL and on[x + dx, y + dy]
                   for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                                  (-1, -1), (1, -1), (-1, 1), (1, 1))):
                pixels[x, y] = OUTLINE
    return glyph


def write_glyph(pixels: bytearray, width: int, code: int, glyph: Image.Image) -> None:
    """Put a 16x16 character back as the four 8x8 tiles the engine expects."""
    local = code % CODES_PER_ASSET
    gx, gy = (local % 4) * 32, (local // 4) * 8
    src = glyph.load()
    for tile in range(4):
        ox, oy = (tile % 2) * 8, (tile // 2) * 8
        for y in range(8):
            for x in range(8):
                pixels[(gy + y) * width + gx + tile * 8 + x] = src[ox + x, oy + y]


ASCENDING_RUN = 6      # a run this long of rising codes is a table, not text


def listed_codes(data: bytes) -> set[int]:
    """Codes an ascending run in the executable names.

    Those runs are not strings - they climb through the alphabet with
    repeats - and what reads them has not been established, so a code one
    of them names is spent only after every other code is gone.
    """
    out: set[int] = set()
    run: list[int] = []
    for byte in data:
        if run and byte >= run[-1] and byte - run[-1] <= 2 and byte <= 165:
            run.append(byte)
            continue
        if len(run) >= ASCENDING_RUN:
            out.update(run)
        run = [byte] if byte <= 165 else []
    if len(run) >= ASCENDING_RUN:
        out.update(run)
    return out


def plan_codes(pack: dict[str, str], charmap: dict[int, str],
               strings, data: bytes,
               t_addr: int, extra_values=()) -> tuple[dict[str, int], list[str],
                                     list[int], list[int]]:
    """Assign a character code to every cell of Russian the pack asks for."""
    wanted: list[str] = []
    values = [pack.get(decode(s.codes, charmap)) for s in strings]
    values += [v for k, v in pack.items() if explicit_record(k)]
    values += list(extra_values)
    for value in values:
        if value is None:
            continue
        for cell in cells_of(value):
            if cell.strip() and cell not in wanted:
                wanted.append(cell)

    # Blank cells first: nothing can be drawing a blank. Then codes whose
    # every user this pack translates - the glyph stops being needed the
    # moment the last string that named it is Russian, which is why this is
    # done in one pass rather than a string at a time.
    #
    # Code 0 is never handed out. It draws ア, but as a byte it also ends a
    # string this build writes, so a label given it would be cut off there.
    # Latin and digits are never reused either: code that formats a number
    # writes them and no scan for strings sees that.
    #
    # Neither are the codes an ascending run in the executable names. Spending
    # those was tried and the screens that read them - the commander list, the
    # shop's heading, the load menu - came back in Japanese or in fragments,
    # so whatever reads those runs is live and they are off limits.
    #
    # What a code may be released against is not the harvest at all. The
    # harvest is what the build *writes*, and it is bounded the way the engine
    # reads: to a terminator. Freeing a code is the opposite question — has
    # anything anywhere named it — and there a terminator proves nothing,
    # because code 0 is `ア` and a label containing it looks like it ends
    # there. `l12_uistrings.code_runs` reads for that question instead, past a
    # single NUL and keeping what it has when a run turns into something else.
    #
    # And what stops needing a glyph is not a run whose text the pack happens
    # to carry — it is the bytes this build actually overwrites. A run is
    # therefore excused only for as far as it is rewritten, by address and
    # length, and whatever the run holds past that still counts.
    highest = max(FONT_ASSETS) + CODES_PER_ASSET
    blank = [c for c in range(1, highest) if c not in charmap and c != SPACE_CODE]
    rewritten = {s.address: s.length for s in strings
                 if pack.get(decode(s.codes, charmap)) is not None}
    for key in pack:
        record = explicit_record(key)
        if record is not None:
            rewritten[t_addr + record[0] - EXE_HEADER] = record[1]
    kept = {c
            for address, codes in code_runs(data, t_addr,
                                            len(data) - EXE_HEADER, max(charmap))
            for c in codes[rewritten.get(address, 0):]}
    kept.update(c for c, ch in charmap.items() if ch.isascii())
    kept.update({0, SPACE_CODE})
    kept.update(listed_codes(data))
    kept.update(immediate_codes(data, t_addr, len(data) - EXE_HEADER, charmap))
    released = [c for c in sorted(charmap) if c not in kept]
    free = blank + released
    if len(wanted) > len(free):
        raise SystemExit(
            f"{len(wanted)} cells need a character code; {len(blank)} cells are "
            f"blank and {len(released)} are released by this pack - "
            f"{len(free)} in all. Shorten or drop strings in ui_strings.tsv")
    return {cell: free[i] for i, cell in enumerate(wanted)}, wanted, released, blank


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_language_args(ap)
    add_game_args(ap, default="l1")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--exe", required=True)
    ap.add_argument("--img-dat", default=None)
    ap.add_argument("--map-dat", default=None)
    ap.add_argument("--out-exe", required=True)
    ap.add_argument("--out-img-dat", required=True)
    ap.add_argument("--out-map-dat", default=None)
    ap.add_argument("--report", default=None)
    ap.add_argument("--assignments", default=None,
                    help="Slot table this build drew with. Class names are "
                         "translated only when it is given, because their "
                         "encoding points at plane slots.")
    args = ap.parse_args()

    game = game_from_args(args)
    lang = language_from_args(args)
    release = release_from_args(args, platform="ps1")
    charmap = load_ui_charmap()
    pack = read_pack(lang.root / "ui_strings.tsv")
    exe_path = Path(args.exe)
    strings = harvest(exe_path)
    if not pack:
        print(f"{game.code}: no UI strings translated")
        pack = {}

    data, t_addr, _ = load_exe(exe_path)
    map_src = (Path(args.map_dat) if args.map_dat else
               Path("work", game.code, "extracted", "MAP.DAT"))
    if args.map_dat and not map_src.is_file():
        raise SystemExit(f"MAP.DAT not found: {map_src}")
    map_data = map_src.read_bytes() if map_src.is_file() else None
    map_strings = (l12_map.harvest(map_data, max(charmap))
                   if map_data is not None else [])
    map_values = [pack.get(decode(s.codes, charmap)) for s in map_strings]
    assignment, wanted, released, blank = plan_codes(pack, charmap, strings,
                                                     data, t_addr, map_values)
    out = bytearray(data)
    written = 0
    for source in strings:
        value = pack.get(decode(source.codes, charmap))
        if value is None:
            continue
        cells = cells_of(value)
        if len(cells) != source.length:
            raise SystemExit(
                f"{decode(source.codes, charmap)!r} has {source.length} cells, "
                f"the pack gives {len(cells)}")
        encoded = bytes(SPACE_CODE if not c.strip() else assignment[c] for c in cells)
        out[source.file_offset:source.file_offset + len(encoded)] = encoded
        written += 1

    map_written = 0
    if map_data is not None:
        replacements = {}
        for source in map_strings:
            value = pack.get(decode(source.codes, charmap))
            if value is None:
                continue
            cells = cells_of(value)
            if len(cells) != len(source.codes):
                raise SystemExit(
                    f"MAP.DAT {decode(source.codes, charmap)!r} has "
                    f"{len(source.codes)} cells, the pack gives {len(cells)}")
            replacements[source] = tuple(
                SPACE_CODE if not cell.strip() else assignment[cell]
                for cell in cells)
        rebuilt_map = l12_map.replace_strings(map_data, replacements)
        map_written = len(replacements)
        if args.out_map_dat:
            Path(args.out_map_dat).write_bytes(rebuilt_map)
        elif replacements:
            raise SystemExit("MAP.DAT translations require --out-map-dat")
    # A record given by offset is not bounded by anything the scan can see, so
    # the one thing that can be checked is whether it swallows the datum next
    # to it: a byte some other `lui`/`addiu` pair names belongs to that code,
    # not to this label. That is how the unit card lost the `L` of `LV`.
    named = pointer_references(data, t_addr, len(data) - EXE_HEADER)
    for key, value in pack.items():
        record = explicit_record(key)
        if record is None:
            continue
        offset, length = record
        cells = cells_of(value)
        if len(cells) != length:
            raise SystemExit(f"{key} holds {length} characters, "
                             f"the pack gives {len(cells)}")
        inside = [a for a in range(t_addr + offset - EXE_HEADER + 1,
                                   t_addr + offset - EXE_HEADER + length)
                  if a in named]
        if inside:
            raise SystemExit(
                f"{key} covers {', '.join(f'{a:#x}' for a in inside)}, which "
                f"other code points at; shorten the record")
        out[offset:offset + length] = bytes(
            SPACE_CODE if not c.strip() else assignment[c] for c in cells)
        written += 1

    img_src = Path(args.img_dat) if args.img_dat else Path(
        "work", game.code, "extracted", "IMG.DAT")
    archive = img_src.read_bytes()
    font = ImageFont.truetype(str(lang.font), size=lang.font_size)
    payloads = {}
    for base, asset in sorted(FONT_ASSETS.items()):
        codes = {c: t for t, c in assignment.items()
                 if base <= c < base + CODES_PER_ASSET}
        if not codes:
            continue
        _, packed = imgdat.get_asset(archive, asset)
        expanded = imgdat.lz_decompress(packed)
        width, height, _, _ = imgdat.lz_bitmap(expanded)
        image = imgdat.lz_bitmap_image(expanded)
        pixels = bytearray(image.tobytes())
        for code, text in codes.items():
            write_glyph(pixels, width, code, render_pair(text, font))
        image.frombytes(bytes(pixels))
        payloads[asset] = imgdat.lz_compress(
            imgdat.lz_replace_pixels(expanded, imgdat.lz_bitmap_pixels(
                image, width, height)))
    # Class names use both the plane and the small font, depending on screen.
    # Plan classes and character names together, then merge the small-font
    # payload into this archive's one and only repack.
    class_report = {"translated": False, "reason": "no --assignments given"}
    if args.assignments:
        patched_exe, small_payload, class_report = patch_labels(
            bytes(out), archive, release, game.code, lang,
            Path(args.assignments))
        out = bytearray(patched_exe)
        payloads[int(class_report["small_font_asset"])] = small_payload

    rebuilt = imgdat.rebuild_img_within(archive, payloads, len(archive))
    if len(rebuilt) > len(archive):
        raise SystemExit("redrawn font does not fit the archive")
    for asset, payload in payloads.items():
        _, packed_written = imgdat.get_asset(rebuilt, asset)
        if imgdat.lz_decompress(packed_written) != imgdat.lz_decompress(payload):
            raise SystemExit(f"IMG.DAT asset {asset} failed repack round trip")

    Path(args.out_exe).write_bytes(bytes(out))
    Path(args.out_img_dat).write_bytes(rebuilt)
    if args.report:
        report = {
            "game": game.code,
            "large_ui": {
                "translated_strings": written,
                "allocated_characters": len(wanted),
                "font_assets": sorted(payloads),
                "translated_map_strings": map_written,
                # The one part of the scheme resting on a scan that cannot be
                # exhaustive, itemised rather than buried: if a screen comes
                # back wrong, its glyph is in `overwritten`.
                "released_codes": {
                    "available": [[c, charmap[c]] for c in released],
                    "overwritten": [[c, charmap[c]] for c in released
                                    if c in set(assignment.values())],
                    "spare": len(blank) + len(released) - len(wanted),
                },
            },
            "classes": class_report,
        }
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    print(f"{game.code}: {written} EXE UI strings, {map_written} MAP strings, "
          f"{len(wanted)} new characters in {len(payloads)} font assets")


if __name__ == "__main__":
    main()
