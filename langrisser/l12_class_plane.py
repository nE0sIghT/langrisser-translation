#!/usr/bin/env python3
"""Translate the executable's class names for the 12x12 plane.

The unit card does not draw its class with the small font. It reads a
half-width string out of the class pool, converts it into script codes, and
hands those to the same interpreter the dialogue uses, which lands on the
`FONT.DAT` plane. So a translation belongs in that converter, not in a
small-font decoder.

The converter is mostly a lookup: for a source byte in `0x3A..0xB0` it reads a
`u16` from a table indexed by that byte and adds ten, and the result is a
script code. That makes the mapping from source byte to plane slot pure data —
no instruction is patched here at all.

Where that table is, and which of its cells the code answers for before ever
reading it, is **read out of each executable** by `read_converter`: the two
games share a design but not an address, and the tables sit `0x1b00` apart.
Nothing here may be inferred from the other game. What the layout file supplies
is the converter's address and the spans inside its table that other code
reads; both are checked against the binary before a byte is written.

Two limits shape the encoding. A converter value up to `0xEC` is the plane slot
itself; from `0xF6` up the code leaves as two bytes and the interpreter
recovers `(first - 0xF7) * 0xFF + second + 0xEC`, so slots `237..490` cannot be
reached at all. `l12_font_slots` keeps the class alphabet out of that hole.
"""
from __future__ import annotations

import csv
import itertools
import re
import struct
from dataclasses import dataclass
from pathlib import Path

EXE_HEADER = 0x800
SINGLE_MAX = 0xEC           # a value up to this is the slot itself
ESCAPE_MIN = 0xF6           # from this up the code leaves as two bytes
ESCAPE_LEAD = 0xF7          # the lead byte the converter emits for those
GLYPH_FIRST = 0x0A          # the constant the converter adds to every value


@dataclass(frozen=True)
class Converter:
    """One game's pool-byte converter, as its own instructions describe it."""

    address: int
    table: int
    low: int
    high: int
    intercepted: frozenset[int]
    live: tuple[tuple[int, int], ...]

    @property
    def reserved(self) -> frozenset[int]:
        """Source bytes whose table cell this build may not write.

        Two kinds. A byte the code answers for before reaching the table -
        `0x47` in Langrisser I - would ignore whatever the cell holds. And a
        cell that overlaps data another function reads is not the converter's
        to give away: in both games two arrays of eight `u16` ending in the
        sentinel `0x7fff` sit inside the table's span and are block-copied out
        with `lwl`/`lwr` from outside the converter.

        The voicing tables the converter itself carries are *not* reserved.
        They are only read for a source byte of `0xB1` or more followed by
        `0xDE`/`0xDF`, and every byte this module writes into the pool is a
        table index of `high` or less, which `drawn_slots` enforces.
        """
        out = set(self.intercepted)
        for start, end in self.live:
            first = (start - self.table) // 2
            last = (end - 1 - self.table) // 2
            out.update(range(first, last + 1))
        return frozenset(b for b in out if self.low <= b <= self.high)

    def free_source_bytes(self) -> list[int]:
        return [b for b in range(self.low, self.high + 1)
                if b not in self.reserved]

    def cell_offset(self, byte: int, text_address: int) -> int:
        return self.table - text_address + EXE_HEADER + byte * 2


def _reg_pairs(words: list[int]) -> dict[int, int]:
    """Every `lui rX, hi` / `addiu rX, rX, lo` address the run builds."""
    pending: dict[int, int] = {}
    built: dict[int, int] = {}
    for word in words:
        op, rs, rt = word >> 26, (word >> 21) & 31, (word >> 16) & 31
        low = word & 0xFFFF
        if op == 0x0F:
            pending[rt] = low
            continue
        if op == 0x09 and rs == rt and rt in pending:
            offset = low - 0x10000 if low & 0x8000 else low
            built[rt] = (pending.pop(rt) << 16) + offset
    return built


def read_converter(exe: bytes, text_address: int, address: int,
                   live: tuple[tuple[int, int], ...]) -> Converter:
    """Decode one game's converter rather than assuming the other game's.

    Everything the encoder needs is in the instructions: the table's address is
    an `lui`/`addiu` pair, its range is the two `sltiu` bounds the routine
    tests the source byte against, and a byte the routine answers for itself is
    an `addiu $v0, $zero, imm` that a `bne` compares the source byte with. The
    scan stops at the `andi $a2, $v1, 0xffff` that ends the lookup.

    Anything that does not decode this way stops the build: writing a table
    this file has not recognised is how Langrisser II came to have 180 bytes of
    unrelated data overwritten while its real table went untouched.
    """
    start = address - text_address + EXE_HEADER
    words: list[int] = []
    for index in range(96):
        word, = struct.unpack_from("<I", exe, start + index * 4)
        if word == 0x3066FFFF:                      # andi $a2, $v1, 0xffff
            break
        words.append(word)
    else:
        raise SystemExit(f"converter at {address:#x} does not end in a lookup")

    bounds = sorted(word & 0xFFFF for word in words
                    if word >> 26 == 0x0B and (word >> 21) & 31 == 6)
    constants = {word & 0xFFFF for word in words
                 if word >> 16 == 0x2402}      # addiu $v0, $zero, imm
    built = _reg_pairs(words)
    if len(bounds) < 2 or 0x2463000A not in words:   # addiu $v1, $v1, 0xa
        raise SystemExit(
            f"converter at {address:#x} is not the pool converter: "
            f"bounds {bounds}, no +{GLYPH_FIRST:#x} step")

    low, high = bounds[0], bounds[1] - 1
    # The table is the base the indexed `lhu` reads through: the routine
    # doubles the source byte, adds a base register, and loads at offset zero.
    table = None
    for index, word in enumerate(words):
        if (word >> 26) != 0x25 or (word & 0xFFFF) != 0:      # lhu rt, 0(rs)
            continue
        base = (word >> 21) & 31
        previous = words[index - 1]
        if previous >> 26 or previous & 0x3F != 0x21:          # addu rd,rs,rt
            continue
        source = (previous >> 16) & 31
        if source in built and (previous >> 11) & 31 == base:
            table = built[source]
    if table is None:
        raise SystemExit(f"converter at {address:#x} has no indexed u16 table")

    for span_start, span_end in live:
        if not table <= span_start < span_end <= table + (high + 1) * 2:
            raise SystemExit(
                f"live span {span_start:#x}..{span_end:#x} is not inside the "
                f"converter table at {table:#x}")
    return Converter(address=address, table=table, low=low, high=high,
                     intercepted=frozenset(c for c in constants
                                           if low <= c <= high),
                     live=tuple(live))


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


def _words(text: str) -> list[str]:
    """The name split into words and the separators between them."""
    return [part for part in re.split(r"([ -])", text) if part]


def _cells(parts: list[str], paired: frozenset[int]) -> list[str]:
    out: list[str] = []
    for index, part in enumerate(parts):
        if index in paired:
            out += [part[i:i + 2] for i in range(0, len(part), 2)]
        else:
            out += list(part)
    return out


def _layouts(text: str, field: int) -> list[tuple[int, list[str]]]:
    """Every way to fit the name inside the field, fewest paired words first.

    A word is drawn either wholly in pair cells or wholly in single ones —
    never both — so a label never mixes the two densities inside a word. That
    restricts pairing to words of even length; a separator is always its own
    single cell, which is why `Мастер меча` can pair `Мастер` alone.
    """
    parts = _words(text)
    pairable = [i for i, part in enumerate(parts)
                if len(part) > 1 and len(part) % 2 == 0]
    out = []
    for count in range(len(pairable) + 1):
        for combo in itertools.combinations(pairable, count):
            cells = _cells(parts, frozenset(combo))
            if len(cells) <= field:
                out.append((count, cells))
    return out


def plan_cells(names: list[str],
               field: int = FIELD_CELLS) -> dict[str, list[str]]:
    """How each name is split into cells, chosen to share pairs between names.

    Every pair costs a plane slot and a source byte, so a name that overflows
    takes the layout that introduces the fewest new pairs, then the fewest
    paired words. A first pass collects the pairs the corpus wants and a second
    re-plans every name against them, so a name is never left holding a pair
    another name has since made cheaper.
    """
    ordered = sorted(set(names))
    stuck = [name for name in ordered if not _layouts(name, field)]
    if stuck:
        raise SystemExit(
            f"{len(stuck)} class names cannot fill {field} cells a word at a "
            f"time: {', '.join(repr(n) for n in stuck)}. Shorten them to "
            f"{field} characters in class_names.tsv, or to an even-length word")

    plan: dict[str, list[str]] = {}
    pairs: set[str] = set()
    for _ in range(2):
        for name in ordered:
            _, cells = min(
                _layouts(name, field),
                key=lambda option: (len({c for c in option[1] if len(c) == 2}
                                        - pairs), option[0]))
            plan[name] = cells
            pairs |= {c for c in cells if len(c) == 2}
    return plan


def class_units(lang, exe: bytes, release, game: str,
                field: int = FIELD_CELLS) -> tuple[set[str], set[str]]:
    """(single characters, pairs) the class names need."""
    plan = plan_cells(pack_names(lang, exe, release, game), field)
    cells = {c for name in plan.values() for c in name}
    return ({c for c in cells if len(c) == 1},
            {c for c in cells if len(c) == 2})


def read_slots(path: Path) -> dict[str, int]:
    slots: dict[str, int] = {}
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            char = row["char"]
            if char and char not in slots:
                slots[char] = int(row["index_dec"])
    return slots


def assign(symbols: list[str], slots: dict[str, int],
           converter: Converter) -> dict[str, int]:
    """Source byte per symbol, checked against the converter's reach."""
    free = converter.free_source_bytes()
    if len(symbols) > len(free):
        raise SystemExit(
            f"{len(symbols)} class symbols need a source byte; {len(free)} are "
            f"free in {converter.low:#x}..{converter.high:#x}")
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
                slots: dict[str, int], converter: Converter) -> int:
    for symbol, byte in encoding.items():
        value = converter_value(slots[symbol])
        struct.pack_into("<H", out, converter.cell_offset(byte, text_address),
                         value)
    return len(encoding)


def drawn_slots(pool: bytes, exe: bytes, text_address: int,
                converter: Converter) -> list[int]:
    """The plane slots one encoded pool string ends up drawing.

    The converter's own arithmetic, then the interpreter's: a value under
    `0x100` is one byte and names slot `value - 0xa`, and a larger one leaves
    as a lead byte and a low byte that the interpreter turns back into
    `236 + (lead - 0xf7) * 255 + low`. Running it on the executable this build
    just wrote is what proves the table reaches the glyphs the names were
    planned in, for each game separately.
    """
    out: list[int] = []
    for byte in pool:
        if not converter.low <= byte <= converter.high:
            raise SystemExit(f"pool byte {byte:#x} is outside the table")
        if byte in converter.reserved:
            raise SystemExit(f"pool byte {byte:#x} indexes a reserved cell")
        cell, = struct.unpack_from(
            "<H", exe, converter.cell_offset(byte, text_address))
        value = cell + GLYPH_FIRST
        if value < 0x100:
            out.append(value - GLYPH_FIRST)
        else:
            lead = (value >> 8) + ESCAPE_LEAD
            out.append(236 + (lead - ESCAPE_LEAD) * 255 + (value & 0xFF))
    return out


SENTINEL = 0x7FFF       # closes the second array in a live span


# A frame slot is recognised by a word-aligned access or by having its address
# taken at a word-aligned offset. Both conditions are needed. `sb` at `sp+0x11`
# is the converted string being written a character at a time, inside the very
# buffer being measured; and `addiu $v1, $sp, 0x11` in `0x800395c0` is a
# pointer one byte into that same buffer, where the routine leaves room for the
# control byte it puts in front of the name. Neither bounds anything.
OBJECT_OPS = (0x23, 0x2B)                       # lw, sw
OBJECT_ALIGN = 4


def _written_register(word: int) -> int | None:
    """Which general register an instruction leaves a new value in, if any.

    Over-reporting is safe here — it only forgets a stack offset that was still
    valid — but a wrong answer in the other direction keeps a stale one, so the
    branch and coprocessor forms are spelled out rather than falling through to
    "an `rt`-shaped instruction writes `rt`".
    """
    op = word >> 26
    if op == 0:                                     # SPECIAL
        if word & 0x3F in (0x08, 0x0C, 0x0D, 0x11, 0x13,
                           0x18, 0x19, 0x1A, 0x1B):
            return None                             # no general-register result
        return (word >> 11) & 31
    if op == 1:                                     # REGIMM: only the linking
        return 31 if (word >> 16) & 0x1E == 0x10 else None    # forms write $ra
    if op == 0x03:
        return 31                                   # jal
    if op in (0x02, 0x04, 0x05, 0x06, 0x07) or 0x28 <= op <= 0x2E:
        return None                                 # jumps, branches, stores
    if op in (0x10, 0x11, 0x12, 0x13):              # COP0..COP3
        # Only the moves out of the coprocessor write a general register.
        return (word >> 16) & 31 if (word >> 21) & 31 in (0, 2) else None
    if op in (0x31, 0x32, 0x33, 0x39, 0x3A, 0x3B):
        return None                                 # coprocessor loads/stores
    return (word >> 16) & 31


def buffer_sites(exe: bytes, text_address: int,
                 converter: int) -> list[dict[str, int]]:
    """Every destination a caller gives the converter, and how big it is.

    The converter writes into a buffer its caller supplies and bounds-checks
    nothing, so this is the only thing between a long name and the caller's
    other locals. It is **derived, not recorded**: a figure measured once for
    one game and written down is the kind of claim that was already wrong about
    the converter's own address, and a minimum alone hides which site moved, so
    every site is reported.

    Every caller reaches the converter through one wrapper. For each call site
    the stack offset in `$a1` is followed forward from the function's entry —
    `addiu rX, $sp, n` and register copies, with any other write to a register
    dropping what was known about it — and the buffer runs from that offset to
    the next stack offset **the whole function** touches, not just the part
    before the call. A site that does not resolve stops the build.

    What this is not: a proof. It models one function at a time, it trusts
    `call_graph`'s idea of where a function begins and ends, a local reached
    only through a pointer built elsewhere would not appear in the offsets it
    collects, and a local narrower than a word sitting directly above a buffer
    would be read as part of it. It is a check that the numbers this build relies on
    still hold in the executable in front of it.
    """
    from langrisser.l12_uistrings import call_graph, enclosing

    text_size = struct.unpack_from("<I", exe, 0x1C)[0]
    words = struct.unpack_from(f"<{text_size // 4}I", exe, EXE_HEADER)
    starts, _ = call_graph(exe, text_address, text_size)

    def target(index: int) -> int:
        return (((text_address + index * 4 + 4) & 0xF0000000)
                | ((words[index] & 0x3FFFFFF) << 2))

    jals = [text_address + i * 4 for i, word in enumerate(words)
            if word >> 26 == 3 and target(i) == converter]
    if len(jals) != 1:
        raise SystemExit(f"{len(jals)} calls to the converter {converter:#x}, "
                         f"expected one wrapper")
    wrapper = enclosing(starts, jals[0])
    sites = [text_address + i * 4 for i, word in enumerate(words)
             if word >> 26 == 3 and target(i) == wrapper]
    if not sites:
        raise SystemExit(f"nothing calls the pool wrapper {wrapper:#x}")

    out: list[dict[str, int]] = []
    for site in sites:
        function = enclosing(starts, site)
        after = starts.index(function) + 1
        end = starts[after] if after < len(starts) else text_address + text_size

        touched: set[int] = set()
        for address in range(function, end, 4):
            word = words[(address - text_address) // 4]
            op, rs = word >> 26, (word >> 21) & 31
            if word & (OBJECT_ALIGN - 1):
                continue
            if rs == 29 and (op in OBJECT_OPS or (op == 0x09 and
                                                  (word >> 16) & 31 != 29)):
                touched.add(word & 0xFFFF)

        frame: dict[int, int] = {29: 0}
        for address in range(function, min(site + 8, end), 4):
            word = words[(address - text_address) // 4]
            op, rs, rt, rd = (word >> 26, (word >> 21) & 31,
                              (word >> 16) & 31, (word >> 11) & 31)
            if op == 0x09 and rs == 29 and rt != 29:       # addiu rX, $sp, n
                frame[rt] = word & 0xFFFF
                continue
            if op == 0 and word & 0x3F == 0x21:            # addu rd, rs, rt
                source = rs if rt == 0 else rt if rs == 0 else None
                if source is not None and source in frame and rd != 29:
                    frame[rd] = frame[source]
                    continue
            written = _written_register(word)
            if written is not None and written != 29:
                frame.pop(written, None)

        buffer = frame.get(5)                              # $a1, the destination
        above = [o for o in sorted(touched) if buffer is not None and o > buffer]
        if buffer is None or not above:
            raise SystemExit(
                f"the destination of the converter call at {site:#x} does not "
                f"resolve to a stack buffer; its capacity is unknown")
        out.append({"site": site, "function": function, "buffer": buffer,
                    "next": above[0], "capacity": above[0] - buffer})
    return out


def check_live_spans(exe: bytes, text_address: int,
                     converter: Converter) -> None:
    """Refuse a live span this executable does not agree with, at both ends.

    The spans are the reason a sixth of the table is off limits, so a wrong one
    costs cells at best and corrupts data at worst — and a length is as easy to
    get wrong as an address. Both ends are therefore checked against the
    binary: the start because some `lui`/`addiu` pair outside the converter
    builds it, which is how the span was found in the first place, and the end
    because the second of the two `u16` arrays it covers closes on `0x7fff`.
    A span one entry short would leave that sentinel outside itself.
    """
    from langrisser.l12_uistrings import pointer_references

    text_size = struct.unpack_from("<I", exe, 0x1C)[0]
    refs = pointer_references(exe, text_address, text_size)
    for start, end in converter.live:
        outside = [site for site in refs.get(start, [])
                   if not converter.address <= site < converter.address + 0x200]
        if not outside:
            raise SystemExit(
                f"no code outside the converter builds {start:#x}; the live "
                f"span in the release layout does not match this executable")
        last, = struct.unpack_from(
            "<H", exe, end - 2 - text_address + EXE_HEADER)
        if last != SENTINEL:
            raise SystemExit(
                f"live span {start:#x}..{end:#x} ends on {last:#06x}, not the "
                f"{SENTINEL:#06x} that closes it; its length is wrong")


def patch_classes(exe: bytes, release, game: str, lang, assignments: Path):
    """Translate the class pool for the plane path. Data only, no code."""
    from langrisser import l12_classes as base

    out = bytearray(exe)
    text_address = struct.unpack_from("<I", exe, 0x18)[0]
    layout = base.load_layout(release, game)
    converter = read_converter(exe, text_address, layout.converter,
                               layout.table_live)
    check_live_spans(exe, text_address, converter)
    destinations = buffer_sites(exe, text_address, converter.address)
    capacity = min(site["capacity"] for site in destinations)
    sources, pointers = base._source_strings(exe, text_address, layout)
    targets = base._target_strings(sources, lang)
    slots = read_slots(assignments)
    celled = plan_cells(targets)
    units = sorted({u for cells in celled.values() for u in cells})
    encoding = assign(units, slots, converter)

    encoded = {t: bytes(encoding[u] for u in cells) + b"\0"
               for t, cells in celled.items()}
    # What can overrun is not the pool string but what the converter writes out
    # of it, into a caller-supplied stack buffer it never bounds-checks. That
    # is a different length: a cell leaves as one script byte or as two, by the
    # slot it names, and the pool byte is always one.
    for target, cells in celled.items():
        length = 1 + sum(
            1 if converter_value(slots[cell]) + GLYPH_FIRST < 0x100 else 2
            for cell in cells)
        if length > capacity:
            raise SystemExit(
                f"{target!r} converts to {length} bytes and the tightest call "
                f"site gives it {capacity}")
    locations = base._pack_encoded(out, encoded, text_address, layout)
    for index, target in enumerate(targets):
        struct.pack_into("<I", out, layout.pointer_table + index * 4,
                         locations[target])
    written = patch_table(out, text_address, encoding, slots, converter)
    for start, end in converter.live:
        low = start - text_address + EXE_HEADER
        if out[low:low + end - start] != exe[low:low + end - start]:
            raise SystemExit(f"the live span at {start:#x} was overwritten")

    # Read the executable back the way the game will: follow each pointer,
    # convert the bytes it finds with the table just written, and require the
    # plane slots to be the ones the layout was planned in.
    for index, target in enumerate(targets):
        address, = struct.unpack_from("<I", out,
                                      layout.pointer_table + index * 4)
        offset = base._file_offset(address, text_address)
        end = out.index(0, offset)
        wanted = [slots[cell] for cell in celled[target]]
        drawn = drawn_slots(bytes(out[offset:end]), bytes(out),
                            text_address, converter)
        if drawn != wanted:
            raise SystemExit(
                f"class {index} ({target!r}) draws slots {drawn}, not {wanted}")

    longest = max((len(celled[t]) for t in set(targets)), default=0)
    return bytes(out), {
        "translated": True,
        "scheme": (f"converter {converter.address:#x}, "
                   f"table {converter.table:#x}, plane path"),
        "units": len(units),
        "pairs": sorted({u for u in units if len(u) == 2}),
        "table_entries_written": written,
        "unique_strings": len({t for t in targets if t}),
        "longest_name_cells": longest,
        "buffer_bytes": capacity,
        "buffer_sites": [{k: (f"{v:#x}" if k in ("site", "function") else v)
                          for k, v in site.items()} for site in destinations],
        "source_byte_range": (
            f"{converter.low:#x}..{converter.high:#x} minus "
            + ", ".join(f"{b:#x}" for b in sorted(converter.reserved))),
    }
