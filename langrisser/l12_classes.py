#!/usr/bin/env python3
"""Read, pack and re-point the L1/L2 executable class pool.

A 255-entry pointer table in each executable holds NUL-terminated JIS X 0201
strings. This module owns the pool itself — the release layout, the pointers,
the string regions and the packing — and nothing about how the strings are
drawn, because they are drawn more than one way.

`l12_class_plane` owns the renderer the unit card uses: the pool byte goes
through the converter and lands on the 12x12 `FONT.DAT` plane, not on the 8x8
font in IMG.DAT asset 0.

What remains here of the small-font scheme — `_patch_decoders`, `_alphabet`,
`_patch_small_font`, and the private alphabet in the blank range `0xAE..0xFF`
— is **not** the card's path and is not run by the build. It is retained only
as a quarantined prototype: it patches two of the three decoders globally and
does not preserve other pools which share them, so it must not be enabled or
treated as the implementation for the hire and equipment screens. See
`work/l1-2/PLAN.md`.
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
EXPECTED_LOW_MAP = 0x2484FFE2   # addiu a0, a0, -0x1e
EXPECTED_HIGH_MAP = 0x2484FFCB  # addiu a0, a0, -0x35
TARGET_LOW_MAP = 0x248400AD     # 0x01..0x34 -> glyph 0xAE..0xE1
VISUAL_ALIASES = {
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y",
    "х": "x",
}


def _integer(value: object) -> int:
    return int(str(value), 0)


@dataclass(frozen=True)
class ClassLayout:
    pointer_table: int
    pointer_count: int
    string_regions: tuple[tuple[int, int], ...]
    decoders: tuple[tuple[int, int], ...]
    small_font_asset: int
    first_free: int
    last_free: int
    converter: int
    table_live: tuple[tuple[int, int], ...]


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
        decoders=tuple(
            (_integer(low), _integer(high))
            for low, high in raw["class_decoders"]
        ),
        small_font_asset=int(raw["small_font_asset"]),
        first_free=_integer(raw["small_font_first_free"]),
        last_free=_integer(raw["small_font_last_free"]),
        converter=_integer(raw["class_converter"]),
        table_live=tuple(
            (_integer(start), _integer(end))
            for start, end in raw["class_converter_live"]
        ),
    )


def _read_names(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as fh:
        return {
            unicodedata.normalize("NFKC", row["jp"]): row["text"]
            for row in csv.DictReader(fh)
            if row.get("jp") and row.get("text")
        }


def _read_overrides(path: Path) -> dict[str, str]:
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
            if not target or len(target) > MAX_CLASS_CELLS:
                raise SystemExit(
                    f"{path}:{line_no}: class name must occupy 1..{MAX_CLASS_CELLS} "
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


def _alphabet(targets: list[str], layout: ClassLayout
              ) -> tuple[dict[str, int], dict[str, int]]:
    chars = sorted(set("".join(targets)))
    direct = {
        ch: ord(VISUAL_ALIASES.get(ch, ch))
        for ch in chars
        if ch in VISUAL_ALIASES or ch == " "
    }
    custom = [ch for ch in chars if ch not in direct]
    # 0x20 is handled as a native space before the patched arithmetic.
    source_codes = [code for code in range(0x01, 0x35) if code != 0x20]
    glyph_codes = [code + 0xAD for code in source_codes]
    if glyph_codes and max(glyph_codes) > layout.last_free:
        raise SystemExit("class decoder range exceeds the free glyph range")
    if len(custom) > len(source_codes):
        raise SystemExit(
            f"class alphabet needs {len(custom)} private glyphs; decoder provides "
            f"{len(source_codes)}")
    encoded = dict(direct)
    encoded.update({ch: source_codes[i] for i, ch in enumerate(custom)})
    return encoded, {ch: glyph_codes[i] for i, ch in enumerate(custom)}


def _pack_strings(out: bytearray, targets: list[str], encoding: dict[str, int],
                  text_address: int, layout: ClassLayout) -> dict[str, int]:
    encoded = {
        text: bytes(encoding[ch] for ch in text) + b"\0"
        for text in set(targets)
    }
    return _pack_encoded(out, encoded, text_address, layout)


def _pack_encoded(out: bytearray, encoded: dict[str, bytes],
                  text_address: int, layout: ClassLayout) -> dict[str, int]:
    """Lay already-encoded strings into the pool's regions, longest first."""
    remaining = [end - start for start, end in layout.string_regions]
    cursors = [start for start, _ in layout.string_regions]
    locations: dict[str, int] = {}
    for text, payload in sorted(encoded.items(),
                                key=lambda item: (-len(item[1]), item[0])):
        choices = [i for i, free in enumerate(remaining) if len(payload) <= free]
        if not choices:
            needed = sum(len(value) for value in encoded.values())
            capacity = sum(end - start for start, end in layout.string_regions)
            raise SystemExit(
                f"translated class pool does not fit: {needed} bytes in "
                f"{capacity} bytes across fixed regions")
        region = min(choices, key=lambda i: remaining[i] - len(payload))
        offset = cursors[region]
        out[offset:offset + len(payload)] = payload
        cursors[region] += len(payload)
        remaining[region] -= len(payload)
        locations[text] = text_address + offset - EXE_HEADER
    for cursor, (_, end) in zip(cursors, layout.string_regions):
        out[cursor:end] = bytes(end - cursor)
    return locations


def _patch_decoders(out: bytearray, text_address: int,
                    layout: ClassLayout) -> list[int]:
    changed: list[int] = []
    for low_address, high_address in layout.decoders:
        for address, expected, replacement in (
                (low_address, EXPECTED_LOW_MAP, TARGET_LOW_MAP),
                (high_address, EXPECTED_HIGH_MAP, EXPECTED_HIGH_MAP)):
            offset = _file_offset(address, text_address)
            actual, = struct.unpack_from("<I", out, offset)
            if actual != expected:
                raise SystemExit(
                    f"class decoder signature mismatch at {address:#x}: "
                    f"{actual:#010x} != {expected:#010x}")
            if replacement != expected:
                struct.pack_into("<I", out, offset, replacement)
                changed.append(offset)
    return changed


def _small_glyph(ch: str, font: ImageFont.FreeTypeFont) -> Image.Image:
    glyph = Image.new("P", (8, 8), 0)
    mask = Image.new("L", (8, 8), 255)
    draw = ImageDraw.Draw(mask)
    bbox = draw.textbbox((0, 0), ch, font=font)
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((8 - width) // 2 - bbox[0], 8 - height - bbox[1]),
              ch, font=font, fill=0)
    mask = mask.point(lambda value: 255 if value < 140 else 0)
    glyph.paste(1, mask=mask)
    return glyph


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
    for ch, code in glyph_codes.items():
        x, y = (code & 0x0F) * 8, (code >> 4) * 8
        original = image.crop((x, y, x + 8, y + 8))
        if any(original.getdata()):
            raise SystemExit(f"small-font glyph {code:#04x} is not blank")
        image.paste(_small_glyph(ch, font), (x, y))
    payload = imgdat.lz_compress(imgdat.lz_replace_pixels(
        expanded, imgdat.lz_bitmap_pixels(image, width, height)))
    rebuilt = imgdat.patch_img_in_place(
        archive, {layout.small_font_asset: payload})
    if rebuilt is None:
        raise SystemExit(
            f"small-font asset grew to {len(payload)} bytes and no longer fits "
            f"its {entry.size}-byte in-place allocation")
    return rebuilt, len(packed), len(payload)


def patch_classes(exe: bytes, archive: bytes, release: ReleasePack, game: str,
                  lang: LanguagePack) -> tuple[bytes, bytes, dict[str, object]]:
    """Return EXE/IMG with the translated class pool and private alphabet."""
    layout = load_layout(release, game)
    out = bytearray(exe)
    text_address, text_size = struct.unpack_from("<II", out, 0x18)
    if EXE_HEADER + text_size > len(out):
        raise SystemExit("PS-X EXE text range extends past the file")
    sources, _ = _source_strings(exe, text_address, layout)
    targets = _target_strings(sources, lang)
    source_codes, glyph_codes = _alphabet(targets, layout)
    locations = _pack_strings(out, targets, source_codes, text_address, layout)
    for index, target in enumerate(targets):
        struct.pack_into("<I", out, layout.pointer_table + index * 4,
                         locations[target])
    for index, target in enumerate(targets):
        address, = struct.unpack_from("<I", out,
                                      layout.pointer_table + index * 4)
        offset = _file_offset(address, text_address)
        expected = bytes(source_codes[ch] for ch in target) + b"\0"
        if out[offset:offset + len(expected)] != expected:
            raise SystemExit(f"class {index} failed the encoded-pool round trip")
    decoder_offsets = _patch_decoders(out, text_address, layout)
    rebuilt, packed_before, packed_after = _patch_small_font(
        archive, layout, glyph_codes, lang)
    report = {
        "class_pointer_table": layout.pointer_table,
        "class_records": layout.pointer_count,
        "unique_source_names": len(set(sources)),
        "unique_target_names": len(set(targets)),
        "string_bytes": sum(len(text) + 1 for text in set(targets)),
        "string_capacity": sum(end - start for start, end in layout.string_regions),
        "alphabet_characters": len(set("".join(targets))),
        "private_glyphs": len(glyph_codes),
        "glyph_range": ([min(glyph_codes.values()), max(glyph_codes.values())]
                        if glyph_codes else []),
        "decoder_file_offsets": decoder_offsets,
        "small_font_asset": layout.small_font_asset,
        "small_font_packed_before": packed_before,
        "small_font_packed_after": packed_after,
    }
    return bytes(out), rebuilt, report
