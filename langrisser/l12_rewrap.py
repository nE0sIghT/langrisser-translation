#!/usr/bin/env python3
"""Re-flow translated Langrisser I & II records to the window they are drawn in.

The wrapping itself is `text_layout`'s, the same code Langrisser V's rewrap
uses; all this file supplies is this engine's tag vocabulary and the widths its
runtime substitutions draw at. A `<line>` ends a line, a `<page>` ends a page,
a `<blank>` is a space, `<wait>` is zero-width, and `<name:8>` draws whatever
the name table holds — which is why the table is read here rather than guessed
at.

Not everything may be re-flowed. The objectives panel and a briefing card's
title and conditions are laid out, not wrapped — a heading, its bullets, a
blank line, another heading — and a wrapper turns that into prose. Those pages
are recognised by what they carry (the × of a heading, the ・ of a bullet, the
`<number>` of a scenario title) and left exactly as written; the card's
narration pages around them wrap like any other text.

Where Langrisser V compacts pages, this splits them. Russian is longer than the
Japanese it replaces, so a record that filled three lines there needs four
here, and the window holds three: the fourth line becomes the next page rather
than being lost off the bottom.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from langrisser.game import add_game_args, game_from_args
from langrisser.l12_scen import (NAME_PART, Reader, Writer, load_assignments,
                                 merged_plane, read_chunks, slot_table)
from langrisser.l12_sceninsert import read_pack
from langrisser.project import add_language_args, language_from_args
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import load_charmap_csv
from langrisser.text_layout import (LINE, PAGE, PRINTABLE, ZERO, Layout,
                                    visible_cells, wrap_stream)

TAG_RE = re.compile(r"<[^>]*>")
LINE_BREAK = "<line>"
PAGE_BREAK = "<page>"
PAGE_SEPARATOR = "<wait><page>"
PAGE_PREFIX_TAGS = ("<blank>", "<line>")
NAME_RE = re.compile(r"<name:(\d+)>")
# Legacy budget pending caller bindings. Control 2 selects a runtime record;
# neither a universal four-cell limit nor editable player names is established.
PAIR_CELLS = 4


def layout_for(names: dict[int, str], writer: Writer) -> Layout:
    """This engine's tag vocabulary, measured by the plane it draws with.

    Widths come from `writer`, so a heading that renders as full-size capitals
    is counted as the capitals it draws and not as the pairs a lowercase word
    of the same length would have.
    """
    def kind(tag: str) -> str:
        if tag == LINE_BREAK:
            return LINE
        if tag == PAGE_BREAK:
            return PAGE
        if tag == "<wait>":
            return ZERO
        return PRINTABLE

    def tag_cells(tag: str) -> int:
        if tag == "<blank>":
            return 1
        if tag == "<pair>":
            return PAIR_CELLS
        if tag == "<number>":
            return 2
        m = NAME_RE.fullmatch(tag)
        if m:
            index = int(m.group(1))
            if index not in names:
                raise ValueError(f"unresolved name reference {tag}")
            return writer.cells(names[index])
        if tag.startswith("<$"):
            return 1
        if tag.startswith("<phrase:"):
            raise ValueError(f"expand {tag} before measuring its tiles")
        return 0

    return Layout(
        tag_re=TAG_RE,
        line_break=LINE_BREAK,
        page_break=PAGE_BREAK,
        page_breaks=frozenset({PAGE_BREAK}),
        cells=writer.cells,
        kind=kind,
        tag_cells=tag_cells,
    )


# A page holding any of these is laid out by hand, not wrapped: a conditions
# heading, a bulleted objective, or the scenario number that opens a briefing
# card above its title.
#
# All three are marks of the engine, not of a language. Punctuation is not:
# the card's title sits in brackets, but `「` and `«` are also how the script
# quotes speech, and taking either as the sign of a layout switches wrapping
# off for the ordinary dialogue that happens to quote someone.
LAID_OUT = ("×", "・", "<number>")


def split_pages(text: str, page_prefix: str) -> list[str]:
    """Split authored pages and remove the engine's non-semantic prefix."""
    pages = text.split(PAGE_SEPARATOR)
    if page_prefix:
        pages[1:] = [page[len(page_prefix):]
                     if page.startswith(page_prefix) else page
                     for page in pages[1:]]
    return pages


def center_title_page(layout: Layout, page: str, width: int) -> str:
    """Center the bracketed scenario title without reflowing its header.

    Only the scenario-number page is a title card. Objective pages and quoted
    narration must not be mistaken for titles. Macro widths remain separate
    from adjacent text, just as they do in the runtime interpreter.
    """
    if "<number>" not in page:
        return page
    pairs = [(opening, closing) for opening, closing in (("「", "」"), ("«", "»"))
             if opening in page or closing in page]
    if not pairs:
        return page                 # Some source cards have no title.
    if len(pairs) != 1:
        raise ValueError("scenario title has ambiguous brackets")
    opening, closing = pairs[0]
    if page.count(opening) != 1 or page.count(closing) != 1:
        raise ValueError("scenario title has unbalanced brackets")
    lines = page.split(LINE_BREAK)
    first = next(i for i, line in enumerate(lines) if opening in line)
    last = next(i for i, line in enumerate(lines) if closing in line)
    if last < first:
        raise ValueError("scenario title closes before it opens")
    title = [re.sub(r"^(?:<blank>| )*", "", line) for line in lines[first:last + 1]]
    tail = title[-1].split(closing, 1)[1]
    if not title[0].startswith(opening) or not re.fullmatch(r"(?:<wait>)*", tail):
        raise ValueError("scenario title shares its rows with other content")
    joined = " ".join(title)
    if len(title) > 1 and visible_cells(layout, joined) <= width:
        raise ValueError("scenario title fits one row; remove the unnecessary break explicitly")
    centered = []
    for line in title:
        cells = visible_cells(layout, line)
        if cells > width:
            raise ValueError(f"scenario title uses {cells}/{width} cells")
        centered.append("<blank>" * ((width - cells) // 2) + line)
    return LINE_BREAK.join(lines[:first] + centered + lines[last + 1:])


def reflow(layout: Layout, text: str, width: int, max_lines: int,
           page_prefix: str = "", *, center_titles: bool = False) -> str:
    """Wrap the pages that are prose; leave the ones that are a layout."""
    out = []
    for page in split_pages(text, page_prefix):
        if any(mark in page for mark in LAID_OUT):
            out.append(center_title_page(layout, page, width) if center_titles else page)
        else:
            out.append(wrap_stream(layout, page, width))
    return split_tall_pages(PAGE_SEPARATOR.join(out), max_lines, page_prefix)


def join_pages(pages: list[str], page_prefix: str) -> str:
    """Put the pages back together, each one re-entering the visible window.

    The prefix belongs to a page that has something on it. A record that ends
    on `<wait><page>` splits with an empty page after the last break, and
    prefixing that one would append a blank line the record never had.
    """
    out = pages[:1]
    for page in pages[1:]:
        out.append((page_prefix + page) if page else page)
    return PAGE_SEPARATOR.join(out)


# What a finished thought ends on. A page that has to be split should be split
# after one of these, so the reader is not asked for a keypress in the middle of
# a clause.
SENTENCE_END = "…!?.:»」,—)"


def page_cut(lines: list[str], max_lines: int) -> int:
    """How many lines to leave on a page that does not fit.

    As many as the window holds, unless one of them ends a sentence — then the
    last such line, because a break the reader expects is worth more than a
    full page. Never zero: a single line that ends nothing still has to go
    somewhere.
    """
    for n in range(min(max_lines, len(lines) - 1), 0, -1):
        tail = TAG_RE.sub(" ", lines[n - 1]).strip()
        if tail and tail[-1] in SENTENCE_END:
            return n
    return max_lines


def split_tall_pages(text: str, max_lines: int, page_prefix: str = "") -> str:
    """Turn the line break that would overflow a page into a page break."""
    out = []
    for page in split_pages(text, page_prefix):
        if any(mark in page for mark in LAID_OUT):
            out.append(page)
            continue
        lines = page.split(LINE_BREAK)
        while len(lines) > max_lines:
            cut = page_cut(lines, max_lines)
            out.append(LINE_BREAK.join(lines[:cut]))
            lines = lines[cut:]
        out.append(LINE_BREAK.join(lines))
    return join_pages(out, page_prefix)


def source_page_prefixes(
    game: str, font: dict[int, str]
) -> dict[tuple[int, int], str]:
    """Infer context-specific page prefixes from the original script.

    Some callers position the first post-page row above the visible window.
    Their source records consistently emit ``<blank><line>`` after every
    internal page break to enter the first visible row. This is a property of
    the caller, not of translated prose, so generated pages must inherit it.
    """
    scen = Path("work", game, "extracted", "SCEN.DAT")
    found: dict[tuple[int, int], list[str]] = {}
    for chunk in read_chunks(scen.read_bytes()):
        reader = Reader(font, chunk)
        for part, strings in enumerate(chunk.parts):
            for raw in strings:
                if not raw:
                    continue
                text = reader.decode(raw, expand=False)
                for tail in text.split(PAGE_SEPARATOR)[1:]:
                    if not tail:
                        continue
                    prefix = ""
                    while True:
                        tag = next((tag for tag in PAGE_PREFIX_TAGS
                                    if tail.startswith(tag, len(prefix))), None)
                        if tag is None:
                            break
                        prefix += tag
                    found.setdefault((chunk.index, part), []).append(prefix)
    return {key: values[0] for key, values in found.items()
            if len(values) >= 2 and values[0]
            and all(v == values[0] for v in values)}


def name_table(game: str, lang_names: Path | None = None) -> dict[int, str]:
    """`<name:N>` to the text it draws, from the translated shared table."""
    font = load_charmap_csv(Path("data/common/font_mapping/l1_2_font_map.csv"))
    chunk = next(iter(read_chunks(
        Path("work", game, "extracted", "SCEN.DAT").read_bytes())))
    reader = Reader(font, chunk)
    out = {}
    shared = read_pack(lang_names) if lang_names and lang_names.exists() else {}
    for si, raw in enumerate(chunk.part(chunk.name_part)):
        text = shared.get((NAME_PART, si)) or (reader.decode(raw) if raw else "")
        out[si - 1] = text
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_language_args(ap)
    add_game_args(ap, default="l1")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("chunks", nargs="*", type=int)
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--max-lines", type=int, default=None)
    ap.add_argument("--assignments", default=None)
    ap.add_argument("--parts", default="5,7",
                    help="Parts to re-flow: dialogue and the briefing cards.")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    game = game_from_args(args)
    release = release_from_args(args, platform="ps1")
    lang = language_from_args(args)
    root = lang.script_dir
    windows = {int(k): tuple(v) for k, v in (lang.windows or {}).items()}
    font = load_charmap_csv(game.font_map)
    plane = merged_plane(font, load_assignments(
        slot_table(args.assignments, lang, release)))
    writer = Writer(plane, fullwidth_units=set(lang.fullwidth_units))
    layout = layout_for(name_table(game.code, root / "shared.txt"), writer)
    page_prefixes = source_page_prefixes(game.code, font)
    parts = {int(p) for p in args.parts.split(",")}

    changed = 0
    for pack in sorted(root.glob("*.txt")):
        chunk_match = re.search(r"chunk_(\d+)", pack.name)
        chunk_index = int(chunk_match.group(1)) if chunk_match else None
        if args.chunks:
            if chunk_index is None or chunk_index not in args.chunks:
                continue
        out_lines: list[str] = []
        touched = False
        part = None
        for raw in pack.read_text(encoding="utf-8").splitlines():
            header = re.match(r"# part (\d+)", raw)
            if header:
                part = int(header.group(1))
            if "\t" not in raw or raw.startswith("#") or part not in parts:
                out_lines.append(raw)
                continue
            index, _, text = raw.partition("\t")
            width, max_lines = windows.get(
                part, (lang.window_width, lang.max_lines))
            width = args.width or width
            max_lines = args.max_lines or max_lines
            page_prefix = page_prefixes.get((chunk_index, part), "")
            fixed = reflow(layout, text, width, max_lines, page_prefix,
                           center_titles=part == 7)
            if fixed != text:
                touched = True
                changed += 1
            out_lines.append(f"{index}\t{fixed}")
        if touched and not args.dry_run:
            pack.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"{game.code}/{lang.code}: {changed} record(s) re-flowed to "
          f"{ {p: windows.get(p) for p in sorted(parts)} }")
    sys.exit(0)


if __name__ == "__main__":
    main()
