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
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from langrisser import imgdat, l12_map
from langrisser.game import add_game_args, game_from_args
from langrisser.l12_classes import patch_labels
from langrisser.l12_uistrings import (SPACE_CODE, code_runs, decode, harvest,
                                      call_graph, enclosing, find_put_character,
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
RECLAIM = "!reclaim:"
FIXED = "!fixed:"
PATCH = "!patch:"
SMALL = "!small:"
STATUS = "!status:"


def clear_standalone_prefixes(exe: bytes, specs: list[dict], selected: list[str]) -> bytes:
    """Keep fixed-size prefix copies safe by replacing their data with NULs."""
    known = {spec["id"]: spec for spec in specs}
    if set(selected) - set(known):
        raise ValueError(f"unknown standalone prompt IDs: {set(selected) - set(known)}")
    out = bytearray(exe)
    for name in selected:
        spec = known[name]
        at = int(spec["offset"], 0)
        expected = bytes.fromhex(spec["expected_hex"])
        if out[at:at + len(expected)] != expected:
            raise ValueError(f"{name}: original prefix signature differs")
        out[at:at + len(expected)] = bytes(len(expected))
    return bytes(out)


def read_pack(path: Path) -> dict[str, str]:
    """Japanese source/directive -> cells separated by `|`."""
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


def directive_source(key: str, prefix: str) -> str | None:
    return key[len(prefix):] if key.startswith(prefix) else None


def translated_value(pack: dict[str, str], source: str) -> str | None:
    """Look up an ordinary or explicitly reclaimable source string."""
    return pack.get(source, pack.get(RECLAIM + source))


def directive_values(pack: dict[str, str], prefix: str) -> dict[str, str]:
    return {source: value for key, value in pack.items()
            if (source := directive_source(key, prefix)) is not None}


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


def _jal_target(word: int, address: int) -> int:
    return ((address + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)


def _zero_immediate(word: int, register: int) -> int | None:
    """Immediate loaded by addiu/ori register,$zero,value, if applicable."""
    if word >> 26 not in (0x09, 0x0D):
        return None
    if ((word >> 21) & 31) or ((word >> 16) & 31) != register:
        return None
    return word & 0xFFFF


def _slti(word: int, target: int, source: int, value: int) -> bool:
    return (word >> 26 == 0x0A and (word >> 16) & 31 == target
            and (word >> 21) & 31 == source and word & 0xFFFF == value)


def _addiu(word: int, target: int, source: int, value: int) -> bool:
    return (word >> 26 == 0x09 and (word >> 16) & 31 == target
            and (word >> 21) & 31 == source and word & 0xFFFF == value)


def _move(word: int, target: int, source: int) -> bool:
    return (word >> 26 == 0 and word & 0x3F == 0x21
            and (word >> 11) & 31 == target
            and {(word >> 21) & 31, (word >> 16) & 31} == {0, source})


def code_label_producers(data: bytes, t_addr: int, t_size: int
                         ) -> dict[str, dict[str, object]]:
    """Find fixed UI labels that are assembled by executable code.

    The two executables place the functions at different addresses. Their
    instruction shapes and source character codes are identical, so those are
    the release signature: every expected producer must be found exactly once.
    """
    words = struct.unpack_from(f"<{t_size // 4}I", data, EXE_HEADER)
    starts, _ = call_graph(data, t_addr, t_size)
    writer = enclosing(starts, find_put_character(data, t_addr, t_size))
    calls = [i for i, word in enumerate(words)
             if word >> 26 == 3
             and _jal_target(word, t_addr + i * 4) == writer]

    # A direct label may load a3 before the call or in its delay slot. Keep the
    # nearest load since the previous tile-writer call.
    immediate: list[tuple[int, int, int]] = []
    previous = -1
    for call in calls:
        found = [(i, _zero_immediate(words[i], 7))
                 for i in range(max(previous + 1, call - 8), call + 2)]
        found = [(i, value) for i, value in found if value is not None]
        if found:
            at, value = found[-1]
            immediate.append((call, at, int(value)))
        previous = call

    def direct_sequence(source: str, codes: tuple[int, ...]) -> dict[str, object]:
        matches = []
        for start in range(len(immediate) - len(codes) + 1):
            part = immediate[start:start + len(codes)]
            if tuple(value for _, _, value in part) != codes:
                continue
            positions = [calls.index(call) for call, _, _ in part]
            if positions != list(range(positions[0], positions[0] + len(codes))):
                continue
            if part[-1][0] - part[0][0] > 24:
                continue
            matches.append(part)
        if len(matches) != 1:
            raise SystemExit(
                f"code-built label {source!r}: expected one direct producer, "
                f"found {len(matches)}")
        return {"mode": "patch", "source_codes": codes,
                "immediate_offsets": tuple(EXE_HEADER + at * 4
                                             for _, at, _ in matches[0])}

    shop = []
    commander = []
    for call in calls:
        if call + 3 >= len(words):
            continue
        has_zero_init = any(_move(words[i], 16, 0)
                            for i in range(max(0, call - 64), call))
        if (has_zero_init and _move(words[call + 1], 7, 16)
                and _addiu(words[call + 2], 16, 16, 1)
                and _slti(words[call + 3], 2, 16, 6)):
            shop.append(call)
        if (has_zero_init and _addiu(words[call + 1], 7, 16, 0x0A)
                and _addiu(words[call + 2], 16, 16, 1)
                and _slti(words[call + 3], 2, 16, 3)):
            commander.append(call)
    if len(shop) != 1:
        raise SystemExit(f"shop heading: expected one producer, found {len(shop)}")
    if len(commander) != 2:
        raise SystemExit(
            f"commander heading: expected two producers, found {len(commander)}")

    return {
        "アイテム装備": {"mode": "fixed", "source_codes": tuple(range(6)),
                         "producer_count": len(shop)},
        "指揮官": {"mode": "fixed", "source_codes": (0x0A, 0x0B, 0x0C),
                "producer_count": len(commander)},
        "決定": direct_sequence("決定", (0xA0, 0x32)),
        "戦果報告": direct_sequence("戦果報告", (0x3C, 0x9B, 0x9C, 0x9D)),
    }


def encode_direct_cell(cell: str, assignment: dict[str, int],
                       charmap: dict[int, str]) -> int:
    """Encode a patched immediate, preferring an existing ASCII glyph."""
    if not cell.strip():
        return SPACE_CODE
    native = {ch: code for code, ch in charmap.items()
              if len(ch) == 1 and ch.isascii()}
    if len(cell) == 1 and cell in native:
        return native[cell]
    return assignment[cell]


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
               strings, data: bytes, t_addr: int,
               extra_values=(), patch_values=(),
               reclaim_codes=frozenset(), reserved_codes=frozenset(),
               fixed_cells=None
               ) -> tuple[dict[str, int], list[str], list[int], list[int]]:
    """Assign a character code to every cell of Russian the pack asks for."""
    wanted: list[str] = []
    values = [translated_value(pack, decode(s.codes, charmap)) for s in strings]
    values += [v for k, v in pack.items() if explicit_record(k)]
    values += list(extra_values)
    for value in values:
        if value is None:
            continue
        for cell in cells_of(value):
            if cell.strip() and cell not in wanted:
                wanted.append(cell)
    # Direct code labels may use native ASCII cells such as O/K. Everything
    # else needs an allocated and redrawn tile-font code.
    native_ascii = {ch for ch in charmap.values()
                    if len(ch) == 1 and ch.isascii()}
    for value in patch_values:
        for cell in cells_of(value):
            if (cell.strip() and not (len(cell) == 1 and cell in native_ascii)
                    and cell not in wanted):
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
                 if translated_value(pack, decode(s.codes, charmap)) is not None}
    for key in pack:
        record = explicit_record(key)
        if record is not None:
            rewritten[t_addr + record[0] - EXE_HEADER] = record[1]
    kept = {c
            for address, codes in code_runs(data, t_addr,
                                            len(data) - EXE_HEADER, max(charmap))
            for c in codes[rewritten.get(address, 0):]}
    kept.update(listed_codes(data))
    kept.update(immediate_codes(data, t_addr, len(data) - EXE_HEADER, charmap))
    # A `!reclaim:` record is stronger than the conservative scans above: its
    # complete producer is replaced by this build. `!patch:` does the same for
    # code-built immediates. Fixed sequential producers are the opposite: the
    # source codes remain live and receive duplicate target glyphs in place.
    kept.difference_update(reclaim_codes)
    kept.update(c for c, ch in charmap.items() if ch.isascii())
    kept.update({0, SPACE_CODE})
    kept.update(reserved_codes)
    blank = [c for c in blank if c not in kept]
    released = [c for c in sorted(charmap) if c not in kept]
    free = blank + released
    fixed_cells = fixed_cells or {}
    if any(code not in reserved_codes or code in (0, SPACE_CODE)
           for code in fixed_cells.values()):
        raise ValueError("reused fixed cells must be reserved non-terminator codes")
    pending = [cell for cell in wanted if cell not in fixed_cells]
    if len(pending) > len(free):
        raise SystemExit(
            f"{len(pending)} cells need a character code; {len(blank)} cells are "
            f"blank and {len(released)} are released by this pack - "
            f"{len(free)} in all. Resolve native-glyph ownership before "
            "reclaiming additional cells; untranslated consumers remain reserved.")
    assignment = {cell: fixed_cells[cell] for cell in wanted if cell in fixed_cells}
    assignment.update(zip(pending, free))
    return assignment, wanted, released, blank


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

    data, t_addr, t_size = load_exe(exe_path)
    producers = code_label_producers(data, t_addr, t_size)
    fixed_values = directive_values(pack, FIXED)
    patch_values = directive_values(pack, PATCH)
    small_values = directive_values(pack, SMALL)
    status_values = directive_values(pack, STATUS)
    expected_directives = set(fixed_values) | set(patch_values)
    unknown = expected_directives - set(producers)
    if unknown:
        raise SystemExit("unknown code-built UI label(s): " + ", ".join(sorted(unknown)))
    for source, producer in producers.items():
        mode = str(producer["mode"])
        values = fixed_values if mode == "fixed" else patch_values
        if source not in values:
            raise SystemExit(f"missing !{mode}: translation for {source}")
        if len(cells_of(values[source])) != len(producer["source_codes"]):
            raise SystemExit(
                f"{source!r} has {len(producer['source_codes'])} code cells, "
                f"the pack gives {len(cells_of(values[source]))}")
    map_src = (Path(args.map_dat) if args.map_dat else
               Path("work", game.code, "extracted", "MAP.DAT"))
    if args.map_dat and not map_src.is_file():
        raise SystemExit(f"MAP.DAT not found: {map_src}")
    map_data = map_src.read_bytes() if map_src.is_file() else None
    map_strings = (l12_map.harvest(map_data, max(charmap), min_length=1)
                   if map_data is not None else [])
    map_values = [translated_value(pack, decode(s.codes, charmap))
                  for s in map_strings]
    reclaim_sources = directive_values(pack, RECLAIM)
    reclaim_codes: set[int] = set()
    for source in reclaim_sources:
        matches = [item for item in strings if decode(item.codes, charmap) == source]
        if len(matches) != 1:
            raise SystemExit(
                f"reclaimable UI source {source!r}: expected one record, "
                f"found {len(matches)}")
        reclaim_codes.update(matches[0].codes)
    for source in patch_values:
        reclaim_codes.update(producers[source]["source_codes"])
    reserved_codes = {
        int(code) for source in fixed_values
        for code in producers[source]["source_codes"]
    }
    reserved_codes.update(
        code for source, value in zip(map_strings, map_values)
        if value is None for code in source.codes)
    fixed_cells: dict[str, int] = {}
    fixed_by_code: dict[int, str] = {}
    for source, value in fixed_values.items():
        for code, cell in zip(producers[source]["source_codes"], cells_of(value)):
            code = int(code)
            if code in fixed_by_code and fixed_by_code[code] != cell:
                raise SystemExit(f"fixed UI glyph {code:#x} has two translations")
            fixed_by_code[code] = cell
            if cell.strip() and code not in (0, SPACE_CODE):
                fixed_cells.setdefault(cell, code)
    map_coverage = [
        {"entry": source.entry, "x": source.x, "y": source.y,
         "codes": list(source.codes), "source": decode(source.codes, charmap),
         "target": value,
         "status": "translated" if value is not None else "preserved"}
        for source, value in zip(map_strings, map_values)
    ]
    try:
        assignment, wanted, released, blank = plan_codes(pack, charmap, strings,
                                                     data, t_addr, map_values,
                                                     patch_values.values(),
                                                     reclaim_codes,
                                                     reserved_codes, fixed_cells)
    except SystemExit as exc:
        if args.report:
            Path(args.report).write_text(json.dumps({
                "game": game.code, "status": "allocation_failed",
                "error": str(exc), "map_coverage": map_coverage,
                "reserved_codes": sorted(reserved_codes),
            }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise
    out = bytearray(data)
    written = 0
    for source in strings:
        value = translated_value(pack, decode(source.codes, charmap))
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
            value = translated_value(pack, decode(source.codes, charmap))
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

    patched_labels = 0
    for source, value in patch_values.items():
        producer = producers[source]
        encoded = [encode_direct_cell(cell, assignment, charmap)
                   for cell in cells_of(value)]
        offsets = tuple(int(item) for item in producer["immediate_offsets"])
        for offset, source_code, target_code in zip(
                offsets, producer["source_codes"], encoded):
            word, = struct.unpack_from("<I", out, offset)
            if _zero_immediate(word, 7) != source_code:
                raise SystemExit(
                    f"{source!r} producer changed at file offset {offset:#x}")
            struct.pack_into("<I", out, offset, (word & 0xFFFF0000) | target_code)
            written_word, = struct.unpack_from("<I", out, offset)
            if _zero_immediate(written_word, 7) != target_code:
                raise SystemExit(f"{source!r} producer failed write-back")
        patched_labels += 1

    img_src = Path(args.img_dat) if args.img_dat else Path(
        "work", game.code, "extracted", "IMG.DAT")
    archive = img_src.read_bytes()
    font = ImageFont.truetype(str(lang.font), size=lang.font_size)
    glyphs = {code: text for text, code in assignment.items()}
    for source, value in fixed_values.items():
        for code, text in zip(producers[source]["source_codes"], cells_of(value)):
            code = int(code)
            if code in glyphs and glyphs[code] != text:
                raise SystemExit(f"fixed UI glyph {code:#x} has two translations")
            glyphs[code] = text
    payloads = {}
    for base, asset in sorted(FONT_ASSETS.items()):
        codes = {code: text for code, text in glyphs.items()
                 if base <= code < base + CODES_PER_ASSET}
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
        patched_exe, class_payloads, class_report = patch_labels(
            bytes(out), archive, release, game.code, lang,
            Path(args.assignments), small_values, status_values)
        out = bytearray(patched_exe)
        overlap = set(payloads) & set(class_payloads)
        if overlap:
            raise SystemExit(
                "class font assets overlap ordinary UI assets: "
                + ", ".join(map(str, sorted(overlap))))
        payloads.update(class_payloads)
    elif status_values:
        raise SystemExit("status labels require --assignments for shared "
                         "small-font allocation")

    rebuilt = imgdat.rebuild_img_within(archive, payloads, len(archive))
    if len(rebuilt) > len(archive):
        raise SystemExit("redrawn font does not fit the archive")
    for asset, payload in payloads.items():
        _, packed_written = imgdat.get_asset(rebuilt, asset)
        if imgdat.lz_decompress(packed_written) != imgdat.lz_decompress(payload):
            raise SystemExit(f"IMG.DAT asset {asset} failed repack round trip")

    if lang.standalone_script_prompts:
        inventory = json.loads((release.root / "l12_plane_consumers.json").read_text())
        out = bytearray(clear_standalone_prefixes(
            bytes(out), inventory["games"][game.code], lang.standalone_script_prompts))
    Path(args.out_exe).write_bytes(bytes(out))
    Path(args.out_img_dat).write_bytes(rebuilt)
    if args.report:
        complete_replacements = [c for c in released if c in reclaim_codes]
        scan_released = [c for c in released if c not in reclaim_codes]
        report = {
            "game": game.code,
            "map_coverage": map_coverage,
            "large_ui": {
                "translated_strings": written,
                "fixed_code_labels": len(fixed_values),
                "patched_code_labels": patched_labels,
                "allocated_characters": len(wanted),
                "reused_fixed_cells": {
                    cell: code for cell, code in assignment.items()
                    if cell in fixed_cells},
                "font_assets": sorted(payloads),
                "translated_map_strings": map_written,
                # The one part of the scheme resting on a scan that cannot be
                # exhaustive, itemised rather than buried: if a screen comes
                # back wrong, its glyph is in `overwritten`.
                "released_codes": {
                    "complete_replacements": [
                        [c, charmap[c]] for c in complete_replacements],
                    "scan_available": [[c, charmap[c]] for c in scan_released],
                    "scan_overwritten": [
                        [c, charmap[c]] for c in scan_released
                        if c in set(assignment.values())],
                    "spare": len(blank) + len(released)
                    - sum(cell not in fixed_cells for cell in wanted),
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
