#!/usr/bin/env python3
"""Translate the executable's class names for the 12x12 plane.

The unit card does not draw its class with the small font. It reads a
half-width string out of the pool at `0x8007a4cc`, converts it at
`0x800168e8` into script codes, and hands those to the same interpreter the
dialogue uses, which lands on the `FONT.DAT` plane. So a translation belongs
in that converter, not in a small-font decoder.

The converter is mostly a lookup: for a source byte in `0x3A..0xB0` it reads a
`u16` at `0x80077eb8 + byte * 2` and adds ten, and the result is a script code.
That makes the mapping from source byte to plane slot pure data — no
instruction is patched here at all. Every byte in that range except `0x47` is
unused by both original corpora, so 73 are free for Russian.

Two limits shape the encoding. A converter value up to `0xEC` is the plane slot
itself; from `0xF6` up the code leaves as two bytes and the interpreter
recovers `(first - 0xF7) * 0xFF + second + 0xEC`, so slots `237..490` cannot be
reached at all. `l12_font_slots` keeps the class alphabet out of that hole.
"""
from __future__ import annotations

import csv
import struct
from pathlib import Path

EXE_HEADER = 0x800
TABLE = 0x80077EB8          # u16 converter table, indexed by source byte
TABLE_LOW, TABLE_HIGH = 0x3A, 0xB0
RESERVED_SOURCE = {0x47}    # the original corpus uses this one
SINGLE_MAX = 0xEC           # a value up to this is the slot itself
ESCAPE_MIN = 0xF6           # from this up the code leaves as two bytes


def converter_value(slot: int) -> int | None:
    """The u16 the table must hold for the interpreter to return `slot`.

    A two-byte code may not have `0x00` as its second byte. The interpreter
    itself would cope — it reads that byte as data — but `0x800395c0` copies
    the converted string onward until a NUL, so an embedded zero truncates the
    name there. Where a slot has two encodings the other one is used; where it
    has only the zero-tailed one the slot is unusable.
    """
    if slot <= SINGLE_MAX:
        return slot
    for high in range(1, 9):
        low = slot - 0xEC - high * 0xFF
        if not 0 <= low <= 0xFF:
            continue
        if low == 0:
            continue
        value = ((high << 8) | low) - 0xA
        if value >= ESCAPE_MIN:
            return value
    return None


FIELD_CELLS = 10            # the card's class field, measured from a dump


def pack_names(lang, exe: bytes, release, game: str) -> list[str]:
    """The class names this pack will actually show, resolved like the build.

    Resolved against the executable rather than read out of the pack's files,
    because `names.csv` holds the canonical term for everything - characters
    and items included - while a class card shows the shortened form. Taking
    the files alone would pull in names no class ever displays.
    """
    from langrisser import l12_classes as base

    text_address = struct.unpack_from("<I", exe, 0x18)[0]
    layout = base.load_layout(release, game)
    sources, _ = base._source_strings(exe, text_address, layout)
    return [t for t in base._target_strings(sources, lang) if t]


def tile(text: str, pairs: set[str]) -> list[str]:
    """Split a name into cells, taking a pair wherever one is available."""
    out, i = [], 0
    while i < len(text):
        if i + 1 < len(text) and text[i:i + 2] in pairs:
            out.append(text[i:i + 2])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return out


def choose_pairs(names: list[str], field: int = FIELD_CELLS) -> set[str]:
    """The fewest letter pairs that bring every name inside the field.

    A pair costs a plane slot and a source byte, so only names that overflow
    contribute candidates, and only the pair that fixes the most of them at a
    time is taken. Ten are enough for both games.
    """
    from collections import Counter

    over = [n for n in names if len(n) > field]
    pairs: set[str] = set()
    while True:
        bad = [n for n in over if len(tile(n, pairs)) > field]
        if not bad:
            return pairs
        counts: Counter[str] = Counter()
        for name in bad:
            cells = tile(name, pairs)
            for a, b in zip(cells, cells[1:]):
                if len(a) == 1 and len(b) == 1:
                    counts[a + b] += 1
        if not counts:
            raise SystemExit(
                f"cannot bring {bad[0]!r} inside {field} cells with pairs")
        pairs.add(counts.most_common(1)[0][0])


def class_units(lang, exe: bytes, release, game: str,
                field: int = FIELD_CELLS) -> tuple[set[str], set[str]]:
    """(single characters, pairs) the class names need."""
    names = pack_names(lang, exe, release, game)
    pairs = choose_pairs(names, field)
    singles: set[str] = set()
    for name in names:
        singles |= {c for c in tile(name, pairs) if len(c) == 1}
    return singles, pairs


def read_slots(path: Path) -> dict[str, int]:
    slots: dict[str, int] = {}
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            char = row["char"]
            if char and char not in slots:
                slots[char] = int(row["index_dec"])
    return slots


def free_source_bytes() -> list[int]:
    return [b for b in range(TABLE_LOW, TABLE_HIGH + 1)
            if b not in RESERVED_SOURCE]


def assign(symbols: list[str], slots: dict[str, int]) -> dict[str, int]:
    """Source byte per symbol, checked against the converter's reach."""
    free = free_source_bytes()
    if len(symbols) > len(free):
        raise SystemExit(
            f"{len(symbols)} class symbols need a source byte; {len(free)} are "
            f"free in {TABLE_LOW:#x}..{TABLE_HIGH:#x}")
    out: dict[str, int] = {}
    for symbol, byte in zip(symbols, free):
        slot = slots.get(symbol)
        if slot is None:
            raise SystemExit(f"class symbol {symbol!r} has no plane slot")
        if converter_value(slot) is None:
            raise SystemExit(
                f"class symbol {symbol!r} sits at slot {slot}, which the "
                f"converter cannot reach; the allocator must keep the class "
                f"alphabet out of 237..490")
        out[symbol] = byte
    return out


def patch_table(out: bytearray, text_address: int, encoding: dict[str, int],
                slots: dict[str, int]) -> int:
    for symbol, byte in encoding.items():
        value = converter_value(slots[symbol])
        offset = TABLE - text_address + EXE_HEADER + byte * 2
        struct.pack_into("<H", out, offset, value)
    return len(encoding)


def patch_classes(exe: bytes, release, game: str, lang, assignments: Path):
    """Translate the class pool for the plane path. Data only, no code."""
    from langrisser import l12_classes as base

    out = bytearray(exe)
    text_address = struct.unpack_from("<I", exe, 0x18)[0]
    layout = base.load_layout(release, game)
    sources, pointers = base._source_strings(exe, text_address, layout)
    targets = base._target_strings(sources, lang)
    slots = read_slots(assignments)
    _, pairs = class_units(lang, exe, release, game)
    units = sorted({u for t in targets for u in tile(t, pairs)})
    encoding = assign(units, slots)

    celled = {t: tile(t, pairs) for t in set(targets)}
    over = [t for t, cells in celled.items() if len(cells) > FIELD_CELLS]
    if over:
        raise SystemExit(
            f"{len(over)} class names still exceed {FIELD_CELLS} cells, "
            f"longest {max(over, key=lambda t: len(celled[t]))!r}")
    encoded = {t: bytes(encoding[u] for u in cells) + b"\0"
               for t, cells in celled.items()}
    locations = base._pack_encoded(out, encoded, text_address, layout)
    for index, target in enumerate(targets):
        struct.pack_into("<I", out, layout.pointer_table + index * 4,
                         locations[target])
    for index, target in enumerate(targets):
        address, = struct.unpack_from("<I", out,
                                      layout.pointer_table + index * 4)
        offset = base._file_offset(address, text_address)
        expected = encoded[target]
        if out[offset:offset + len(expected)] != expected:
            raise SystemExit(f"class {index} failed the pool round trip")
    written = patch_table(out, text_address, encoding, slots)

    longest = max((len(celled[t]) for t in set(targets)), default=0)
    return bytes(out), {
        "translated": True,
        "scheme": "converter table 0x80077eb8, plane path",
        "units": len(units),
        "pairs": sorted(pairs),
        "table_entries_written": written,
        "unique_strings": len({t for t in targets if t}),
        "longest_name_cells": longest,
        "source_byte_range": f"{TABLE_LOW:#x}..{TABLE_HIGH:#x} minus 0x47",
    }
