#!/usr/bin/env python3
"""Read, pack and re-point the L1/L2 executable class pool.

A 255-entry pointer table in each executable holds NUL-terminated JIS X 0201
strings. This module owns the pool itself — the release layout, the pointers,
the string regions and the packing — and nothing about how the strings are
drawn, because they are drawn more than one way.

`l12_class_plane` owns the renderer the unit card uses: the pool byte goes
through the converter and lands on the 12x12 `FONT.DAT` plane, not on the 8x8
font in IMG.DAT asset 0.

The class pool is also consumed by three 8x8-font decoders. Those decoders are
shared with the executable's character-name pool, so both pools are planned and
repacked atomically here. Their default arithmetic is replaced by a lookup in a
release-specific code cave; unassigned inputs retain the original result.
"""
from __future__ import annotations

import csv
import json
import struct
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from langrisser import imgdat
from langrisser.project import LanguagePack
from langrisser.release import ReleasePack

EXE_HEADER = 0x800
MAX_CLASS_CELLS = 12
CLASS_FIELD_CELLS = 10
NAME_FIELD_CELLS = 9
EXPECTED_DEFAULT_A0 = 0x2484FFCB  # addiu a0, a0, -0x35
EXPECTED_DEFAULT_A3 = 0x24E7FFCB  # addiu a3, a3, -0x35
EXPECTED_MOVE_A1_S0 = 0x02002821
EXPECTED_A0_DELAY = 0x308400FF     # andi a0, a0, 0xff
EXPECTED_A3_DELAY = 0x26460001     # addiu a2, s2, 1

# These are native Latin capitals in the original asset #0. Cyrillic uses the
# exact same shapes, so the existing pixels are reused rather than redrawn.
VISUAL_ALIAS_SLOTS = {
    "А": 0x9D, "Е": 0x9C, "М": 0x05, "Н": 0x08, "О": 0x9F,
    "Р": 0x06, "С": 0x9B, "Т": 0x8A, "Х": 0x8E,
}
VISUAL_ALIAS_MASKS = {
    "А": 0x0066667E6666663C, "Е": 0x007F46061E06467F,
    "М": 0x0063636B7F7F7763, "Н": 0x006363637F636363,
    "О": 0x003C66666666663C, "Р": 0x000F06063E66663F,
    "С": 0x003C66060606663C, "Т": 0x0018181818185A7E,
    "Х": 0x0063773E1C3E7763,
}
EXPECTED_BLANK_SLOTS = frozenset(
    (0x00, 0x0B, 0x0C, 0x1E, 0x40, *range(0xAE, 0x100)))


def _integer(value: object) -> int:
    return int(str(value), 0)


@dataclass(frozen=True)
class ClassLayout:
    pointer_table: int
    pointer_count: int
    string_regions: tuple[tuple[int, int], ...]
    small_font_asset: int
    converter: int
    table_live: tuple[tuple[int, int], ...]
    name_pointer_table: int
    name_pointer_count: int
    name_string_regions: tuple[tuple[int, int], ...]
    decoder_hooks: tuple[tuple[int, int, int, int], ...]
    decoder_calls: tuple[tuple[int, tuple[int, ...]], ...]
    small_intercepted: frozenset[int]
    preserved_pointer_tables: tuple[int, ...]
    code_cave: tuple[int, int]


def load_layout(release: ReleasePack, game: str) -> ClassLayout:
    path = release.l12_exe_layout
    if path is None or not path.is_file():
        raise SystemExit(f"release {release.code} has no L1/L2 EXE layout")
    root = json.loads(path.read_text(encoding="utf-8"))
    try:
        raw = root["games"][game]
    except KeyError as exc:
        raise SystemExit(f"{path}: no executable layout for {game}") from exc
    return ClassLayout(
        pointer_table=_integer(raw["class_pointer_table"]),
        pointer_count=int(raw["class_pointer_count"]),
        string_regions=tuple(
            (_integer(start), _integer(end))
            for start, end in raw["class_string_regions"]
        ),
        small_font_asset=int(raw["small_font_asset"]),
        converter=_integer(raw["class_converter"]),
        table_live=tuple(
            (_integer(start), _integer(end))
            for start, end in raw["class_converter_live"]
        ),
        name_pointer_table=_integer(raw["name_pointer_table"]),
        name_pointer_count=int(raw["name_pointer_count"]),
        name_string_regions=tuple(
            (_integer(start), _integer(end))
            for start, end in raw["name_string_regions"]
        ),
        decoder_hooks=tuple(
            (_integer(item["entry"]), _integer(item["site"]),
             _integer(item["resume"]), int(item["register"]))
            for item in raw["small_font_decoder_hooks"]
        ),
        decoder_calls=tuple(
            (_integer(entry), tuple(_integer(site) for site in sites))
            for entry, sites in raw["small_font_decoder_calls"]
        ),
        small_intercepted=frozenset(
            _integer(value) for value in raw["small_font_intercepted_sources"]),
        preserved_pointer_tables=tuple(
            _integer(value) for value in raw["small_font_preserved_pointer_tables"]),
        code_cave=tuple(map(_integer, raw["small_font_code_cave"])),
    )


def _read_names(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as fh:
        return {
            unicodedata.normalize("NFKC", row["jp"]): row["text"]
            for row in csv.DictReader(fh)
            if row.get("jp") and row.get("text")
        }


def _read_overrides(path: Path) -> dict[str, str]:
    return _read_display_overrides(path, MAX_CLASS_CELLS, "class name")


def _read_display_overrides(path: Path, maximum: int,
                            label: str) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) != 2:
                raise SystemExit(f"{path}:{line_no}: expected JP<TAB>translation")
            jp, target = fields
            if not target or len(target) > maximum:
                raise SystemExit(
                    f"{path}:{line_no}: {label} must occupy 1..{maximum} "
                    f"cells, got {target!r}")
            result[unicodedata.normalize("NFKC", jp)] = target
    return result


def _file_offset(address: int, text_address: int) -> int:
    return address - text_address + EXE_HEADER


def _source_strings(data: bytes, text_address: int, layout: ClassLayout
                    ) -> tuple[list[str], list[int]]:
    table_end = layout.pointer_table + layout.pointer_count * 4
    if table_end > len(data):
        raise SystemExit("class pointer table extends past the executable")
    pointers = list(struct.unpack_from(
        f"<{layout.pointer_count}I", data, layout.pointer_table))
    result: list[str] = []
    for index, address in enumerate(pointers):
        offset = _file_offset(address, text_address)
        if not any(start <= offset < end for start, end in layout.string_regions):
            raise SystemExit(
                f"class pointer {index} targets {offset:#x}, outside recorded regions")
        try:
            end = data.index(0, offset, max(region_end for _, region_end
                                             in layout.string_regions))
        except ValueError as exc:
            raise SystemExit(f"unterminated class string at {offset:#x}") from exc
        try:
            source = data[offset:end].decode("shift_jis")
        except UnicodeDecodeError as exc:
            raise SystemExit(f"invalid class JIS string at {offset:#x}") from exc
        result.append(unicodedata.normalize("NFKC", source))
    return result, pointers


def _pointer_strings(data: bytes, text_address: int, pointer_table: int,
                     pointer_count: int,
                     regions: tuple[tuple[int, int], ...], label: str
                     ) -> tuple[list[str], list[int]]:
    table_end = pointer_table + pointer_count * 4
    if table_end > len(data):
        raise SystemExit(f"{label} pointer table extends past the executable")
    pointers = list(struct.unpack_from(
        f"<{pointer_count}I", data, pointer_table))
    result: list[str] = []
    for index, address in enumerate(pointers):
        offset = _file_offset(address, text_address)
        region = next(((start, end) for start, end in regions
                       if start <= offset < end), None)
        if region is None:
            raise SystemExit(
                f"{label} pointer {index} targets {offset:#x}, outside "
                "recorded regions")
        try:
            end = data.index(0, offset, region[1])
        except ValueError as exc:
            raise SystemExit(
                f"unterminated {label} string at {offset:#x}") from exc
        try:
            source = data[offset:end].decode("shift_jis")
        except UnicodeDecodeError as exc:
            raise SystemExit(
                f"invalid {label} JIS string at {offset:#x}") from exc
        result.append(unicodedata.normalize("NFKC", source))
    return result, pointers


def _name_source_strings(data: bytes, text_address: int, layout: ClassLayout
                         ) -> tuple[list[str], list[int]]:
    return _pointer_strings(
        data, text_address, layout.name_pointer_table,
        layout.name_pointer_count, layout.name_string_regions,
        "character-name")


def _target_strings(source: list[str], lang: LanguagePack) -> list[str]:
    names = _read_names(lang.names)
    overrides = _read_overrides(lang.class_names)
    targets: list[str] = []
    missing: set[str] = set()
    for jp in source:
        if not jp.strip():
            targets.append("")
            continue
        target = overrides.get(jp, names.get(jp))
        if target is None:
            missing.add(jp)
            targets.append("")
            continue
        if len(target) > MAX_CLASS_CELLS:
            raise SystemExit(
                f"class {jp!r} resolves to {target!r} ({len(target)} cells); "
                f"add a <= {MAX_CLASS_CELLS}-cell entry to {lang.class_names}")
        targets.append(target)
    if missing:
        raise SystemExit("untranslated executable classes: " + ", ".join(sorted(missing)))
    return targets


def _target_name_strings(source: list[str], lang: LanguagePack) -> list[str]:
    names = _read_names(lang.names)
    overrides = _read_display_overrides(
        lang.exe_names, NAME_FIELD_CELLS * 2, "EXE display name")
    targets: list[str] = []
    missing: set[str] = set()
    for jp in source:
        if not jp.strip():
            targets.append("")
            continue
        target = overrides.get(jp, names.get(jp))
        if target is None:
            missing.add(jp)
            targets.append("")
        else:
            targets.append(target)
    if missing:
        raise SystemExit(
            "untranslated executable character names: "
            + ", ".join(sorted(missing)))
    return targets


def _pack_encoded(out: bytearray, encoded: dict[str, bytes],
                  text_address: int, layout: ClassLayout,
                  regions: tuple[tuple[int, int], ...] | None = None,
                  label: str = "class") -> dict[str, int]:
    """Lay already-encoded strings into the pool's regions, longest first."""
    regions = regions or layout.string_regions
    remaining = [end - start for start, end in regions]
    cursors = [start for start, _ in regions]
    locations: dict[str, int] = {}
    for text, payload in sorted(encoded.items(),
                                key=lambda item: (-len(item[1]), item[0])):
        choices = [i for i, free in enumerate(remaining) if len(payload) <= free]
        if not choices:
            needed = sum(len(value) for value in encoded.values())
            capacity = sum(end - start for start, end in regions)
            raise SystemExit(
                f"translated {label} pool does not fit: {needed} bytes in "
                f"{capacity} bytes across fixed regions")
        region = min(choices, key=lambda i: remaining[i] - len(payload))
        offset = cursors[region]
        out[offset:offset + len(payload)] = payload
        cursors[region] += len(payload)
        remaining[region] -= len(payload)
        locations[text] = text_address + offset - EXE_HEADER
    for cursor, (_, end) in zip(cursors, regions):
        out[cursor:end] = bytes(end - cursor)
    return locations


def _single_glyph(ch: str, font: ImageFont.FreeTypeFont) -> Image.Image:
    glyph = Image.new("P", (8, 8), 0)
    if ch == " ":
        return glyph
    mask = Image.new("L", (8, 8), 255)
    draw = ImageDraw.Draw(mask)
    bbox = draw.textbbox((0, 0), ch, font=font)
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((8 - width) // 2 - bbox[0], 8 - height - bbox[1]),
              ch, font=font, fill=0)
    mask = mask.point(lambda value: 255 if value < 140 else 0)
    glyph.paste(1, mask=mask)
    return glyph


def _small_glyph(token: str, font: ImageFont.FreeTypeFont) -> Image.Image:
    """Render one or two target letters into a native 8x8 small-font cell."""
    if len(token) == 1:
        return _single_glyph(token, font)
    if len(token) != 2:
        raise ValueError(f"unsupported small-font token {token!r}")
    glyph = Image.new("P", (8, 8), 0)
    for index, ch in enumerate(token):
        source = _single_glyph(ch, font)
        bbox = source.getbbox()
        if bbox is None:
            continue
        strip = source.crop(bbox)
        width = min(4, strip.width)
        if strip.width != width:
            strip = strip.resize((width, strip.height), Image.Resampling.NEAREST)
        glyph.paste(strip, (index * 4 + (4 - width) // 2, bbox[1]))
    return glyph


def _cell_options(text: str, limit: int) -> list[tuple[str, ...]]:
    """Every split with exactly enough non-overlapping pairs to fit."""
    pairs = max(0, len(text) - limit)
    if pairs > len(text) // 2:
        return []
    starts: list[tuple[int, ...]] = []

    def choose(position: int, left: int, picked: tuple[int, ...]) -> None:
        if left == 0:
            starts.append(picked)
            return
        if len(text) - position < left * 2:
            return
        for start in range(position, len(text) - 1):
            choose(start + 2, left - 1, picked + (start,))

    choose(0, pairs, ())
    result: list[tuple[str, ...]] = []
    for selected in starts:
        paired = set(selected)
        cells: list[str] = []
        index = 0
        while index < len(text):
            width = 2 if index in paired else 1
            cells.append(text[index:index + width])
            index += width
        result.append(tuple(cells))
    return result


def _plan_cells(constraints: dict[str, int]) -> dict[str, tuple[str, ...]]:
    """Choose compact layouts while sharing as many pair glyphs as possible."""
    options = {text: _cell_options(text, limit)
               for text, limit in constraints.items()}
    stuck = [text for text, value in options.items() if not value]
    if stuck:
        raise SystemExit("labels cannot fit their fields: "
                         + ", ".join(repr(value) for value in stuck))
    order = sorted(options, key=lambda text: (
        len(options[text]), -(len(text) - constraints[text]), -len(text), text))
    pairs: set[str] = set()
    selected: dict[str, tuple[str, ...]] = {}
    for _ in range(5):
        for text in order:
            cells = min(options[text], key=lambda choice: (
                len({cell for cell in choice if len(cell) == 2} - pairs),
                len({cell for cell in choice if len(cell) == 2}), choice))
            selected[text] = cells
            pairs.update(cell for cell in cells if len(cell) == 2)
    # Remove pairs that no label actually needs after the final pass.
    for pair in sorted(pairs):
        without = pairs - {pair}
        replacement: dict[str, tuple[str, ...]] = {}
        for text in order:
            valid = [choice for choice in options[text]
                     if all(len(cell) == 1 or cell in without for cell in choice)]
            if not valid:
                break
            replacement[text] = min(valid)
        else:
            pairs = without
            selected = replacement
    return selected


@dataclass(frozen=True)
class LabelPlan:
    class_sources: tuple[str, ...]
    class_targets: tuple[str, ...]
    name_sources: tuple[str, ...]
    name_targets: tuple[str, ...]
    class_cells: dict[str, tuple[str, ...]]
    name_cells: dict[str, tuple[str, ...]]

    @property
    def units(self) -> set[str]:
        return {cell for rows in (self.class_cells, self.name_cells)
                for cells in rows.values() for cell in cells}


def plan_labels(exe: bytes, release: ReleasePack, game: str,
                lang: LanguagePack) -> LabelPlan:
    """Resolve and jointly tile both executable text pools."""
    layout = load_layout(release, game)
    text_address, = struct.unpack_from("<I", exe, 0x18)
    class_sources, _ = _source_strings(exe, text_address, layout)
    name_sources, _ = _name_source_strings(exe, text_address, layout)
    class_targets = _target_strings(class_sources, lang)
    name_targets = _target_name_strings(name_sources, lang)
    constraints: dict[str, int] = {}
    for target in class_targets:
        constraints[target] = min(constraints.get(target, CLASS_FIELD_CELLS),
                                  CLASS_FIELD_CELLS)
    for target in name_targets:
        constraints[target] = min(constraints.get(target, NAME_FIELD_CELLS),
                                  NAME_FIELD_CELLS)
    cells = _plan_cells(constraints)
    return LabelPlan(
        tuple(class_sources), tuple(class_targets), tuple(name_sources),
        tuple(name_targets), {target: cells[target] for target in class_targets},
        {target: cells[target] for target in name_targets})


def _image_mask(image: Image.Image) -> int:
    return sum(1 << index for index, value in enumerate(image.getdata()) if value)


def _patch_small_font(archive: bytes, layout: ClassLayout,
                      glyph_codes: dict[str, int], lang: LanguagePack
                      ) -> tuple[bytes, int, int]:
    if lang.small_font is None:
        raise SystemExit(f"{lang.root / 'manifest.json'}: small_font is required")
    font = ImageFont.truetype(str(lang.small_font), size=lang.small_font_size)
    entry, packed = imgdat.get_asset(archive, layout.small_font_asset)
    expanded = imgdat.lz_decompress(packed)
    width, height, _, _ = imgdat.lz_bitmap(expanded)
    if (width, height) != (128, 128):
        raise SystemExit(
            f"small-font asset is {width}x{height}, expected 128x128")
    image = imgdat.lz_bitmap_image(expanded)
    blank = {slot for slot in range(256)
             if not any(image.crop(((slot & 15) * 8, (slot >> 4) * 8,
                                    (slot & 15) * 8 + 8,
                                    (slot >> 4) * 8 + 8)).getdata())}
    if blank != set(EXPECTED_BLANK_SLOTS):
        raise SystemExit("small-font blank-slot signature does not match release")
    for ch, slot in VISUAL_ALIAS_SLOTS.items():
        tile = image.crop(((slot & 15) * 8, (slot >> 4) * 8,
                           (slot & 15) * 8 + 8, (slot >> 4) * 8 + 8))
        if _image_mask(tile) != VISUAL_ALIAS_MASKS[ch]:
            raise SystemExit(f"small-font visual alias {ch!r} changed at {slot:#x}")
    for token, code in glyph_codes.items():
        x, y = (code & 0x0F) * 8, (code >> 4) * 8
        original = image.crop((x, y, x + 8, y + 8))
        if any(original.getdata()):
            raise SystemExit(f"small-font glyph {code:#04x} is not blank")
        image.paste(_small_glyph(token, font), (x, y))
    payload = imgdat.lz_compress(imgdat.lz_replace_pixels(
        expanded, imgdat.lz_bitmap_pixels(image, width, height)))
    return payload, len(packed), len(payload)


def _jal_target(word: int, address: int) -> int:
    return ((address + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)


def _jump(target: int) -> int:
    return 0x08000000 | ((target >> 2) & 0x03FFFFFF)


def _lookup_hook(table: int, register: int, replay_move: bool) -> bytes:
    high = (table + 0x8000) >> 16
    low = table & 0xFFFF
    words: list[int] = []
    if replay_move:
        words.append(EXPECTED_MOVE_A1_S0)
    words.extend((
        0x3C010000 | (high & 0xFFFF),                  # lui at, high(table)
        (1 << 21) | (register << 16) | (1 << 11) | 0x21,  # addu at,at,r
        (0x24 << 26) | (1 << 21) | (register << 16) | low, # lbu r,low(at)
    ))
    return struct.pack(f"<{len(words)}I", *words)


def _patch_decoder_hooks(out: bytearray, original: bytes, text_address: int,
                         text_size: int, layout: ClassLayout,
                         mapping: bytes) -> dict[str, object]:
    start, end = layout.code_cave
    loaded_end = EXE_HEADER + text_size
    if (start % 4 or end % 4 or not EXE_HEADER <= start < end <= loaded_end):
        raise SystemExit(
            f"small-font code cave {start:#x}..{end:#x} is outside loaded text")
    if any(original[start:end]):
        raise SystemExit(f"small-font code cave {start:#x}..{end:#x} is not zero")
    hook_entries = {entry for entry, _, _, _ in layout.decoder_hooks}
    call_entries = {entry for entry, _ in layout.decoder_calls}
    if hook_entries != call_entries:
        raise SystemExit("small-font hook and direct-call inventories disagree")
    cave_address = text_address + start - EXE_HEADER
    cursor = start
    hook_addresses: list[int] = []
    for entry, site, resume, register in layout.decoder_hooks:
        replay = register == 7
        body = _lookup_hook(0, register, replay)  # size is independent of table
        hook_addresses.append(text_address + cursor - EXE_HEADER)
        cursor += len(body) + 8                    # jump back plus delay nop
    cursor = (cursor + 15) & ~15
    table_offset = cursor
    table_address = text_address + table_offset - EXE_HEADER
    cursor += len(mapping)
    if cursor > end:
        raise SystemExit("small-font hooks and lookup table exceed code cave")

    cursor = start
    for (entry, site, resume, register), hook_address in zip(
            layout.decoder_hooks, hook_addresses):
        replay = register == 7
        body = _lookup_hook(table_address, register, replay)
        body += struct.pack("<II", _jump(resume), 0)
        out[cursor:cursor + len(body)] = body
        cursor += len(body)
        site_offset = _file_offset(site, text_address)
        actual, delay = struct.unpack_from("<II", original, site_offset)
        expected = EXPECTED_MOVE_A1_S0 if replay else EXPECTED_DEFAULT_A0
        expected_delay = EXPECTED_A3_DELAY if replay else EXPECTED_A0_DELAY
        if (actual, delay) != (expected, expected_delay):
            raise SystemExit(
                f"decoder hook signature mismatch at {site:#x}: "
                f"{actual:#010x}/{delay:#010x}")
        if replay:
            default, resume_word = struct.unpack_from("<II", original,
                                                       site_offset + 8)
            if default != EXPECTED_DEFAULT_A3 or resume_word >> 26 != 3:
                raise SystemExit(f"decoder a3 tail changed at {site:#x}")
        if ((site + 4) ^ hook_address) & 0xF0000000:
            raise SystemExit(f"decoder hook at {site:#x} is outside jump region")
        struct.pack_into("<I", out, site_offset, _jump(hook_address))
    out[table_offset:table_offset + len(mapping)] = mapping

    words = struct.unpack_from(f"<{text_size // 4}I", original, EXE_HEADER)
    actual_calls: dict[int, list[int]] = {entry: [] for entry, _ in layout.decoder_calls}
    for index, word in enumerate(words):
        if word >> 26 != 3:
            continue
        address = text_address + index * 4
        target = _jal_target(word, address)
        if target in actual_calls:
            actual_calls[target].append(address)
    for entry, expected_sites in layout.decoder_calls:
        if tuple(actual_calls[entry]) != expected_sites:
            raise SystemExit(
                f"decoder {entry:#x} calls changed: "
                f"{actual_calls[entry]} != {list(expected_sites)}")
    return {"code_cave": [start, table_offset + len(mapping)],
            "table": table_offset,
            "hooks": hook_addresses}


def _repoint(out: bytearray, table: int, targets: tuple[str, ...],
             locations: dict[str, int]) -> None:
    for index, target in enumerate(targets):
        struct.pack_into("<I", out, table + index * 4, locations[target])


def _preserved_small_strings(exe: bytes, text_address: int,
                             layout: ClassLayout) -> list[bytes]:
    result: list[bytes] = []
    for table in layout.preserved_pointer_tables:
        address, = struct.unpack_from("<I", exe, table)
        offset = _file_offset(address, text_address)
        result.append(exe[offset:exe.index(0, offset)])
    return result


def patch_labels(exe: bytes, archive: bytes, release: ReleasePack, game: str,
                 lang: LanguagePack, assignments: Path
                 ) -> tuple[bytes, bytes, dict[str, object]]:
    """Translate class/name pools and every established renderer atomically."""
    from langrisser import l12_class_plane as plane

    layout = load_layout(release, game)
    out = bytearray(exe)
    text_address, text_size = struct.unpack_from("<II", out, 0x18)
    if EXE_HEADER + text_size > len(out):
        raise SystemExit("PS-X EXE text range extends past the file")
    plan = plan_labels(exe, release, game, lang)
    converter = plane.read_converter(exe, text_address, layout.converter,
                                     layout.table_live)
    plane.check_live_spans(exe, text_address, converter)
    preserved_raw = _preserved_small_strings(exe, text_address, layout)
    preserved_bytes = {byte for raw in preserved_raw for byte in raw}
    sources = [byte for byte in converter.free_source_bytes()
               if byte not in layout.small_intercepted
               and byte not in preserved_bytes]
    units = sorted(plan.units)
    if len(units) > len(sources):
        raise SystemExit(
            f"labels need {len(units)} source bytes; only {len(sources)} are "
            "safe in both converter and small-font decoders")
    encoding = dict(zip(units, sources))

    slots = plane.read_slots(assignments)
    missing_slots = sorted(set(cell for cells in plan.class_cells.values()
                               for cell in cells) - slots.keys())
    if missing_slots:
        raise SystemExit("class plane has no slots for: " + repr(missing_slots))
    custom = [unit for unit in units
              if unit != " " and unit not in VISUAL_ALIAS_SLOTS]
    available = sorted(EXPECTED_BLANK_SLOTS - {0})
    if len(custom) > len(available):
        raise SystemExit(
            f"small-font labels need {len(custom)} private cells; "
            f"only {len(available)} are blank")
    small_slots = {" ": 0, **VISUAL_ALIAS_SLOTS,
                   **dict(zip(custom, available))}

    class_encoded = {
        target: bytes(encoding[cell] for cell in cells) + b"\0"
        for target, cells in plan.class_cells.items()}
    name_encoded = {
        target: bytes(encoding[cell] for cell in cells) + b"\0"
        for target, cells in plan.name_cells.items()}
    class_locations = _pack_encoded(
        out, class_encoded, text_address, layout, label="class")
    name_locations = _pack_encoded(
        out, name_encoded, text_address, layout,
        regions=layout.name_string_regions, label="character-name")
    _repoint(out, layout.pointer_table, plan.class_targets, class_locations)
    _repoint(out, layout.name_pointer_table, plan.name_targets, name_locations)

    class_encoding = {unit: encoding[unit]
                      for cells in plan.class_cells.values() for unit in cells}
    plane.patch_table(out, text_address, class_encoding, slots, converter)
    for start, end in converter.live:
        low = _file_offset(start, text_address)
        if out[low:low + end - start] != exe[low:low + end - start]:
            raise SystemExit(f"converter live span at {start:#x} was overwritten")

    capacity = min(site["capacity"] for site in
                   plane.buffer_sites(exe, text_address, converter.address))
    for target, cells in plan.class_cells.items():
        converted = 1 + sum(
            1 if plane.converter_value(slots[cell]) + plane.GLYPH_FIRST < 0x100
            else 2 for cell in cells)
        if converted > capacity:
            raise SystemExit(
                f"class {target!r} converts to {converted} bytes; "
                f"the tightest caller has {capacity}")

    mapping = bytes((value - 0x35) & 0xFF for value in range(256))
    mapping = bytearray(mapping)
    for unit, source in encoding.items():
        mapping[source] = small_slots[unit]
    hooks = _patch_decoder_hooks(
        out, exe, text_address, text_size, layout, bytes(mapping))

    # Source bytes allocated to translated labels must take the patched default
    # branch in all three decoder families, never a release-specific shortcut.
    for unit, source in encoding.items():
        if not converter.low <= source <= converter.high:
            raise SystemExit(f"source {source:#x} for {unit!r} is outside converter")
        if source in converter.reserved or source in layout.small_intercepted:
            raise SystemExit(f"source {source:#x} for {unit!r} is intercepted")
        if mapping[source] != small_slots[unit]:
            raise SystemExit(f"small-font lookup failed for {unit!r}")
    # Opening/ending labels still use their native special branches. Ensure no
    # newly allocated byte occurs in those original strings.
    allocated = set(encoding.values())
    preserved: list[str] = []
    for table, raw in zip(layout.preserved_pointer_tables, preserved_raw):
        if allocated.intersection(raw):
            raise SystemExit(f"preserved small-font string at {table:#x} aliases codebook")
        preserved.append(raw.decode("shift_jis"))

    # Read both pools and the converter back from the produced executable.
    for table, targets, celled, plane_path in (
            (layout.pointer_table, plan.class_targets, plan.class_cells, True),
            (layout.name_pointer_table, plan.name_targets, plan.name_cells, False)):
        for index, target in enumerate(targets):
            address, = struct.unpack_from("<I", out, table + index * 4)
            offset = _file_offset(address, text_address)
            raw = bytes(out[offset:out.index(0, offset)])
            expected = bytes(encoding[cell] for cell in celled[target])
            if raw != expected:
                raise SystemExit(f"pool round trip failed at {table:#x}[{index}]")
            if plane_path:
                wanted = [slots[cell] for cell in celled[target]]
                drawn = plane.drawn_slots(raw, bytes(out), text_address, converter)
                if drawn != wanted:
                    raise SystemExit(
                        f"class {index} ({target!r}) draws {drawn}, not {wanted}")

    glyph_codes = {unit: slot for unit, slot in small_slots.items()
                   if unit in units and unit != " " and unit not in VISUAL_ALIAS_SLOTS}
    small_payload, packed_before, packed_after = _patch_small_font(
        archive, layout, glyph_codes, lang)
    report = {
        "class_pointer_table": layout.pointer_table,
        "class_records": layout.pointer_count,
        "class_unique_targets": len(set(plan.class_targets)),
        "class_string_bytes": sum(map(len, class_encoded.values())),
        "class_string_capacity": sum(end - start for start, end in layout.string_regions),
        "name_pointer_table": layout.name_pointer_table,
        "name_records": layout.name_pointer_count,
        "name_unique_targets": len(set(plan.name_targets)),
        "name_string_bytes": sum(map(len, name_encoded.values())),
        "name_string_capacity": sum(end - start for start, end in layout.name_string_regions),
        "codebook_units": len(units),
        "pair_units": sum(len(unit) == 2 for unit in units),
        "private_glyphs": len(glyph_codes),
        "glyph_range": ([min(glyph_codes.values()), max(glyph_codes.values())]
                        if glyph_codes else []),
        "decoder_hooks": hooks,
        "preserved_small_font_labels": preserved,
        "small_font_asset": layout.small_font_asset,
        "small_font_packed_before": packed_before,
        "small_font_packed_after": packed_after,
    }
    return bytes(out), small_payload, report
