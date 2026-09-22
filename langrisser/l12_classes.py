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
repacked atomically here. The converter's existing u16 table cell carries the
12x12 slot in its low byte and the 8x8 slot in its high byte; all decoder code
stays inside the original functions.
"""
from __future__ import annotations

import csv
import json
import struct
import unicodedata
from dataclasses import dataclass
from itertools import combinations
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

EXPECTED_BLANK_SLOTS = frozenset(
    (0x00, 0x0B, 0x0C, 0x1E, 0x40, *range(0xAE, 0x100)))
SMALL_GLYPH_X_SHIFT = {"Б": -1}


def _integer(value: object) -> int:
    return int(str(value), 0)


@dataclass(frozen=True)
class StaticSmallLabel:
    source: str
    slots: tuple[int, ...]
    offsets: tuple[int, ...]
    custom_ink: int
    sequential_offsets: tuple[int, ...]


@dataclass(frozen=True)
class StatusSmallFont:
    ink: int
    scenario_source: str
    scenario_table_offset: int
    scenario_source_slots: tuple[int, ...]
    scenario_native_aliases: dict[str, int]
    turn_source: str
    turn_immediate_offsets: tuple[int, ...]
    turn_source_base: int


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
    static_small_labels: tuple[StaticSmallLabel, ...]
    static_small_map_regions: tuple[tuple[int, int], ...]
    small_reclaimable_slots: frozenset[int]
    status_small_font: StatusSmallFont | None
    battle_small_font_asset: int
    battle_small_font_decoder: int
    battle_small_font_protected: frozenset[int]
    battle_small_font_background: int
    battle_small_font_ink: int
    battle_small_font_shadow: int


def load_layout(release: ReleasePack, game: str) -> ClassLayout:
    path = release.l12_exe_layout
    if path is None or not path.is_file():
        raise SystemExit(f"release {release.code} has no L1/L2 EXE layout")
    root = json.loads(path.read_text(encoding="utf-8"))
    try:
        raw = root["games"][game]
    except KeyError as exc:
        raise SystemExit(f"{path}: no executable layout for {game}") from exc
    status_raw = raw.get("status_small_font")
    battle_raw = raw["battle_small_font"]
    status = None
    if status_raw is not None:
        scenario = status_raw["scenario"]
        turn = status_raw["turn"]
        status = StatusSmallFont(
            ink=int(status_raw["ink"]),
            scenario_source=str(scenario["source"]),
            scenario_table_offset=_integer(scenario["table_offset"]),
            scenario_source_slots=tuple(
                _integer(value) for value in scenario["source_slots"]),
            scenario_native_aliases={
                str(key): _integer(value)
                for key, value in scenario["native_aliases"].items()
            },
            turn_source=str(turn["source"]),
            turn_immediate_offsets=tuple(
                _integer(value) for value in turn["immediate_offsets"]),
            turn_source_base=_integer(turn["source_base"]),
        )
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
        static_small_labels=tuple(StaticSmallLabel(
            source=str(item["source"]),
            slots=tuple(_integer(value) for value in item["slots"]),
            offsets=tuple(_integer(value) for value in item["offsets"]),
            custom_ink=int(item.get("custom_ink", 1)),
            sequential_offsets=tuple(_integer(value)
                                     for value in item.get("sequential_offsets", [])),
        ) for item in raw.get("small_font_static_labels", [])),
        static_small_map_regions=tuple(
            (_integer(start), _integer(end))
            for start, end in raw.get("small_font_static_map_regions", [])
        ),
        small_reclaimable_slots=frozenset(
            _integer(value)
            for value in raw.get("small_font_reclaimable_slots", [])),
        status_small_font=status,
        battle_small_font_asset=int(battle_raw["asset"]),
        battle_small_font_decoder=_integer(battle_raw["decoder"]),
        battle_small_font_protected=frozenset(
            slot
            for start, end in battle_raw["protected_slot_ranges"]
            for slot in range(_integer(start), _integer(end) + 1)
        ),
        battle_small_font_background=int(battle_raw["background"]),
        battle_small_font_ink=int(battle_raw["ink"]),
        battle_small_font_shadow=int(battle_raw["shadow"]),
    )


def _read_names(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as fh:
        return {
            unicodedata.normalize("NFKC", row["jp"]): row["text"]
            for row in csv.DictReader(fh)
            if row.get("jp") and row.get("text")
        }


def _read_class_rows(path: Path) -> tuple[dict[str, str], dict[str, int]]:
    """Read class labels and optional per-label display-cell limits."""
    names: dict[str, str] = {}
    limits: dict[str, int] = {}
    if not path.is_file():
        return names, limits
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) not in (2, 3):
                raise SystemExit(
                    f"{path}:{line_no}: expected JP<TAB>translation"
                    "[<TAB>cell-limit]")
            jp, target = fields[:2]
            if not target or len(target) > MAX_CLASS_CELLS:
                raise SystemExit(
                    f"{path}:{line_no}: class name must occupy 1.."
                    f"{MAX_CLASS_CELLS} characters, got {target!r}")
            key = unicodedata.normalize("NFKC", jp)
            names[key] = target
            if len(fields) == 3:
                try:
                    limit = int(fields[2])
                except ValueError as exc:
                    raise SystemExit(
                        f"{path}:{line_no}: invalid cell limit {fields[2]!r}") \
                        from exc
                if not 1 <= limit <= CLASS_FIELD_CELLS:
                    raise SystemExit(
                        f"{path}:{line_no}: cell limit must be 1.."
                        f"{CLASS_FIELD_CELLS}, got {limit}")
                limits[key] = limit
    return names, limits


def _read_overrides(path: Path) -> dict[str, str]:
    return _read_class_rows(path)[0]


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


def _single_glyph(ch: str, font: ImageFont.FreeTypeFont,
                  ink: int = 1) -> Image.Image:
    glyph = Image.new("P", (8, 8), 0)
    if ch == " ":
        return glyph
    mask = Image.new("L", (8, 8), 255)
    draw = ImageDraw.Draw(mask)
    bbox = draw.textbbox((0, 0), ch, font=font)
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (8 - width) // 2 - bbox[0] + SMALL_GLYPH_X_SHIFT.get(ch, 0)
    draw.text((x, 8 - height - bbox[1]),
              ch, font=font, fill=0)
    mask = mask.point(lambda value: 255 if value < 140 else 0)
    glyph.paste(ink, mask=mask)
    return glyph


def _small_glyph(token: str, font: ImageFont.FreeTypeFont,
                 ink: int = 1) -> Image.Image:
    """Render one or two target letters into a native 8x8 small-font cell."""
    if len(token) == 1:
        return _single_glyph(token, font, ink)
    if len(token) != 2:
        raise ValueError(f"unsupported small-font token {token!r}")
    glyph = Image.new("P", (8, 8), 0)
    for index, ch in enumerate(token):
        source = _single_glyph(ch, font, ink)
        bbox = source.getbbox()
        if bbox is None:
            continue
        strip = source.crop(bbox)
        width = min(4, strip.width)
        if strip.width != width:
            strip = strip.resize((width, strip.height), Image.Resampling.NEAREST)
        glyph.paste(strip, (index * 4 + (4 - width) // 2, bbox[1]))
    return glyph


def _cell_options(text: str, limit: int,
                  prefer_uniform: bool = False) -> list[tuple[str, ...]]:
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
    if not prefer_uniform:
        return result
    # Prefer layouts whose words do not mix full-width singles and half-width
    # pairs. The visual rhythm matters more than filling every available cell:
    # `Ма|ст|ер` is stable, while `М|а|ст|ер` visibly changes pitch mid-word.
    segments: list[str] = []
    start = 0
    for index in range(1, len(text) + 1):
        if index == len(text) or text[index].isalpha() != text[start].isalpha():
            segments.append(text[start:index])
            start = index
    uniform: list[tuple[str, ...]] = [()]
    for segment in segments:
        choices = [tuple(segment)]
        if segment.isalpha() and len(segment) % 2 == 0:
            choices.append(tuple(segment[i:i + 2]
                                 for i in range(0, len(segment), 2)))
        uniform = [prefix + choice for prefix in uniform for choice in choices]
    fitting = [choice for choice in uniform if len(choice) <= limit]
    if fitting:
        return sorted(set(fitting))
    return result


def _plan_cells(constraints: dict[str, int],
                uniform: set[str] | None = None
                ) -> dict[str, tuple[str, ...]]:
    """Choose compact layouts while sharing as many pair glyphs as possible."""
    uniform = uniform or set()
    options = {text: _cell_options(text, limit, text in uniform)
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
    # One pair can be locally indispensable while two pairs can still be
    # replaced by one shared pair. Close that gap deterministically.
    pair_options = {
        text: tuple(frozenset(cell for cell in choice if len(cell) == 2)
                    for choice in choices)
        for text, choices in options.items()
    }
    all_pairs = sorted({pair for choices in pair_options.values()
                        for choice in choices for pair in choice})

    def feasible(candidate: set[str]) -> bool:
        return all(any(choice <= candidate for choice in choices)
                   for choices in pair_options.values())

    # Bound the local search so planning remains fast while reclaiming cells
    # that the one-at-a-time pruning above cannot see.
    for _ in range(4):
        improved: set[str] | None = None
        for removed in combinations(sorted(pairs), 2):
            base = pairs - set(removed)
            for added in all_pairs:
                candidate = base | {added}
                if len(candidate) < len(pairs) and feasible(candidate):
                    improved = candidate
                    break
            if improved is not None:
                break
        if improved is None:
            break
        pairs = improved
    selected = {
        text: min(choice for choice in choices
                  if all(len(cell) == 1 or cell in pairs for cell in choice))
        for text, choices in options.items()
    }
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
    class_limits = _read_class_rows(lang.class_names)[1]
    uniform: set[str] = set()
    constraints: dict[str, int] = {}
    for source, target in zip(class_sources, class_targets):
        limit = class_limits.get(source, CLASS_FIELD_CELLS)
        if source in class_limits:
            uniform.add(target)
        constraints[target] = min(constraints.get(target, limit), limit)
    for target in name_targets:
        constraints[target] = min(constraints.get(target, NAME_FIELD_CELLS),
                                  NAME_FIELD_CELLS)
    cells = _plan_cells(constraints, uniform)
    return LabelPlan(
        tuple(class_sources), tuple(class_targets), tuple(name_sources),
        tuple(name_targets), {target: cells[target] for target in class_targets},
        {target: cells[target] for target in name_targets})


def _patch_small_font(archive: bytes, layout: ClassLayout,
                      glyph_codes: dict[tuple[str, int], int], lang: LanguagePack,
                      extra_glyphs=()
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
    if layout.small_reclaimable_slots & set(EXPECTED_BLANK_SLOTS):
        raise SystemExit("small-font reclaimable and blank slots overlap")
    if any(slot not in range(256) for slot in layout.small_reclaimable_slots):
        raise SystemExit("small-font reclaimable slot is outside the atlas")
    if any(not any(image.crop(((slot & 15) * 8, (slot >> 4) * 8,
                               (slot & 15) * 8 + 8,
                               (slot >> 4) * 8 + 8)).getdata())
           for slot in layout.small_reclaimable_slots):
        raise SystemExit("small-font reclaimable slot is unexpectedly blank")
    for (token, ink), code in [*glyph_codes.items(), *extra_glyphs]:
        x, y = (code & 0x0F) * 8, (code >> 4) * 8
        original = image.crop((x, y, x + 8, y + 8))
        if (any(original.getdata())
                and code not in layout.small_reclaimable_slots):
            raise SystemExit(
                f"small-font glyph {code:#04x} is neither blank nor reclaimable")
        glyph = _small_glyph(token, font, ink)
        used = set(glyph.getdata()) - {0}
        expected = set() if not token.strip() else {ink}
        if used != expected:
            raise SystemExit(
                f"small-font glyph {token!r} has palette indices {used}, "
                f"expected {expected}")
        image.paste(glyph, (x, y))
        if list(image.crop((x, y, x + 8, y + 8)).getdata()) \
                != list(glyph.getdata()):
            raise SystemExit(f"small-font glyph {token!r} failed write-back")
    rebuilt = imgdat.lz_replace_pixels(
        expanded, imgdat.lz_bitmap_pixels(image, width, height))
    payload = imgdat.lz_compress(rebuilt)
    if imgdat.lz_decompress(payload) != rebuilt:
        raise SystemExit("small-font asset failed compression round-trip")
    return payload, len(packed), len(payload)


def _jal_target(word: int, address: int) -> int:
    return ((address + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)


def _jump(target: int) -> int:
    return 0x08000000 | ((target >> 2) & 0x03FFFFFF)


def _lookup_helper(table: int) -> bytes:
    """Map `$a0` through the high byte of the shared converter cell."""
    high = (table + 0x8000) >> 16
    low = table & 0xFFFF
    words = (
        0x00041040,                                   # sll v0,a0,1
        0x3C010000 | (high & 0xFFFF),                  # lui at, high(table)
        0x00220821,                                   # addu at,at,v0
        (0x24 << 26) | (1 << 21) | (4 << 16) | low,  # lbu a0,low(at)
        0x03E00008,                                   # jr ra
        0,
    )
    return struct.pack(f"<{len(words)}I", *words)


def _patch_decoder_hooks(out: bytearray, original: bytes, text_address: int,
                         text_size: int, layout: ClassLayout,
                         table: int) -> dict[str, object]:
    """Patch both a0 defaults and rewrite the private a3 decoder in place."""
    hook_entries = {entry for entry, _, _, _ in layout.decoder_hooks}
    call_entries = {entry for entry, _ in layout.decoder_calls}
    if hook_entries != call_entries:
        raise SystemExit("small-font hook and direct-call inventories disagree")

    a3 = [item for item in layout.decoder_hooks if item[3] == 7]
    native_a0 = [item for item in layout.decoder_hooks
                 if item[0] == layout.battle_small_font_decoder]
    a0 = [item for item in layout.decoder_hooks
          if item[3] == 4 and item[0] != layout.battle_small_font_decoder]
    if len(a3) != 1 or len(a0) != 1 or len(native_a0) != 1:
        raise SystemExit(
            "expected one table-backed a0 decoder, one native battle a0 "
            "decoder and one a3 decoder")
    a3_entry, a3_site, a3_resume, _ = a3[0]
    if a3_site != a3_entry + 0xE0 or a3_resume != a3_entry + 0xEC:
        raise SystemExit("a3 decoder layout no longer matches the inline rewrite")
    helper_address = a3_entry + 0x84
    loop_address = a3_entry + 0x30
    rewrite_address = a3_entry + 0x44
    epilogue_address = a3_entry + 0xFC
    writer_word, = struct.unpack_from(
        "<I", original, _file_offset(a3_resume, text_address))
    if writer_word >> 26 != 3:
        raise SystemExit(f"a3 writer at {a3_resume:#x} is no longer jal")
    writer = _jal_target(writer_word, a3_resume)

    table_high = (table + 0x8000) >> 16
    table_low = table & 0xFFFF
    inline = (
        0x00071040,                                  # sll v0,a3,1
        0x3C010000 | (table_high & 0xFFFF),          # lui at,high(table)
        0x00220821,                                  # addu at,at,v0
        (0x24 << 26) | (1 << 21) | (7 << 16) | table_low,
        0x02202021,                                  # move a0,s1
        0x02002821,                                  # move a1,s0
        EXPECTED_A3_DELAY,                           # addiu a2,s2,1
        0x0C000000 | ((writer >> 2) & 0x03FFFFFF),   # jal writer
        0x26730001,                                  # addiu s3,s3,1
        _jump(loop_address),
        0x26100001,                                  # addiu s0,s0,1
    )
    rewrite_start = _file_offset(rewrite_address, text_address)
    rewrite_end = _file_offset(epilogue_address, text_address)
    # The NUL branch immediately before the rewrite must still target epilogue.
    branch, delay = struct.unpack_from("<II", original, rewrite_start - 8)
    displacement = branch & 0xFFFF
    if displacement & 0x8000:
        displacement -= 0x10000
    branch_target = rewrite_address - 4 + displacement * 4
    if branch >> 26 != 4 or branch_target != epilogue_address \
            or delay != 0x26940001:
        raise SystemExit("a3 decoder loop/NUL signature changed")
    out[rewrite_start:rewrite_end] = bytes(rewrite_end - rewrite_start)
    struct.pack_into(f"<{len(inline)}I", out, rewrite_start, *inline)
    helper = _lookup_helper(table)
    helper_offset = _file_offset(helper_address, text_address)
    out[helper_offset:helper_offset + len(helper)] = helper

    for entry, site, resume, register in a0:
        site_offset = _file_offset(site, text_address)
        actual, delay = struct.unpack_from("<II", original, site_offset)
        if (actual, delay) != (EXPECTED_DEFAULT_A0, EXPECTED_A0_DELAY):
            raise SystemExit(
                f"decoder hook signature mismatch at {site:#x}: "
                f"{actual:#010x}/{delay:#010x}")
        if resume != site + 8:
            raise SystemExit(f"a0 decoder resume changed at {site:#x}")
        if ((site + 4) ^ helper_address) & 0xF0000000:
            raise SystemExit(f"decoder hook at {site:#x} is outside jump region")
        struct.pack_into("<I", out, site_offset,
                         0x0C000000 | ((helper_address >> 2) & 0x03FFFFFF))

    # The battle panel replaces asset #0 at the same VRAM coordinates with its
    # own atlas. Keep that decoder's native byte-to-slot arithmetic; the target
    # glyphs are installed in the corresponding slots of the battle atlas.
    for entry, site, resume, register in native_a0:
        site_offset = _file_offset(site, text_address)
        actual, delay = struct.unpack_from("<II", original, site_offset)
        if (actual, delay) != (EXPECTED_DEFAULT_A0, EXPECTED_A0_DELAY):
            raise SystemExit(
                f"battle decoder signature mismatch at {site:#x}: "
                f"{actual:#010x}/{delay:#010x}")
        if resume != site + 8 or out[site_offset:site_offset + 8] != \
                original[site_offset:site_offset + 8]:
            raise SystemExit(f"battle decoder at {site:#x} was modified")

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
    return {"table": table - text_address + EXE_HEADER,
            "a0_helper": helper_address,
            "a0_sites": [site for _, site, _, _ in a0],
            "native_battle_a0": native_a0[0][1],
            "a3_rewrite": [rewrite_address, epilogue_address]}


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


def _native_small_slot(source: int) -> int:
    """Map a byte through the unmodified common small-font decoder."""
    if source == 0xDE:
        return 0x70
    if source == 0xDF:
        return 0x71
    if source >= 0xB1:
        return source - 0x70
    if source == 0xB0:
        return 0x6E
    if source == 0xA5:
        return 0x20
    if source == 0x20:
        return 0x40
    if source < 0x3A:
        return source - 0x1E
    return source - 0x35


def _patch_battle_small_font(
        archive: bytes, layout: ClassLayout, encoding: dict[str, int],
        class_units: set[str], lang: LanguagePack,
        ) -> tuple[bytes, int, int, dict[str, int]]:
    """Install class tokens in the atlas loaded over asset #0 during combat."""
    if lang.small_font is None:
        raise SystemExit(f"{lang.root / 'manifest.json'}: small_font is required")
    font = ImageFont.truetype(str(lang.small_font), size=lang.small_font_size)
    _, packed = imgdat.get_asset(archive, layout.battle_small_font_asset)
    expanded = imgdat.lz_decompress(packed)
    width, height, _, _ = imgdat.lz_bitmap(expanded)
    if (width, height) != (128, 88):
        raise SystemExit(
            f"battle small-font asset is {width}x{height}, expected 128x88")
    image = imgdat.lz_bitmap_image(expanded)
    slots = {unit: _native_small_slot(encoding[unit])
             for unit in sorted(class_units)}
    if len(set(slots.values())) != len(slots):
        raise SystemExit("battle small-font codebook has colliding slots")
    limit = width // 8 * (height // 8)
    invalid = {unit: slot for unit, slot in slots.items()
               if slot >= limit or slot in layout.battle_small_font_protected}
    if invalid:
        raise SystemExit(
            "battle small-font codebook touches unavailable slots: "
            + ", ".join(f"{unit!r}={slot:#04x}"
                        for unit, slot in sorted(invalid.items())))

    background = layout.battle_small_font_background
    ink = layout.battle_small_font_ink
    shadow = layout.battle_small_font_shadow
    for unit, slot in slots.items():
        x, y = (slot & 0x0F) * 8, (slot >> 4) * 8
        mask = _small_glyph(unit, font, 1)
        glyph = Image.new("P", (8, 8), background)
        mp = mask.load()
        gp = glyph.load()
        # Native combat labels use a one-pixel lower-right shadow. Draw it
        # first so touching strokes remain foreground, not shadow.
        for yy in range(8):
            for xx in range(8):
                if mp[xx, yy] and xx + 1 < 8 and yy + 1 < 8:
                    gp[xx + 1, yy + 1] = shadow
        for yy in range(8):
            for xx in range(8):
                if mp[xx, yy]:
                    gp[xx, yy] = ink
        image.paste(glyph, (x, y))
        written = image.crop((x, y, x + 8, y + 8))
        allowed = {background} if not unit.strip() else {background, ink, shadow}
        if set(written.getdata()) - allowed:
            raise SystemExit(
                f"battle glyph {unit!r} has unexpected palette indices")

    rebuilt = imgdat.lz_replace_pixels(
        expanded, imgdat.lz_bitmap_pixels(image, width, height))
    payload = imgdat.lz_compress(rebuilt)
    if imgdat.lz_decompress(payload) != rebuilt:
        raise SystemExit("battle small-font asset failed compression round-trip")
    return payload, len(packed), len(payload), slots


def patch_labels(exe: bytes, archive: bytes, release: ReleasePack, game: str,
                 lang: LanguagePack, assignments: Path,
                 static_labels: dict[str, str] | None = None,
                 status_labels: dict[str, str] | None = None,
                 ) -> tuple[bytes, dict[int, bytes], dict[str, object]]:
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
    protected_slots = {
        slot & 0xFF
        for label in layout.static_small_labels
        for slot in label.slots
    } | {_native_small_slot(byte) for byte in preserved_bytes}
    overlap = layout.small_reclaimable_slots & protected_slots
    if overlap:
        raise SystemExit(
            "small-font reclaimable slots overlap preserved labels: "
            + ", ".join(f"{slot:#04x}" for slot in sorted(overlap)))
    sources = [byte for byte in converter.free_source_bytes()
               if byte not in layout.small_intercepted
               and byte not in preserved_bytes]
    units = sorted(plan.units)
    class_units = {
        unit for cells in plan.class_cells.values() for unit in cells
    }
    if len(units) > len(sources):
        raise SystemExit(
            f"labels need {len(units)} source bytes; only {len(sources)} are "
            "safe in both converter and small-font decoders")
    battle_sources = [
        source for source in sources
        if _native_small_slot(source) not in layout.battle_small_font_protected
    ]
    if len(class_units) > len(battle_sources):
        raise SystemExit(
            f"class labels need {len(class_units)} battle-safe source bytes; "
            f"only {len(battle_sources)} are available")
    # Class tokens must also survive the native decoder used after combat has
    # replaced asset #0 with asset #342. Name-only tokens never reach it and
    # may use the source bytes whose native slots hold digits or panel chrome.
    encoding = dict(zip(sorted(class_units), battle_sources))
    remaining_sources = [source for source in sources
                         if source not in set(encoding.values())]
    remaining_units = sorted(set(units) - class_units)
    encoding.update(zip(remaining_units, remaining_sources))

    slots = plane.read_slots(assignments)
    missing_slots = sorted(set(cell for cells in plan.class_cells.values()
                               for cell in cells) - slots.keys())
    if missing_slots:
        raise SystemExit("class plane has no slots for: " + repr(missing_slots))
    static_labels = static_labels or {}
    known_static = {label.source for label in layout.static_small_labels}
    unknown_static = set(static_labels) - known_static
    if unknown_static:
        raise SystemExit("unknown static small-font label(s): "
                         + ", ".join(sorted(unknown_static)))
    if static_labels:
        missing_static = known_static - set(static_labels)
        if missing_static:
            raise SystemExit("missing !small: translation(s): "
                             + ", ".join(sorted(missing_static)))
    static_cells: dict[str, tuple[str, ...]] = {}
    for label in layout.static_small_labels:
        source, source_slots = label.source, label.slots
        if source not in static_labels:
            continue
        cells = tuple(static_labels[source].split("|"))
        if len(cells) != len(source_slots):
            raise SystemExit(
                f"static small-font label {source!r} has {len(source_slots)} "
                f"cells, the pack gives {len(cells)}")
        if any(len(cell) > 2 for cell in cells):
            raise SystemExit(
                f"static small-font label {source!r} has an oversized cell")
        static_cells[source] = cells

    status_labels = status_labels or {}
    status = layout.status_small_font
    if status_labels and status is None:
        raise SystemExit(f"{game}: status labels have no release layout")
    status_cells: dict[str, tuple[str, ...]] = {}
    if status is not None and status_labels:
        expected = {status.scenario_source, status.turn_source}
        if set(status_labels) != expected:
            raise SystemExit(
                f"{game}: status label set differs from release layout; "
                f"missing={sorted(expected - set(status_labels))}, "
                f"unknown={sorted(set(status_labels) - expected)}")
        for source in sorted(expected):
            cells = tuple(cell if cell.strip() else " "
                          for cell in status_labels[source].split("|"))
            if any(len(cell) > 1 for cell in cells):
                raise SystemExit(
                    f"status label {source!r} requires single-character cells")
            status_cells[source] = cells
        if len(status_cells[status.scenario_source]) != \
                len(status.scenario_source_slots):
            raise SystemExit(
                f"status label {status.scenario_source!r} has "
                f"{len(status_cells[status.scenario_source])} cells, expected "
                f"{len(status.scenario_source_slots)}")
        if len(status_cells[status.turn_source]) < 2:
            raise SystemExit("TURN status label must contain at least two cells")
    default_static_units = {
        cell for label in layout.static_small_labels
        if label.custom_ink == 1
        for cell in static_cells.get(label.source, ())
    }
    small_units = units + sorted(default_static_units - set(units))
    custom = [unit for unit in small_units if unit != " "]
    # Preserve occupied native cells unless the verified blank pool is
    # exhausted. Reclaimed kana slots are the overflow, not the first choice.
    available = (sorted(EXPECTED_BLANK_SLOTS - {0})
                 + sorted(layout.small_reclaimable_slots))
    styled_units = sorted({(cell, label.custom_ink)
                           for label in layout.static_small_labels
                           for cell in static_cells.get(label.source, ())
                           if label.custom_ink != 1 and cell.strip()})
    turn_slots: tuple[int, ...] = ()
    status_units: list[tuple[str, int]] = []
    if status is not None and status_cells:
        turn_cells = status_cells[status.turn_source]
        # The renderer computes every TURN slot as base + index. Reserve one
        # contiguous run before ordinary allocation can fragment it.
        candidates = [
            start for start in sorted(layout.small_reclaimable_slots)
            if all(start + index in layout.small_reclaimable_slots
                   for index in range(len(turn_cells)))
        ]
        if not candidates:
            raise SystemExit(
                f"status label {status.turn_source!r} needs a contiguous "
                f"run of {len(turn_cells)} reclaimable small-font slots")
        turn_slots = tuple(candidates[0] + index
                           for index in range(len(turn_cells)))
        available = [slot for slot in available if slot not in turn_slots]
        aliases = status.scenario_native_aliases
        unknown_aliases = set(aliases) - set(status_cells[status.scenario_source])
        if unknown_aliases:
            raise SystemExit("unused SCENARIO native alias(es): "
                             + ", ".join(sorted(unknown_aliases)))
        custom_status_cells = [
            cell for cell in status_cells[status.scenario_source]
            if cell.strip() and cell not in aliases
        ]
        status_units = sorted({(cell, status.ink)
                               for cell in custom_status_cells})

    sequential_slots: dict[str, tuple[int, ...]] = {}
    for label in layout.static_small_labels:
        if not label.sequential_offsets or label.source not in static_cells:
            continue
        count = len(static_cells[label.source])
        candidates = [start for start in sorted(available)
                      if all(start + i in available for i in range(count))]
        if not candidates:
            raise SystemExit(f"{label.source!r} needs {count} contiguous small-font slots")
        target = tuple(range(candidates[0], candidates[0] + count))
        sequential_slots[label.source] = target
        available = [slot for slot in available if slot not in target]

    sequential_aliases: dict[tuple[str, int], int] = {}
    for label in layout.static_small_labels:
        if label.source in sequential_slots:
            for cell, slot in zip(static_cells[label.source], sequential_slots[label.source]):
                if cell.strip():
                    sequential_aliases.setdefault((cell, label.custom_ink), slot)
    custom = [cell for cell in custom if (cell, 1) not in sequential_aliases]
    styled_units = [unit for unit in styled_units if unit not in sequential_aliases]
    needed = len(custom) + len(styled_units) + len(status_units)
    if needed > len(available):
        raise SystemExit(
            f"small-font labels need {needed} "
            "private cells; "
            f"only {len(available)} are writable")
    small_slots = {" ": 0, **dict(zip(custom, available[:len(custom)]))}
    small_slots.update({cell: slot for (cell, ink), slot in sequential_aliases.items()
                        if ink == 1})
    styled_slots = dict(zip(
        styled_units, available[len(custom):len(custom) + len(styled_units)]))
    styled_slots.update({unit: slot for unit, slot in sequential_aliases.items()
                         if unit[1] != 1})
    status_start = len(custom) + len(styled_units)
    status_slots = dict(zip(
        status_units, available[status_start:status_start + len(status_units)]))

    static_report: list[dict[str, object]] = []
    for label in layout.static_small_labels:
        source, source_slots, offsets = label.source, label.slots, label.offsets
        if source not in static_cells:
            continue
        target_slots: tuple[int, ...] = tuple(
            0 if not cell.strip() else (
                styled_slots[(cell, label.custom_ink)]
                if (cell, label.custom_ink) in styled_slots
                else small_slots[cell])
            for cell in static_cells[source])
        if source in sequential_slots:
            target_slots = sequential_slots[source]
            if source_slots != tuple(range(source_slots[0], source_slots[0] + len(source_slots))):
                raise SystemExit(f"{source!r}: native loop slots are not sequential")
            for offset in label.sequential_offsets:
                expected = (0x26070000 | source_slots[0], 0x26100001,
                            0x2A020000 | len(source_slots))
                if struct.unpack_from("<III", exe, offset) != expected:
                    raise SystemExit(f"{source!r}: sequential producer changed at {offset:#x}")
                struct.pack_into("<I", out, offset, 0x26070000 | target_slots[0])
        source_raw = struct.pack(f"<{len(source_slots)}H", *source_slots)
        target_words = tuple((native & 0xFF00) | target
                             for native, target in zip(source_slots, target_slots))
        target_raw = struct.pack(f"<{len(target_words)}H", *target_words)
        discovered: list[int] = []
        for start, end in layout.static_small_map_regions:
            cursor = start
            while (found := exe.find(source_raw, cursor, end)) >= 0:
                discovered.append(found)
                cursor = found + 2
        if tuple(discovered) != offsets:
            raise SystemExit(
                f"static small-font label {source!r}: release inventory "
                f"{list(offsets)} does not match discovered copies "
                f"{discovered}")
        for offset in offsets:
            if exe[offset:offset + len(source_raw)] != source_raw:
                actual = exe[offset:offset + len(source_raw)].hex()
                raise SystemExit(
                    f"static small-font label {source!r} changed at "
                    f"{offset:#x}: {actual}")
            out[offset:offset + len(target_raw)] = target_raw
            if out[offset:offset + len(target_raw)] != target_raw:
                raise SystemExit(
                    f"static small-font label {source!r} failed write-back "
                    f"at {offset:#x}")
        static_report.append({
            "source": source,
            "target": "".join(static_cells[source]),
            "offsets": list(offsets),
            "source_slots": list(source_slots),
            "target_slots": list(target_slots),
            "custom_ink": label.custom_ink,
            "sequential_offsets": list(label.sequential_offsets),
        })

    status_report: list[dict[str, object]] = []
    if status is not None and status_cells:
        aliases = status.scenario_native_aliases
        scenario_cells = status_cells[status.scenario_source]
        scenario_targets = tuple(
            aliases[cell] if cell in aliases
            else status_slots[(cell, status.ink)]
            for cell in scenario_cells)
        source_raw = bytes(status.scenario_source_slots)
        target_raw = bytes(scenario_targets)
        offset = status.scenario_table_offset
        if exe[offset:offset + len(source_raw)] != source_raw:
            raise SystemExit(
                f"status label {status.scenario_source!r} source table "
                f"changed at {offset:#x}: "
                f"{exe[offset:offset + len(source_raw)].hex()}")
        out[offset:offset + len(target_raw)] = target_raw
        if out[offset:offset + len(target_raw)] != target_raw:
            raise SystemExit(
                f"status label {status.scenario_source!r} failed write-back")
        status_report.append({
            "source": status.scenario_source,
            "target": "".join(scenario_cells),
            "source_slots": list(status.scenario_source_slots),
            "target_slots": list(scenario_targets),
            "table_offset": offset,
        })

        turn_cells = status_cells[status.turn_source]
        for offset in status.turn_immediate_offsets:
            word, = struct.unpack_from("<I", exe, offset)
            # addiu a0,s2,base
            if word & 0xFFFF0000 != 0x26440000 \
                    or word & 0xFFFF != status.turn_source_base:
                raise SystemExit(
                    f"status label {status.turn_source!r} producer changed "
                    f"at {offset:#x}: {word:#010x}")
            struct.pack_into("<I", out, offset,
                             (word & 0xFFFF0000) | turn_slots[0])
            written, = struct.unpack_from("<I", out, offset)
            if written != (word & 0xFFFF0000) | turn_slots[0]:
                raise SystemExit(
                    f"status label {status.turn_source!r} failed write-back")
        status_report.append({
            "source": status.turn_source,
            "target": "".join(turn_cells),
            "source_slots": [status.turn_source_base + index
                             for index in range(len(turn_cells))],
            "target_slots": list(turn_slots),
            "immediate_offsets": list(status.turn_immediate_offsets),
        })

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

    for unit, source in encoding.items():
        offset = converter.cell_offset(source, text_address)
        low = out[offset]
        if unit in class_units:
            slot = slots[unit]
            if slot > plane.SINGLE_MAX:
                raise SystemExit(
                    f"class unit {unit!r} uses slot {slot}; shared converter "
                    f"cells require a slot <= {plane.SINGLE_MAX}")
            low = slot
        struct.pack_into("<H", out, offset, low | (small_slots[unit] << 8))
    # The converter consumes only rewritten class-pool bytes. Read the plane
    # slot from the low half of the shared cell; its high half belongs to 8x8.
    lookup_offset = _file_offset(converter.lookup_load, text_address)
    lookup_word, = struct.unpack_from("<I", exe, lookup_offset)
    if lookup_word != 0x94430000:                    # lhu v1,0(v0)
        raise SystemExit(
            f"converter lookup changed at {converter.lookup_load:#x}: "
            f"{lookup_word:#010x}")
    struct.pack_into("<I", out, lookup_offset, 0x90430000)  # lbu v1,0(v0)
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

    # Native opening/ending labels use the original special branches except
    # for 0xA8 in ENDING. Preserve that one default result in the high byte.
    for raw in preserved_raw:
        for source in raw:
            if (converter.low <= source <= converter.high
                    and source not in layout.small_intercepted):
                offset = converter.cell_offset(source, text_address)
                out[offset + 1] = (source - 0x35) & 0xFF
    hooks = _patch_decoder_hooks(
        out, exe, text_address, text_size, layout, converter.table + 1)

    # Source bytes allocated to translated labels must take the patched default
    # branch in all three decoder families, never a release-specific shortcut.
    for unit, source in encoding.items():
        if not converter.low <= source <= converter.high:
            raise SystemExit(f"source {source:#x} for {unit!r} is outside converter")
        if source in converter.reserved or source in layout.small_intercepted:
            raise SystemExit(f"source {source:#x} for {unit!r} is intercepted")
        offset = converter.cell_offset(source, text_address)
        if out[offset + 1] != small_slots[unit]:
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

    glyph_codes = {(unit, 1): slot for unit, slot in small_slots.items()
                   if unit in small_units and unit != " "}
    glyph_codes.update(styled_slots)
    glyph_codes.update(status_slots)
    if status is not None and status_cells:
        glyph_codes.update({
            (cell, status.ink): slot
            for cell, slot in zip(status_cells[status.turn_source], turn_slots)
        })
    extra_glyphs = [((cell, label.custom_ink), slot)
                   for label in layout.static_small_labels if label.source in sequential_slots
                   for cell, slot in zip(static_cells[label.source], sequential_slots[label.source])
                   if slot not in glyph_codes.values()]
    drawn_small_slots = set(glyph_codes.values()) | {slot for _, slot in extra_glyphs}
    small_payload, packed_before, packed_after = _patch_small_font(
        archive, layout, glyph_codes, lang, extra_glyphs)
    battle_payload, battle_before, battle_after, battle_slots = \
        _patch_battle_small_font(
            archive, layout, encoding, class_units, lang)
    for unit in class_units:
        if battle_slots[unit] != _native_small_slot(encoding[unit]):
            raise SystemExit(f"battle small-font lookup failed for {unit!r}")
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
        "private_glyphs": len(drawn_small_slots),
        "glyph_range": ([min(drawn_small_slots), max(drawn_small_slots)]
                        if drawn_small_slots else []),
        "reclaimable_small_font_slots": sorted(layout.small_reclaimable_slots),
        "reclaimed_small_font_slots": sorted(
            drawn_small_slots & layout.small_reclaimable_slots),
        "decoder_hooks": hooks,
        "preserved_small_font_labels": preserved,
        "static_small_font_labels": static_report,
        "status_small_font_labels": status_report,
        "small_font_asset": layout.small_font_asset,
        "small_font_packed_before": packed_before,
        "small_font_packed_after": packed_after,
        "battle_small_font_asset": layout.battle_small_font_asset,
        "battle_small_font_decoder": layout.battle_small_font_decoder,
        "battle_small_font_glyphs": len(battle_slots),
        "battle_small_font_slots": sorted(battle_slots.values()),
        "battle_small_font_protected_slots": sorted(
            layout.battle_small_font_protected),
        "battle_small_font_packed_before": battle_before,
        "battle_small_font_packed_after": battle_after,
    }
    return bytes(out), {
        layout.small_font_asset: small_payload,
        layout.battle_small_font_asset: battle_payload,
    }, report
