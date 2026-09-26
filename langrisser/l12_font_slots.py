#!/usr/bin/env python3
"""Give the target language's characters slots in the Langrisser I & II plane.

The plane is one file, `FONT.DAT`, shared byte-for-byte by both games, so the
assignment is one table for the whole disc rather than one per game.

Two limits decide what is available. The codec reaches slot 1510 and no
further — five banks of 255 above a base of 236 — so the 25 tiles above that
exist in the file but no script string can name them. And a slot may only be
taken once nothing still in Japanese needs it: an untranslated record keeps its
original bytes, so a sacrificed kanji does not vanish from the screen, it draws
a Cyrillic letter in the middle of a Japanese sentence.

Only slots without surviving native consumers are reusable. Native symbols,
verified EXE literals and untranslated SCEN records retain their slots.
Within that pool, unnamed tiles come first, followed by unused and translated
characters. Optional pair coverage must never consume a live native glyph.

Which unit gets which of the chosen slots is worth as much as which slots are
chosen at all. A slot up to `GLYPH_MAX_SLOT` costs one byte in a record; above
it the codec opens a bank and spends two. So the table is rebuilt from scratch
every run and the units the script draws most take the low slots — counting a
shared-table glyph once per chunk, since that is how many times the disc stores
it. Nothing is pinned to a slot: every record is re-encoded from this table.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
from pathlib import Path

from langrisser.font_units import needed_units, ranked_pairs, tile_text
from langrisser.l12_fixed_cells import load_fixed_cells
from langrisser.build_font import pick_fonts, render_tile
from langrisser.game import add_game_args, game_from_args, load_game
from langrisser.l12_scen import (BANK_BASE, BANK_FIRST, BANK_WIDTH, CONTROLS,
                                 GLYPH_FIRST, GLYPH_MAX_SLOT, MAX_SLOT,
                                 read_chunks)
from langrisser.l12_sceninsert import (edited_records, matching_shared, read_pack,
                                      shared_reference)
from langrisser.l12_phrases import pinned_indices
from langrisser.project import (add_language_args, language_from_args,
                                load_language)
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import load_charmap_csv

TAG_RE = re.compile(r"<[^>]*>")


# Class units must stay in the converter's one-byte range. The paired small
# font stores its slot in the high byte of the same u16 table entry, so the
# plane value must fit wholly in the low byte.
CLASS_SLOT_MAX = 0xEC


def symbol_slots(path: Path) -> set[int]:
    """Preserve non-text symbols even when they have no Unicode mapping."""
    with path.open(encoding="utf-8", newline="") as fh:
        return {int(row["index_dec"]) for row in csv.DictReader(fh)
                if row.get("group") == "symbol"}


def class_units_for(lang, release, game: str) -> tuple[set[str], set[str]]:
    """Units a class name can draw: single characters and the pairs it needs.

    Derived from the same resolution the build uses, so the constraint cannot
    drift away from the text it protects. Empty when the game's executable has
    not been extracted, which keeps this usable outside a full build.
    """
    from langrisser.l12_class_plane import class_units

    name = {"l1": "LANG1", "l2": "LANG2"}.get(game)
    path = Path("work") / game / "extracted" / f"{name}.EXE" if name else None
    if not path or not path.is_file():
        return set(), set()
    return class_units(lang, path.read_bytes(), release, game)


def string_slots(raw: bytes):
    """The plane slots one encoded string draws, controls skipped."""
    i = 0
    while i < len(raw):
        v = raw[i]
        if v in CONTROLS:
            i += 2 if CONTROLS[v][1] else 1
        elif v >= BANK_FIRST and i + 1 < len(raw):
            yield BANK_BASE + (v - BANK_FIRST) * BANK_WIDTH + raw[i + 1]
            i += 2
        elif v >= GLYPH_FIRST:
            yield v - GLYPH_FIRST
            i += 1
        else:
            i += 1


def external_slots(release) -> set[int]:
    """Reserve verified native literals outside SCEN; fail on stale evidence."""
    path = release.root / "l12_plane_consumers.json"
    if not path.exists():
        raise ValueError(f"missing external plane consumer inventory: {path}")
    inventory = json.loads(path.read_text(encoding="utf-8"))
    reserved: set[int] = set()
    for game in release.games:
        for row in inventory["games"][game]:
            if row["status"] != "preserve":
                raise ValueError(f"unsupported plane consumer status: {row}")
            data = (Path("work") / game / "extracted" / row["file"]).read_bytes()
            offset = int(row["offset"], 0)
            expected = bytes.fromhex(row["expected_hex"])
            if data[offset:offset + len(expected)] != expected:
                raise ValueError(f"{game}/{row['id']}: native literal differs")
            slots = list(string_slots(expected))
            if slots != row["slots"]:
                raise ValueError(f"{game}/{row['id']}: decoded slots differ")
            reserved.update(slots)
    return reserved


def weighted_texts(games: list[str], roots: dict[str, Path]) -> dict[str, list]:
    """Every translated record and how many times the disc stores it.

    The shared tables are translated once but sit in every chunk of their
    game, so a glyph they draw is written a hundred times over. Which slot it
    lands in is worth that much more.
    """
    out: dict[str, list[tuple[str, int]]] = {}
    for game in games:
        root = roots[game]
        chunks = len(read_chunks(
            Path("work", game, "extracted", "SCEN.DAT").read_bytes()))
        rows: list[tuple[str, int]] = []
        for pack in sorted(root.glob("*.txt")):
            times = chunks if pack.name == "shared.txt" else 1
            rows.extend((text, times) for text in read_pack(pack).values())
        out[game] = rows
    return out


def draw_counts(units: list[str], weighted: dict[str, list],
                fullwidth: set[str]) -> collections.Counter:
    """How often each unit is drawn, tiled the way the writer will tile it."""
    have = set(units)
    counts: collections.Counter = collections.Counter()
    for rows in weighted.values():
        for text, times in rows:
            for segment in TAG_RE.split(text):
                if not segment:
                    continue
                try:
                    pieces = tile_text(
                        segment, lambda p: p in have,
                        compact_interword_spaces=True, compact_caps_runs=True,
                        fullwidth_units=fullwidth)
                except ValueError:
                    # A character with no slot yet; it is counted by `wanted`
                    # and will get one, but this pass cannot tile around it.
                    continue
                for piece in pieces:
                    counts[piece] += times
    return counts


def survey(games: list[str], roots: dict[str, Path]):
    """Slots still needed by Japanese, slots ever used, and single-char demand.

    Which pairs to cut is a separate question and a harder one; it is
    `assign_font_slots.needed_units`' job, not repeated here.
    """
    still: collections.Counter = collections.Counter()
    ever: set[int] = set()
    wanted: collections.Counter = collections.Counter()
    for game in games:
        root = roots[game]
        scen = Path("work", game, "extracted", "SCEN.DAT")
        # The shared tables live in one file but sit in every chunk, so they
        # count as translated everywhere: their kanji are free and their
        # letters need slots like any other.
        shared_file = root / "shared.txt"
        shared = read_pack(shared_file) if shared_file.exists() else {}
        for text in shared.values():
            wanted.update(TAG_RE.sub("", text))
        chunks = read_chunks(scen.read_bytes())
        reference = shared_reference(chunks[0], shared)
        font = load_charmap_csv(load_game(game).font_map)
        for chunk in chunks:
            pack = root / f"chunk_{chunk.index:03d}.txt"
            records = dict(read_pack(pack)) if pack.exists() else {}
            for _key, physical_key, text in matching_shared(chunk, shared, reference):
                records.setdefault(physical_key, text)
            for key, text in records.items():
                if key not in shared:
                    wanted.update(TAG_RE.sub("", text))
            edited = edited_records(chunk, records, font)
            pinned = pinned_indices(chunk, edited)
            for text in edited.values():
                pinned.update(int(n) for n in re.findall(r"<phrase:(\d+)>", text))
                # Literal native slots are consumers even in rewritten rows.
                still.update(int(n, 16) for n in re.findall(r"<\$([0-9A-Fa-f]+)>", text))
            for pi, part in enumerate(chunk.parts):
                for si, raw in enumerate(part):
                    if not raw:
                        continue
                    slots = list(string_slots(raw))
                    ever.update(slots)
                    if edited and pi == chunk.phrase_part:
                        if si + 1 in pinned:
                            still.update(slots)
                    elif (pi, si) not in edited:
                        still.update(slots)
    return still, ever, wanted


def translation_roots(lang: str, game_root, release,
                      overrides: list[str]) -> dict[str, Path]:
    """Resolve the shared plane's corpus identically for allocation and writing."""
    games = sorted(release.games)
    roots = {
        code: load_language(lang, load_game(code, game_root).lang_root, code).script_dir
        for code in games
    }
    for value in overrides:
        code, sep, root = value.partition("=")
        if not sep or not code or not root:
            raise SystemExit(f"--translation-root expects GAME=DIR, got {value!r}")
        if code not in roots:
            raise SystemExit(
                f"--translation-root names {code!r}, not a game in "
                f"{release.code}: {', '.join(games)}")
        roots[code] = Path(root)
    for code, root in roots.items():
        if not root.is_dir():
            raise SystemExit(f"{code} translation root is not a directory: {root}")
    return roots


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_language_args(ap)
    add_game_args(ap, default="l1")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--font-map", default=None)
    ap.add_argument("--out", default=None,
                    help="Where to write the table (default: the pack's).")
    ap.add_argument(
        "--translation-root", action="append", default=[], metavar="GAME=DIR",
        help="Override one release game's SCEN directory. Repeat for multiple "
             "games; unspecified games use their language packs.",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    game = game_from_args(args)
    release = release_from_args(args, platform="ps1")
    lang = language_from_args(args)
    font_path = Path(args.font_map) if args.font_map else game.font_map
    font = load_charmap_csv(font_path)
    protected_symbols = symbol_slots(font_path) | symbol_slots(game.font_map)
    protected_external = external_slots(release)
    out = Path(args.out) if args.out else lang.font_assignments

    roots = translation_roots(args.lang, args.game_root, release,
                              args.translation_root)
    games = list(roots)
    still, ever, wanted = survey(games, roots)
    weighted = weighted_texts(games, roots)

    # A pair has to fit one cell at a 6px pitch. Fullwidth characters do not,
    # and the text does carry a few — the scenario number is drawn in them —
    # so ask the renderer rather than guessing which those are.
    fonts = pick_fonts(str(lang.font) if lang.font else "", lang.font_size)
    def packable(pair: str) -> bool:
        try:
            render_tile(pair, fonts, [])
        except ValueError:
            return False
        return True

    have = {ch for ch in font.values() if ch}
    kept: dict[int, tuple[str, str]] = {}
    taken: dict[str, int] = {}

    need = sorted(ch for ch in wanted if ch not in have and ch not in taken)

    # A plane character the target text itself uses is not spare, however
    # rare it is in the Japanese that is left: the corner brackets around a
    # scenario title are drawn by the same glyphs the Japanese card used.
    borrowed = {slot for slot, ch in font.items() if ch and ch in wanted}
    free = [s for s in range(MAX_SLOT + 1)
            if s not in kept and s not in borrowed and s not in protected_symbols
            and s not in protected_external and not still[s]]
    free.sort(key=lambda s: (bool(font.get(s)), s in ever, s))

    if len(need) > len(free):
        raise SystemExit(
            f"{len(need)} characters need slots but only {len(free)} are free; "
            f"translate more chunks to release kanji, or cut characters")

    # Whatever is left goes to the two-letter tiles. These are not optional
    # decoration: one letter per cell makes a Russian line twice the width of
    # the Japanese it replaces, and doubles what it costs in bytes.
    #
    # Which pairs, and in what order, is `assign_font_slots`' analysis, used
    # here as it stands. Frequency alone picks the wrong set: it misses the
    # pairs that span a space, and it ignores that an odd-length word has two
    # ways to tile — so a word can end up with one full-width letter stranded
    # in the middle of narrow ones. Continuity pairs are chosen to prevent
    # exactly that and therefore come first.
    texts: list[str] = []
    for code, weight in weighted.items():
        for text, _times in weight:
            texts.append(TAG_RE.sub(" ", text))
    _, menu_pairs, spacing_pairs, continuity, script_pairs = needed_units(
        texts, forced_pairs=list(lang.forced_pairs or []),
        existing_units=set(taken),
        # This plane still has slots free after every wanted pair is placed,
        # and LANG2/SCEN.DAT has no bytes free at all, so every pair that
        # merges two cells into one is worth taking.
        spare_slots=True,
        # Matches `Writer`'s tiling: capitals here are prose — a heading, a
        # shout — and pair like anything else, so the pairs have to exist.
        compact_caps_runs=True,
    )
    ranked = ranked_pairs(menu_pairs, continuity, script_pairs, spacing_pairs)
    seen: set[str] = set()
    fullwidth = set(lang.fullwidth_units)
    want_pairs = [p for p in ranked
                  if len(p) == 2 and p not in taken and p not in seen
                  and p not in fullwidth
                  and not seen.add(p) and packable(p)]
    # Which units get which of the chosen slots is worth as much as which
    # slots are chosen. A slot up to `GLYPH_MAX_SLOT` is one byte in a record;
    # above it the codec has to open a bank and spend two. So the units the
    # script actually draws most go lowest, and a unit that appears in a shared
    # table counts once per chunk, because that is how many times it is stored.
    # Both games share the plane, so the reservation is the union of what
    # each one's class names need — L2 asks for pairs L1 never does.
    singles, class_pairs, fixed_cells = set(), set(), set()
    for code in games:
        pack = load_language(args.lang, load_game(code, args.game_root).lang_root,
                             code)
        one, two = class_units_for(pack, release, code)
        singles |= one
        class_pairs |= two
        fixed_cells.update(cell for layout in load_fixed_cells(pack.fixed_cells)
                           for cell in layout.cells)
    # A class-name pair has to be drawn whether or not the script wants it:
    # without a slot the name has no way to fit its ten-cell field.
    forced_units = class_pairs | fixed_cells
    invalid_fixed = sorted(unit for unit in fixed_cells if not packable(unit))
    if invalid_fixed:
        raise SystemExit("fixed cells do not fit a font tile: "
                         + ", ".join(repr(unit) for unit in invalid_fixed))
    forced = [unit for unit in sorted(forced_units) if unit not in need]
    room = len(free) - len(need) - len(forced)
    if room < 0:
        raise SystemExit(
            f"{len(forced)} class/fixed units need slots and only "
            f"{len(free) - len(need)} are left after the singles")
    units = need + forced + [p for p in want_pairs
                             if p not in forced_units][:room]
    drawn = draw_counts(units, weighted, set(lang.fullwidth_units))
    order = sorted(units, key=lambda u: (-drawn[u], u))
    slots = sorted(free[:len(units)])

    # A class name and its 8x8 counterpart share one u16 converter cell: plane
    # slot in the low byte, small-font slot in the high byte. Keep every class
    # unit in the converter's one-byte range so those fields cannot overlap.
    reserved = singles | class_pairs
    if reserved:
        pool = [s for s in slots if s <= CLASS_SLOT_MAX]
        rest = [s for s in slots if s > CLASS_SLOT_MAX]
        wanted = [u for u in order if u in reserved]
        if len(wanted) > len(pool):
            raise SystemExit(
                f"{len(wanted)} class-alphabet units need a one-byte converter "
                f"slot; only {len(pool)} selected slots are <= {CLASS_SLOT_MAX}")
        take, spare = pool[:len(wanted)], pool[len(wanted):]
        left = sorted(spare + rest)
        assignment = dict(zip(wanted, take))
        others = (u for u in order if u not in reserved)
        assignment.update(zip(others, left))
        order = list(assignment)
        slots = [assignment[u] for u in order]
    for unit, slot in zip(order, slots):
        kept[slot] = (unit, font.get(slot) or "")
    added_compact = len(units) - len(need)
    triples = sum(len(unit) == 3 for unit in units)
    cost = sum(drawn[u] * (1 if s <= GLYPH_MAX_SLOT else 2)
               for u, s in zip(order, slots))

    rows = [{"index_dec": slot, "char": ch, "replaced_char": was}
            for slot, (ch, was) in sorted(kept.items())]
    print(f"{game.code}+{','.join(games)}/{lang.code}: {len(rows)} slots assigned "
          f"({len(need)} singles, {added_compact - triples} pairs, "
          f"{triples} triples; {len(want_pairs)} optional pairs wanted), "
          f"{len(free) - len(units)} still free "
          f"(ceiling {MAX_SLOT}, {len(still)} slots still Japanese, "
          f"{sum(1 for s in kept if still[s])} of them taken); "
          f"{sum(1 for s in slots if s <= GLYPH_MAX_SLOT)} units are one byte, "
          f"the script draws {cost} bytes of glyphs")
    if args.dry_run:
        for row in rows if args.dry_run and False else []:
            print(f"   {row['index_dec']:5} {row['char']} <- {row['replaced_char'] or '(blank)'}")
        return

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, ["index_dec", "char", "replaced_char"])
        w.writeheader()
        w.writerows(rows)
    print(f"   -> {out}")


if __name__ == "__main__":
    main()
