#!/usr/bin/env python3
"""Langrisser I & II SCEN.DAT: read the script, macros expanded.

The container spine is the one `scen.py` documents — a `u32` pointer table whose
last entry is the file size — but everything below it is this engine's own, so
this module carries the parts that differ and nothing else.

    catalog:  u32 chunk_pointers[], last == file size  (scen.read_chunk_spans)
    chunk:    u32 section_table[], section_table[0] == its own byte size
    section 2 is the text, itself a table of that same self-describing form
    part:     NUL-terminated strings, back to back

A string is bytes: `0x00` ends it, `0x0A`-`0xF6` is a glyph, `0xF7`-`0xFB` opens
a 255-wide bank whose next byte completes the slot, and `0x01`-`0x09` are
control codes, four of which take the byte after them.

Two of those controls print another string in place of themselves - `0x04` from
part 4, the phrase table, and `0x09` from part 1, the character names. A third
of the bytes in a line of dialogue are one of those references, so a reader that
does not follow them is not reading the script. Expansion is one level deep
here; the engine restores the caller's stream pointer afterwards, so a nested
string could in principle nest again.
"""
from __future__ import annotations

import argparse
import json
import csv
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from langrisser.game import add_game_args, game_from_args
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import Codec, load_charmap_csv, read_chunk_spans

SECTOR = 0x800
TEXT_SECTION = 2
# Where the phrase table and the character names usually sit. The ending
# chunks carry a ninth part and everything after the menus shifts along, so
# these are the starting guess and not the answer; `Chunk.phrase_part` and
# `Chunk.name_part` find the real one by its entry count, which the format
# fixes.
PHRASE_PART = 4
NAME_PART = 1
PHRASE_ENTRIES = 239
NAME_ENTRIES = 79
BANK_FIRST = 0xF7
BANK_LAST = 0xFB
BANK_WIDTH = 255
BANK_BASE = 236
GLYPH_FIRST = 0x0A
GLYPH_MAX_SLOT = 0xF6 - GLYPH_FIRST   # highest slot a single byte can name

# Control codes, by what the executable's jump table at 0x8001017C does with
# them. `operand` is whether the byte after the code belongs to it.
CONTROLS = {
    0x01: ("state", True),
    0x02: ("pair", False),
    0x03: ("number", False),
    0x04: ("phrase", True),
    0x05: ("blank", False),
    0x06: ("wait", False),
    0x07: ("page", False),
    0x08: ("line", False),
    0x09: ("name", True),
}


def script_tokens(data: bytes, *, allow_terminator: bool = False):
    """Decode glyph banks and control operands once for all SCEN consumers."""
    i = 0
    while i < len(data):
        value = data[i]
        if value == 0 and allow_terminator:
            return
        if value in CONTROLS:
            name, takes = CONTROLS[value]
            if takes and i + 1 >= len(data):
                raise ValueError(f"truncated {name} control at byte {i}")
            yield name, data[i + 1] if takes else None
            i += 2 if takes else 1
        elif BANK_FIRST <= value <= BANK_LAST:
            if i + 1 >= len(data):
                raise ValueError(f"truncated glyph bank at byte {i}")
            yield "glyph", BANK_BASE + (value - BANK_FIRST) * BANK_WIDTH + data[i + 1]
            i += 2
        elif GLYPH_FIRST <= value <= 0xF6:
            yield "glyph", value - GLYPH_FIRST
            i += 1
        else:
            raise ValueError(f"invalid script byte {value:#04x} at byte {i}")


def string_slots(raw: bytes):
    """Slots in one literal string; controls skipped, optional NUL respected."""
    for name, arg in script_tokens(raw, allow_terminator=True):
        if name == "glyph":
            yield arg


def offset_table(seg: bytes) -> list[int] | None:
    """A self-describing u32 table: its first entry is its own byte size."""
    if len(seg) < 4:
        return None
    first = struct.unpack_from("<I", seg, 0)[0]
    if first < 8 or first % 4 or first > len(seg):
        return None
    table = list(struct.unpack_from(f"<{first // 4}I", seg, 0))
    if table[0] != first or any(table[i] > table[i + 1] for i in range(len(table) - 1)):
        return None
    return table if table[-1] <= len(seg) else None


def split_strings(part: bytes) -> list[bytes]:
    """Match the EXE's bytewise NUL scan, including malformed bank sequences."""
    if not part:
        return []
    strings = part.split(b"\0")
    return strings[:-1] if part.endswith(b"\0") else strings


def build_table(blocks: list[bytes]) -> bytes:
    """A self-describing u32 table over `blocks`, in the form the game reads."""
    head = 4 * len(blocks)
    offsets, cursor = [], head
    for block in blocks:
        offsets.append(cursor)
        cursor += len(block)
    return struct.pack(f"<{len(blocks)}I", *offsets) + b"".join(blocks)


def join_strings(strings) -> bytes:
    """A part: every string NUL-terminated, back to back."""
    out = bytearray()
    for index, string in enumerate(strings):
        raw = bytes(string)
        if b"\0" in raw:
            raise ValueError(f"SCEN record {index} contains an embedded NUL")
        out += raw + b"\0"
    return bytes(out)


@dataclass(frozen=True)
class Chunk:
    index: int
    start: int
    end: int
    parts: tuple[tuple[bytes, ...], ...]

    def part(self, number: int) -> tuple[bytes, ...]:
        return self.parts[number] if number < len(self.parts) else ()

    def part_sized(self, entries: int, default: int) -> int:
        """The part with exactly `entries` strings, if there is just one.

        Both tables the script indexes into — the phrase table and the
        character names — have a fixed number of entries, and no chunk in
        either game has two parts of that size. The ending chunks put them at
        other indices, so counting is what finds them; the usual index is the
        fallback for a chunk that does not carry the table at all.
        """
        found = [i for i, part in enumerate(self.parts) if len(part) == entries]
        return found[0] if len(found) == 1 else default

    @property
    def phrase_part(self) -> int:
        return self.part_sized(PHRASE_ENTRIES, PHRASE_PART)

    @property
    def name_part(self) -> int:
        return self.part_sized(NAME_ENTRIES, NAME_PART)


def pack_chunk(original: bytes, parts, cap: bool = True) -> bytes:
    """Rebuild a chunk with a new text section, keeping every other section.

    Sections after the text one move, so the chunk's own table is rewritten;
    the chunk is then padded back to its sector-aligned length, which is where
    the growth budget comes from. Raises if the result no longer fits.

    `cap=False` returns the chunk at its natural length instead, for the
    caller that is going to lay every chunk out again and can spend another
    chunk's padding here (see `container.rebuild_container_fixed_size`).
    """
    sections = offset_table(original)
    if not sections:
        raise ValueError("chunk has no section table")
    bounds = list(zip(sections, sections[1:] + [len(original)]))
    blocks = [original[a:b] for a, b in bounds]
    blocks[TEXT_SECTION] = build_table([join_strings(p) for p in parts])
    # The last section's bytes run to the end of the chunk and include its
    # padding; strip that so the rebuilt chunk is padded once, not twice.
    blocks[-1] = blocks[-1].rstrip(b"\x00")
    packed = build_table(blocks)
    if not cap:
        return packed
    if len(packed) > len(original):
        raise ValueError(
            f"chunk grew past its sector: {len(packed)} > {len(original)}")
    return packed + b"\x00" * (len(original) - len(packed))


def read_chunks(blob: bytes) -> list[Chunk]:
    out = []
    for index, (start, end) in enumerate(read_chunk_spans(blob)):
        chunk = blob[start:end]
        sections = offset_table(chunk)
        if not sections or len(sections) <= TEXT_SECTION + 1:
            continue
        text = chunk[sections[TEXT_SECTION]:sections[TEXT_SECTION + 1]]
        parts = offset_table(text)
        if not parts:
            continue
        bounds = list(zip(parts, parts[1:] + [len(text)]))
        out.append(Chunk(index, start, end,
                         tuple(tuple(split_strings(text[a:b])) for a, b in bounds)))
    return out


# Editable form of a control: what a translator sees and may move, but not
# invent. `decode(expand=False)` writes these and `encode` reads them back, so a
# record round-trips through the pack unchanged.
TAG_RE = re.compile(r"<(\$[0-9A-Fa-f]{4}|[a-z]+(?::\d+)?)>")
BREAKS = {"line": "\n", "page": "\n\n", "blank": " "}


class Reader:
    """Decodes a string, following the references the engine follows."""

    def __init__(self, font: dict[int, str], chunk: Chunk, depth: int = 2):
        self.font = font
        self.chunk = chunk
        self.depth = depth
        # The plane draws some characters twice, so a character alone does not
        # say which slot wrote it. The first slot is canonical; any other is
        # written as a raw tag, the way l45 writes one, so the record still
        # encodes back to the bytes it came from.
        self.canonical: dict[str, int] = {}
        for slot, ch in sorted(font.items()):
            self.canonical.setdefault(ch, slot)

    def slot(self, index: int) -> str:
        ch = self.font.get(index)
        if not ch or self.canonical.get(ch) != index:
            return f"<${index:04X}>"
        return ch

    def decode(self, data: bytes, depth: int | None = None,
               expand: bool = True) -> str:
        """Text of a string. `expand=False` keeps references as tags, which is
        the form a translation is written in and the form `encode` reverses."""
        depth = (self.depth if depth is None else depth) if expand else 0
        out: list[str] = []
        for name, arg in script_tokens(data):
            if name == "glyph":
                out.append(self.slot(arg))
            else:
                out.append(self.control(name, arg, depth))
        return "".join(out)

    def inline_phrases(self, text: str, depth: int = 2) -> str:
        """Editable text with phrase references replaced by their own editable
        text.

        The phrase table is the script's own compression, so a translation may
        keep a reference or write the words out and the screen looks the same.
        Inlining states both forms in the same terms — including the layout
        tags a phrase carries inside it, which surface as the reference goes.
        """
        def sub(m: re.Match[str]) -> str:
            kind, _, arg = m.group(1).partition(":")
            if kind != "phrase" or not arg or depth <= 0:
                return m.group(0)
            strings = self.chunk.part(self.chunk.phrase_part)
            if not 1 <= int(arg) <= len(strings):
                return m.group(0)
            inner = self.decode(strings[int(arg) - 1], expand=False)
            return self.inline_phrases(inner, depth - 1)

        return TAG_RE.sub(sub, text)

    def control(self, name: str, arg: int | None, depth: int) -> str:
        # Reading form uses real breaks; the editable form uses tags, because a
        # newline at the edge of a record cannot survive a line-based file.
        if name in BREAKS:
            return BREAKS[name] if depth > 0 else f"<{name}>"
        if name in ("phrase", "name") and arg is not None and depth <= 0:  # noqa: E501
            return f"<{name}:{arg}>"
        if name in ("phrase", "name") and arg is not None:
            part = (self.chunk.phrase_part if name == "phrase"
                    else self.chunk.name_part)
            # Numbers are 1-based over the strings of that part.
            number = arg if name == "phrase" else arg + 2
            strings = self.chunk.part(part)
            if depth > 0 and 1 <= number <= len(strings):
                return self.decode(strings[number - 1], depth - 1)
            return f"<{name}:{number}>"
        if arg is not None:
            return f"<{name}:{arg}>"
        return f"<{name}>"


def roundtrip(blob: bytes) -> tuple[int, int, list[int]]:
    """Rebuild every chunk from what was read and compare. Returns (ok, total, bad)."""
    ok, total, bad = 0, 0, []
    for start, end in read_chunk_spans(blob):
        original = blob[start:end]
        sections = offset_table(original)
        if not sections or len(sections) <= TEXT_SECTION + 1:
            continue
        text = original[sections[TEXT_SECTION]:sections[TEXT_SECTION + 1]]
        parts = offset_table(text)
        if not parts:
            continue
        total += 1
        bounds = list(zip(parts, parts[1:] + [len(text)]))
        strings = [split_strings(text[a:b]) for a, b in bounds]
        try:
            same = pack_chunk(original, strings) == original
        except ValueError:
            same = False
        if same:
            ok += 1
        else:
            bad.append(start)
    return ok, total, bad


# The last slot `Writer.slot_bytes` can encode: five banks of `BANK_WIDTH`
# above `BANK_BASE`. No argument byte reaches 0xFF in either script, which is
# why the top of the last bank is one short of the width. Tiles above this
# exist in the plane but no string can name them.
MAX_SLOT = BANK_BASE + (BANK_LAST - BANK_FIRST) * BANK_WIDTH + BANK_WIDTH - 1


def load_assignments(path: Path) -> dict[int, str]:
    """`slot -> text` from a target-language slot table."""
    with path.open(encoding="utf-8") as fh:
        return {int(r["index_dec"]): r["char"] for r in csv.DictReader(fh)}


def merged_plane(font: dict[int, str], assignments: dict[int, str]) -> dict[int, str]:
    """The plane as a built disc will draw it.

    A sacrificed slot stops being the kanji it was: its tile gets redrawn, so
    a record that still encoded through it would come out as a Cyrillic letter
    mid-sentence. Dropping the old reading here is what makes the encoder
    refuse such a record instead of writing it.
    """
    plane = dict(font)
    plane.update(assignments)
    return plane


SLOT_TABLE = "font_slot_assignments.{suffix}.csv"


def slot_table(explicit, lang, release) -> Path:
    """The slot table every tool that measures or encodes text has to read.

    Without it there is no plane, and without a plane a Cyrillic letter has no
    tile, so the tiler falls back to one cell per letter and every width it
    reports is roughly double. That is worse than no answer, so a missing table
    is an error and not a default.

    The table the last build generated wins, because that is the plane the disc
    draws with. The pack's own copy is the one `l12_font_slots` leaves behind
    when run on its own; it lags whenever the corpus has grown since, and
    measuring against it would measure a plane nobody is shipping.
    """
    generated = release.build_root / SLOT_TABLE.format(suffix=lang.suffix)
    for candidate in (explicit, generated, lang.font_assignments):
        if candidate and Path(candidate).exists():
            return Path(candidate)
    raise SystemExit(
        f"no glyph slot table for {lang.code}: looked at "
        f"{lang.font_assignments} and {generated}. Run "
        f"langrisser.l12_font_slots first — widths cannot be measured without "
        f"knowing which pairs the plane holds.")


class Writer:
    """Encodes a record back to the bytes the engine reads.

    The inverse of `decode(expand=False)`: every glyph becomes its slot, every
    tag becomes its control, and a slot too high for one byte becomes a bank
    escape. It refuses a character the plane does not have rather than dropping
    it, because a silently missing glyph is a hole nobody sees until the game
    draws it.
    """

    # A slot number no plane has, standing in for the space while the codec
    # tiles. The engine draws a lone space with the blank control rather than
    # a glyph, but a space inside a pair is an ordinary tile and has to be on
    # offer as one — those pairs are most of what keeps a line looking packed
    # instead of spelled out letter by letter.
    BLANK = 1 << 20

    def __init__(self, font: dict[int, str],
                 fullwidth_units: set[str] | None = None):
        self.slot_of: dict[str, int] = {}
        for slot, ch in sorted(font.items()):
            self.slot_of.setdefault(ch, slot)
        self.by_name = {name: code for code, (name, _takes) in CONTROLS.items()}
        # How to cut a line into tiles is Langrisser V's codec, used as it
        # stands rather than answered a second time: fewest cells, then
        # best-looking, so a word is never left with one full-width letter
        # stranded among narrow ones.
        self.codec = Codec(
            {**font, self.BLANK: " "},
            compact_interword_spaces=True,
            # Capitals here are prose, not a menu: a heading, a shout, a name
            # in a card title. They pair like any other letters, and the few
            # status labels that must keep the full cell say so in the pack.
            compact_caps_runs=True,
            fullwidth_units=fullwidth_units,
        )

    def cells(self, text: str) -> int:
        """How many glyph cells a run of plain text draws.

        The window is measured in cells, not in letters, and how many cells a
        word takes is decided by the tiler and nothing else: a pair the plane
        has draws two letters in one cell, a capital in a run of three or more
        draws one, and a character with no slot cannot be drawn at all. So the
        count comes from the tiler itself. Guessing it from the letters —
        "Cyrillic pairs up, so halve it" — is right for ordinary prose and
        silently wrong for every heading, which is exactly where a line
        overflows.
        """
        return len(self.codec.encode(text))

    def tile_run(self, text: str) -> bytes:
        """Encode a run of plain text, tiled by Langrisser V's codec."""
        out = bytearray()
        for slot in self.codec.encode(text):
            out += (bytes((self.by_name["blank"],)) if slot == self.BLANK
                    else self.slot_bytes(slot))
        return bytes(out)

    def encoded_cells(self, cells: tuple[str, ...]) -> list[tuple[bytes, bool]]:
        """Encode an explicit fixed-width cell layout without re-tiling it."""
        out: list[tuple[bytes, bool]] = []
        for cell in cells:
            try:
                slot = self.slot_of[cell]
            except KeyError as exc:
                raise ValueError(f"fixed cell {cell!r} has no font slot") from exc
            out.append((self.slot_bytes(slot), True))
        return out

    def slot_bytes(self, slot: int) -> bytes:
        if slot < 0 or slot > BANK_BASE + (BANK_LAST - BANK_FIRST) * BANK_WIDTH + 0xFE:
            raise ValueError(f"slot {slot} is outside the plane")
        if slot <= GLYPH_MAX_SLOT:
            return bytes((slot + GLYPH_FIRST,))
        rel = slot - BANK_BASE
        bank, arg = divmod(rel, BANK_WIDTH)
        if bank and arg == 0:
            # Banks meet: bank N argument 255 and bank N+1 argument 0 name the
            # same slot. The game's own packer took the lower bank, so match it,
            # or a rebuilt chunk differs from the original for no reason.
            bank, arg = bank - 1, BANK_WIDTH
        return bytes((BANK_FIRST + bank, arg))

    def encode(self, text: str) -> bytes:
        return b"".join(raw for raw, _compressible in self.encoded_units(text))

    def encoded_units(self, text: str) -> list[tuple[bytes, bool]]:
        """Encode text and retain the boundaries of printable glyph tiles.

        Phrase compression must run after tiling. If it inserts a reference
        into the Unicode text first, each side of that reference is tiled in
        isolation and a pair glyph that crossed the boundary is lost. The
        boolean marks units that a phrase may absorb; authored controls remain
        hard boundaries even when they draw something visible, such as
        ``<blank>``.
        """
        out: list[tuple[bytes, bool]] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\n":
                page = text.startswith("\n\n", i)
                out.append((bytes((self.by_name["page" if page else "line"],)),
                            False))
                i += 2 if page else 1
                continue
            m = TAG_RE.match(text, i)
            if m:
                out.append((self.tag_bytes(m.group(1)), False))
                i = m.end()
                continue
            j = i
            while j < len(text) and text[j] != "\n" and not TAG_RE.match(text, j):
                j += 1
            tiled = self.tile_run(text[i:j])
            pos = 0
            while pos < len(tiled):
                size = 2 if BANK_FIRST <= tiled[pos] <= BANK_LAST else 1
                out.append((tiled[pos:pos + size], True))
                pos += size
            i = j
        return out

    def tag_bytes(self, body: str) -> bytes:
        if body.startswith("$"):
            return self.slot_bytes(int(body[1:], 16))
        name, _, arg = body.partition(":")
        code = self.by_name.get(name)
        if code is None:
            raise ValueError(f"unknown control <{body}>")
        takes = CONTROLS[code][1]
        if takes != bool(arg):
            raise ValueError(f"<{body}> has the wrong shape for control {code}")
        if takes and int(arg) == 0:
            raise ValueError(f"<{body}> would embed a NUL in a SCEN record")
        return bytes((code, int(arg))) if takes else bytes((code,))


def verify_text(blob: bytes, font: dict[int, str]) -> tuple[int, int, tuple | None]:
    """Every string through text and back. The check a translation rests on:
    if a record cannot survive being read and written unchanged, an edited one
    cannot be trusted either."""
    writer = Writer(font)
    ok = bad = 0
    first = None
    for chunk in read_chunks(blob):
        reader = Reader(font, chunk)
        for pi, strings in enumerate(chunk.parts):
            for si, raw in enumerate(strings):
                if not raw:
                    continue
                text = reader.decode(raw, expand=False)
                try:
                    same = writer.encode(text) == raw
                except ValueError:
                    same = False
                if same:
                    ok += 1
                else:
                    bad += 1
                    if first is None:
                        first = (chunk.index, pi, si, text[:60])
    return ok, bad, first


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_game_args(ap, default="l2")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--scen", default=None,
                    help="Script container (default: the extracted copy for --game).")
    ap.add_argument("--font-map", default=None,
                    help="Slot map (default: the game manifest's).")
    ap.add_argument("--roundtrip", action="store_true",
                    help="rebuild every chunk unchanged and check it is byte-identical")
    ap.add_argument("--verify-text", action="store_true",
                    help="decode every string to text and encode it back")
    ap.add_argument("--out-dir")
    ap.add_argument("--depth", type=int, default=2,
                    help="how far to follow phrase and name references")
    args = ap.parse_args()

    game = game_from_args(args)
    release = release_from_args(args, platform="ps1")
    scen = Path(args.scen) if args.scen else Path(
        "work", game.code, "extracted", release.media_path("SCEN.DAT", game.code).lstrip("/").split("/")[-1])
    blob = scen.read_bytes()
    check_failed = False
    if args.verify_text:
        font = load_charmap_csv(Path(args.font_map) if args.font_map else game.font_map)
        ok, bad, first = verify_text(blob, font)
        print(f"text round trip: {ok}/{ok + bad} strings byte-identical"
              + (f", first at chunk {first[0]} part {first[1]} #{first[2]}: {first[3]!r}"
                 if first else ""))
        check_failed |= bool(bad)
    if args.roundtrip:
        ok, total, bad = roundtrip(blob)
        print(f"no-edit round trip: {ok}/{total} chunks byte-identical"
              + (f", first mismatch at 0x{bad[0]:X}" if bad else ""))
        check_failed |= ok != total
    if args.verify_text or args.roundtrip:
        raise SystemExit(1 if check_failed else 0)
    font = load_charmap_csv(Path(args.font_map) if args.font_map else game.font_map)
    chunks = read_chunks(blob)
    if not args.out_dir:
        raise SystemExit("--out-dir is required unless --roundtrip")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    summary = []
    for chunk in chunks:
        reader = Reader(font, chunk, args.depth)
        lines = []
        counts = []
        for pi, strings in enumerate(chunk.parts):
            counts.append(len(strings))
            lines.append(f"# part {pi}  {len(strings)} strings")
            for si, raw in enumerate(strings):
                if raw:
                    lines.append(f"{si}\t{reader.decode(raw)}")
            lines.append("")
        (out / f"chunk_{chunk.index:03d}.txt").write_text(
            "\n".join(lines), encoding="utf-8")
        summary.append({"chunk": chunk.index, "offset": chunk.start,
                        "bytes": chunk.end - chunk.start, "parts": counts})
    (out / "chunks.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"{len(chunks)} chunks -> {out}")


if __name__ == "__main__":
    main()
