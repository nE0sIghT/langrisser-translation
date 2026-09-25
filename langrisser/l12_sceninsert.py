#!/usr/bin/env python3
"""Write a Langrisser I & II language pack back into SCEN.DAT.

The counterpart of `l12_scen`'s dump, and the same shape as `sceninsert` is for
`l45`: the original file is the base, the pack supplies the records it has
translated, and everything it does not carry stays exactly as it was. A record
the pack leaves out is not an error — a partial translation has to build.

Records are addressed the way the dump writes them, `chunk / part / index`, so
a translator edits the file the dump produced and nothing has to agree on a
separate id scheme.

Growth is bounded by the chunk: each one is padded to a `0x800` boundary, so a
longer text section eats that padding and no further. `pack_chunk` refuses to
overrun rather than corrupting the chunk, and this reports which chunk ran out
so the wording can be shortened where it actually matters.
"""
from __future__ import annotations

import argparse
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from langrisser.game import add_game_args, game_from_args
from langrisser.l12_phrases import rebuild as rebuild_phrases
from langrisser.l12_fixed_cells import load_fixed_cells
from langrisser.container import pad_chunk, rebuild_container_fixed_size
from langrisser.l12_scen import (NAME_PART, PHRASE_PART, Chunk, Reader, Writer,
                                 load_assignments,
                                 merged_plane, pack_chunk, read_chunks)
from langrisser.scen import read_chunk_spans
from langrisser.project import add_language_args, language_from_args
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import load_charmap_csv

PART_RE = re.compile(r"^# part (\d+)")
RECORD_RE = re.compile(r"^(\d+)\t(.*)$")

_worker_writer: Writer | None = None


def _init_worker(plane: dict[int, str], fullwidth_units: set[str]) -> None:
    global _worker_writer
    _worker_writer = Writer(plane, fullwidth_units=fullwidth_units)


def _rewrite_chunk(job: tuple[Chunk, dict[tuple[int, int], str],
                              dict[tuple[int, int], tuple[str, ...]], bytes]
                   ) -> tuple[int, bytes]:
    """Compress and pack one independent chunk."""
    chunk, edited, fixed_cells, original = job
    if _worker_writer is None:
        raise RuntimeError("SCEN rewrite worker was not initialized")
    table, rewritten = rebuild_phrases(
        chunk, edited, _worker_writer, fixed_cells)
    parts: list[list[bytes]] = [list(part) for part in chunk.parts]
    parts[chunk.phrase_part] = table
    for (part, string), raw in rewritten.items():
        parts[part][string] = raw
    return chunk.index, pack_chunk(original, parts, cap=False)


def read_pack(path: Path) -> dict[tuple[int, int], str]:
    """`(part, index) -> text` from one dump-shaped chunk file.

    A record is exactly one line. Line and page breaks are tags rather than
    real newlines, precisely so that this stays true: a record that could span
    lines would make a break at the edge of one indistinguishable from the
    separator after it.
    """
    out: dict[tuple[int, int], str] = {}
    part = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = PART_RE.match(line)
        if m:
            part = int(m.group(1))
            continue
        m = RECORD_RE.match(line)
        if m and part is not None:
            out[(part, int(m.group(1)))] = m.group(2)
    return out


def target_part(chunk, part: int) -> int:
    """Where this chunk keeps the table a shared record belongs to."""
    if part == NAME_PART:
        return chunk.name_part
    if part == PHRASE_PART:
        return chunk.phrase_part
    return part


def shared_reference(first: Chunk, shared: dict) -> dict:
    """Original identities used to recognize shared tables in other chunks."""
    reference = {}
    for pi, si in shared:
        at = target_part(first, pi)
        if at < len(first.parts) and si < len(first.parts[at]):
            reference[(pi, si)] = first.parts[at][si]
    return reference


def matching_shared(chunk: Chunk, shared: dict, reference: dict):
    """Yield canonical and physical keys only for byte-identical source rows."""
    for key, text in shared.items():
        pi, si = key
        at = target_part(chunk, pi)
        if at >= len(chunk.parts) or si >= len(chunk.parts[at]):
            continue
        if chunk.parts[at][si] == reference.get(key):
            yield key, (at, si), text


def edited_records(chunk: Chunk, records: dict, font: dict) -> dict:
    """Exactly the nonempty original rows the inserter will replace."""
    reader = Reader(font, chunk)
    edited = {}
    for (pi, si), text in sorted(records.items()):
        if pi >= len(chunk.parts) or si >= len(chunk.parts[pi]):
            raise ValueError(f"chunk {chunk.index}: no record {pi}/{si}")
        raw = chunk.parts[pi][si]
        if raw and text != reader.decode(raw, expand=False):
            edited[(pi, si)] = text
    return edited


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_language_args(ap)
    add_game_args(ap, default="l2")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--scen", default=None, help="Original container.")
    ap.add_argument("--out-scen", required=True)
    ap.add_argument("--translation-root", default=None,
                    help="Override the pack's text root.")
    ap.add_argument("--font-map", default=None)
    ap.add_argument("--assignments", default=None,
                    help="Target-language slot table; default is the pack's. "
                         "The encoder needs it because a sacrificed slot no "
                         "longer draws the kanji the Japanese map names.")
    ap.add_argument(
        "--jobs", type=int, default=0,
        help="Parallel chunk compressors (default: up to 8; 1 disables the "
             "process pool).",
    )
    args = ap.parse_args()

    game = game_from_args(args)
    release_from_args(args, platform="ps1")   # validates --game against --release
    lang = language_from_args(args)
    font = load_charmap_csv(Path(args.font_map) if args.font_map else game.font_map)
    table = Path(args.assignments) if args.assignments else lang.font_assignments
    plane = merged_plane(font, load_assignments(table)) if table.exists() else font
    root = Path(args.translation_root) if args.translation_root else lang.script_dir
    scen = Path(args.scen) if args.scen else Path(
        "work", game.code, "extracted", "SCEN.DAT")
    blob = scen.read_bytes()
    pieces = [blob[a:b] for a, b in read_chunk_spans(blob)]

    # Parts 0-4 are one table copied into every chunk, so they are translated
    # once, in `shared.txt`, and applied wherever the copy is really the same.
    # Langrisser II carries a second variant of some of them; a chunk holding
    # that one keeps its Japanese rather than being given the wrong strings.
    #
    # The ending chunks lay their parts out differently - the name table sits
    # at part 3 there, the phrase table at part 6 - so a shared record is
    # addressed by which table it belongs to rather than by a part number.
    shared_file = root / "shared.txt"
    shared = read_pack(shared_file) if shared_file.exists() else {}
    fixed_shared: dict[tuple[int, int], tuple[str, tuple[str, ...]]] = {}
    for layout in load_fixed_cells(lang.fixed_cells):
        for record in layout.records:
            key = (layout.part, record)
            fixed_shared[key] = (layout.text, layout.cells)
    for key, (text, _cells) in fixed_shared.items():
        if shared.get(key) != text:
            raise SystemExit(
                f"{lang.fixed_cells}: fixed record {key} expects {text!r}, "
                f"pack has {shared.get(key)!r}")
    reference = shared_reference(read_chunks(blob)[0], shared)

    translated = applied = skipped = 0
    jobs: list[tuple[Chunk, dict[tuple[int, int], str],
                     dict[tuple[int, int], tuple[str, ...]], bytes]] = []
    for chunk in read_chunks(bytes(blob)):
        pack_file = root / f"chunk_{chunk.index:03d}.txt"
        records = dict(read_pack(pack_file)) if pack_file.exists() else {}
        fixed_for_chunk: dict[tuple[int, int], tuple[str, ...]] = {}
        translated += len(records)
        for key, physical_key, text in matching_shared(chunk, shared, reference):
            records.setdefault(physical_key, text)
            if key in fixed_shared:
                fixed_for_chunk[physical_key] = fixed_shared[key][1]
        for pi, si in shared:
            at = target_part(chunk, pi)
            if (at < len(chunk.parts) and si < len(chunk.parts[at])
                    and chunk.parts[at][si] != reference.get((pi, si))):
                skipped += 1
        if not records:
            continue
        edited = edited_records(chunk, records, font)
        if not edited:
            continue
        fixed_for_chunk = {key: cells for key, cells in fixed_for_chunk.items()
                           if key in edited}
        jobs.append((chunk, edited, fixed_for_chunk,
                     bytes(blob[chunk.start:chunk.end])))
        applied += len(edited)

    workers = args.jobs or min(8, os.cpu_count() or 1)
    if workers < 1:
        raise SystemExit("--jobs must be 0 or a positive integer")
    if workers == 1 or len(jobs) < 2:
        _init_worker(plane, set(lang.fullwidth_units))
        for index, packed in map(_rewrite_chunk, jobs):
            pieces[index] = packed
    else:
        with ProcessPoolExecutor(
                max_workers=min(workers, len(jobs)),
                initializer=_init_worker,
                initargs=(plane, set(lang.fullwidth_units))) as pool:
            # map preserves input order, so failures and results stay
            # deterministic even though the compression runs concurrently.
            for index, packed in pool.map(_rewrite_chunk, jobs, chunksize=1):
                pieces[index] = packed

    # Same layout Langrisser V uses: 0x800 alignment, reclaim whole sectors of
    # trailing padding from the back, and refuse rather than break either rule.
    spans = read_chunk_spans(blob)
    rebuilt = rebuild_container_fixed_size(
        blob,
        [pad_chunk(bytes(piece), blob[a:b])
         for piece, (a, b) in zip(pieces, spans)],
        spans, str(scen))
    if len(rebuilt) != len(blob):
        raise SystemExit("the container changed size, which the disc cannot take")

    Path(args.out_scen).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_scen).write_bytes(rebuilt)
    moved = sum(1 for (a, _), off in zip(read_chunk_spans(blob),
                                         read_chunk_spans(rebuilt)) if a != off[0])
    print(f"{game.code}/{lang.code}: {translated} records in the pack, "
          f"{len(shared)} shared-table records, {applied} written, "
          f"{moved} chunk(s) relocated -> {args.out_scen}")
    if skipped:
        print(f"  {skipped} shared-table record(s) left alone: the chunk holds "
              f"a different variant of that table")


if __name__ == "__main__":
    main()
