#!/usr/bin/env python3
"""What a target language needs from a glyph plane: single tiles and pairs.

This is the language half of font packing, and it does not depend on which
game's plane the tiles end up in — a Russian word tiles the same way whether
the cell comes from Langrisser V's `SYSTEM.BIN` or Langrisser I & II's
`FONT.DAT`. Both allocators call `needed_units` and then spend their own
sacrificial slots in the order it returns.

The subtle part is `continuity_pairs`. A pair tile holds two half-width
characters in one native cell, so an odd-length word has two ways to tile and
the wrong one strands a full-width letter in the middle of narrow ones. Picking
pairs by frequency alone gets this wrong, and it also misses the pairs that
span a space, which are what keep word edges from doubling the inter-word gap.
"""
from __future__ import annotations

import collections
import re

WORD_RE = re.compile(r"[\w'.,]+", re.UNICODE)
ALPHA_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
HYPHENATED_WORD_RE = re.compile(
    r"[^\W_]+(?:-[^\W_]+)+",
    re.UNICODE,
)
SPACE_LETTER_RE = re.compile(r" ([^\W_])", re.UNICODE)
LETTER_SPACE_RE = re.compile(r"([^\W_]) (?=[^\W_])", re.UNICODE)
PUNCT_SPACE_RE = re.compile(r"([,\.…？！:]) ")
LETTER_COLON_RE = re.compile(r"([^\W_]):", re.UNICODE)
# A mark that ends a sentence leaves the same hole a colon does: on its own it
# takes a whole cell for a stroke of ink, and the word before it ends half a
# cell early. `SENTENCE_TAIL_RE` asks for the pair that closes both — a letter
# or another mark, then the mark — and `SPACE_DASH_RE` for the dash's leading
# space, which is not a word character and so is missed by `SPACE_LETTER_RE`.
# The full stop and the comma end a word the same way. Left out, each takes
# a whole cell for a speck of ink and the word before it reads as if it had
# a space in front of the mark.
SENTENCE_TAIL_MARKS = "!?….,"
SENTENCE_TAIL_RE = re.compile(
    rf"([^\W_]|[{SENTENCE_TAIL_MARKS}])([{SENTENCE_TAIL_MARKS}])", re.UNICODE)
SPACE_DASH_RE = re.compile(r" (—)")
SINGLE_PUNCTUATION = "'.,…()"
PAIR_PUNCTUATION = "'.,"
PUNCT_PAIRS = ("！？", "？！", " -")


def ranked_pairs(menu_pairs, continuity, script_pairs, spacing_pairs) -> list[str]:
    """The order slots are handed out in, most valuable first.

    Word integrity outranks spacing cosmetics: a missing word pair is a hole
    inside a word, while a missing letter-space pair only makes that letter
    half a cell wider. Menu labels come first because a menu's width is fixed.
    """
    order: list[str] = []
    seen: set[str] = set()
    for group in (menu_pairs, continuity, script_pairs, spacing_pairs):
        for pair, _count in group.most_common():
            if pair not in seen:
                seen.add(pair)
                order.append(pair)
    return order


def is_pair_tail(ch: str) -> bool:
    return ch.islower() or ch.isdigit() or ch in PAIR_PUNCTUATION


def word_pairs(w: str, compact_caps: bool = False):
    """Every usable adjacent pair in a word.

    Codec.encode chooses the globally cheapest tiling. Supplying only one
    greedy tiling prevents it from shifting pair boundaries to avoid an
    interior single glyph or to combine the preceding space with the first
    letter. A capital is still allowed only at the start of a word; all-caps
    words stay native full-width singles.

    `compact_caps` drops that restriction for a script that writes prose in
    capitals — a heading, a shouted line — where full-width singles make the
    run twice the width of the sentence around it. The pairs have to exist
    before the tiler can use them, so they are asked for here.
    """
    if len(w) == 2 and w.isupper():
        yield w
        return
    for i in range(len(w) - 1):
        a, b = w[i], w[i + 1]
        ok = (is_pair_tail(b) or (compact_caps and b.isupper())) and (
            is_pair_tail(a) or (a.isupper() and (compact_caps or i == 0))
        )
        if ok:
            yield w[i : i + 2]


def hyphen_boundary_pairs(word: str, both: bool = False):
    """Yield the boundary pairs needed for a gap-free hyphenated word.

    A pair font puts two half-width characters in one native cell. Without a
    pair crossing each hyphen, the standalone narrow hyphen or adjacent letter
    leaves half a cell blank and makes ``Наконец-то`` look like
    ``Наконец -то``. Choose one boundary pair per hyphen according to the
    current segment parity, so the whole word tiles tightly without spending
    two scarce glyph slots on both ``letter-`` and ``-letter``.

    That parity is the word's own, which holds only while the word starts on a
    cell boundary. A pair that carries the preceding space (`` Э``) shifts the
    word half a cell and makes the other boundary the right one, so the tiler
    is left choosing between a stranded hyphen and a stranded letter. Where the
    slot pool has room, `both` asks for either boundary and lets the tiler pick
    the one the surrounding line actually needs.
    """
    if both:
        parts = word.split("-")
        for i in range(len(parts) - 1):
            yield parts[i][-1] + "-"
            yield "-" + parts[i + 1][0]
        return
    parts = word.split("-")
    consumed_prefix = 0
    for i in range(len(parts) - 1):
        left = parts[i]
        right = parts[i + 1]
        available = len(left) - consumed_prefix
        if available % 2:
            yield left[-1] + "-"
            consumed_prefix = 0
        else:
            yield "-" + right[0]
            consumed_prefix = 1


def continuity_pairs(texts: list[str], known: set[str],
                     frequency: collections.Counter,
                     compact_caps: bool = False) -> collections.Counter:
    """Pairs needed to avoid full-cell singleton letters inside words.

    Odd-length words can tile from either edge, including a neighbouring
    space. Choose the alignment requiring the fewest new pair glyphs; normal
    pair frequency breaks ties so the selected additions remain reusable.
    """
    out: collections.Counter = collections.Counter()
    available = set(known)
    for text in texts:
        for match in ALPHA_WORD_RE.finditer(text):
            word = match.group(0)
            if len(word) < 2:
                continue
            valid = set(word_pairs(word, compact_caps))
            options: list[list[str]] = []

            even = [word[i:i + 2] for i in range(0, len(word) - 1, 2)]
            if all(pair in valid for pair in even):
                if len(word) % 2 == 0:
                    options.append(even)
                elif match.end() < len(text) and text[match.end()] == " ":
                    options.append([*even, word[-1] + " "])

            if len(word) % 2:
                odd = [word[i:i + 2] for i in range(1, len(word) - 1, 2)]
                if (
                    match.start() > 0
                    and text[match.start() - 1] == " "
                    and all(pair in valid for pair in odd)
                ):
                    options.append([" " + word[0], *odd])

            # A boundary singleton is still preferable to an interior one when
            # punctuation prevents a space pair.
            if not options:
                options.append(even)

            def score(option: list[str]) -> tuple[int, int]:
                missing = {pair for pair in option if pair not in available}
                return len(missing), -sum(frequency[pair] for pair in option)

            chosen = min(options, key=score)
            for pair in chosen:
                if pair not in available:
                    out[pair] += 1
                    available.add(pair)
    return out


def needed_units(script_texts: list[str], menu_texts: list[str] | None = None,
                 extra_singles: str = "", forced_pairs: list[str] | None = None,
                 existing_units: set[str] | None = None,
                 spare_slots: bool = False,
                 compact_caps_runs: bool = False):
    """Return singles and prioritized pair groups needed by target text.

    `script_texts` are dialogue-shaped: room to breathe, lowercase pairs
    chosen by frequency. `menu_texts` are labels that must fit a fixed number
    of cells, so they get the full pairing rules and absolute priority.

    Menu labels must fit fixed slot counts, so they get the full pairing
    rules (capital-initial, digits, punctuation) and absolute priority.
    Spacing pairs are optional encodings that improve readability and save
    tokens: leading/trailing space pairs keep half-width word edges from
    visually doubling the inter-word gap, punctuation-space pairs render
    punctuation plus a narrow trailing gap, and letter-colon pairs avoid a
    visible gap after narrow word tails like "Earth:".
    Script dialogs have room: lowercase pairs only, prioritized by frequency,
    assigned while the sacrificial pool lasts.

    `spare_slots` asks for the pairs that are only worth a slot where slots
    are not the binding constraint: both boundaries around every hyphen rather
    than the one the word's own parity wants (see `hyphen_boundary_pairs`), and
    the sentence-ending marks, which otherwise take a full cell each.

    `compact_caps_runs` asks for the capital-capital pairs a script needs when
    its capitals are prose rather than menu labels. It must match the tiler's
    flag of the same name: the tiler will pair a caps run only if the pairs
    were asked for here, and asking for them without tiling that way spends
    slots on units nothing draws.
    """
    # Callers pass text with control tags already replaced by a space: no
    # codec forms a pair across a tag, and joining the halves would demand
    # phantom pairs like ",п" out of a line break. Which sequences are tags
    # is the one part of this that differs per engine.
    menu_texts = list(menu_texts or [])

    singles: set[str] = set()
    menu_pairs: collections.Counter = collections.Counter()
    spacing_pairs: collections.Counter = collections.Counter()
    script_pairs: collections.Counter = collections.Counter()
    singles.update(extra_singles)
    for pair in forced_pairs or []:
        menu_pairs[pair] += 1_000_000

    def pairs_of(word: str):
        return word_pairs(word, compact_caps_runs)

    def collect_spacing(text: str, target: collections.Counter,
                        boundary_target: collections.Counter | None = None) -> None:
        target.update(
            " " + match.group(1)
            for match in SPACE_LETTER_RE.finditer(text)
        )
        target.update(
            match.group(1) + " "
            for match in LETTER_SPACE_RE.finditer(text)
        )
        target.update(
            match.group(1) + " "
            for match in PUNCT_SPACE_RE.finditer(text)
        )
        (boundary_target if boundary_target is not None else target).update(
            match.group(1) + ":"
            for match in LETTER_COLON_RE.finditer(text)
        )
        for match in HYPHENATED_WORD_RE.finditer(text):
            (boundary_target if boundary_target is not None
             else target).update(hyphen_boundary_pairs(
                 match.group(0), spare_slots))
        if not spare_slots:
            return
        (boundary_target if boundary_target is not None else target).update(
            match.group(1) + match.group(2)
            for match in SENTENCE_TAIL_RE.finditer(text))
        target.update(" " + match.group(1)
                      for match in SPACE_DASH_RE.finditer(text))

    # A missing boundary pair leaves a mid-word hole ("Наконец ‑то"), the
    # same artifact continuity pairs exist to prevent, so dialog hyphen
    # pairs rank with continuity instead of the cosmetic spacing tier. A
    # mark that closes a word - a full stop, a comma, a colon - detaches
    # the same way, so those go there too.
    script_boundaries: collections.Counter = collections.Counter()
    for t in script_texts:
        for ch in t:
            if ch.islower() or ch in SINGLE_PUNCTUATION:
                singles.add(ch)
        collect_spacing(t, spacing_pairs, script_boundaries)
    for t in menu_texts:
        for ch in t:
            if ch.islower() or ch in SINGLE_PUNCTUATION:
                singles.add(ch)
        collect_spacing(t, menu_pairs)
    for p in PUNCT_PAIRS:
        menu_pairs[p] += 1_000_000
    for t in menu_texts:
        for m in WORD_RE.finditer(t):
            for p in pairs_of(m.group(0)):
                menu_pairs[p] += 1
    for t in script_texts:
        for m in WORD_RE.finditer(t):
            for p in pairs_of(m.group(0)):
                script_pairs[p] += 1
    continuity = continuity_pairs(
        script_texts,
        set(existing_units or ()) | set(menu_pairs),
        script_pairs,
        compact_caps_runs,
    )
    if not compact_caps_runs:
        # An all-caps dialog word with no pairs renders uniformly (every
        # letter fullwidth), which reads fine; holes appear only when it is
        # partially paired. So dialog caps-caps pairs are not demanded at
        # all, freeing their slots for lowercase word pairs. Menu labels
        # keep theirs: menu widths depend on packing.
        for p in [p for p in continuity
                  if len(p) == 2 and p[0].isupper() and p[1].isupper()]:
            del continuity[p]
    # Boost so even a once-used boundary outranks rare in-word pairs: a
    # split like "кое ‑как" reads worse than one thin letter elsewhere.
    for p, c in script_boundaries.items():
        continuity[p] += c + 4
    return singles, menu_pairs, spacing_pairs, continuity, script_pairs




# Punctuation that must never start a line: it has to stay with the word it
# follows. A break is never opened before a run made only of these (e.g. a word
# and its "？", "！", "?!", "…" must wrap together, not apart). "・" is excluded:
# it is the choice/list bullet and is meant to start a line.
PUNCT_RUN_CHARS = set("？！?!…‥。、，．：；:;,.")


def is_punct_run(s: str) -> bool:
    return bool(s) and all(ch in PUNCT_RUN_CHARS for ch in s)


def wrap_cells(text: str, width: int, measure, line_break: str) -> str:
    """Greedy word wrap by rendered width, in cells. Words are never split.

    `measure` returns the cell width of a candidate line, which is the only
    engine-specific part: what a cell costs depends on which pairs the plane
    carries.
    """
    lines: list[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if measure(cand) <= width:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return line_break.join(lines)



# Tiling a line into the one- and two-character units a plane can draw. Moved
# here from Langrisser V's codec unchanged: `has_unit` says which units exist
# and `cost` what one is worth to the caller — a token there, a byte or two
# here — and the rest, including the look of a lone capital or a stranded
# lowercase, is the same problem in both engines.

def caps_run_len(text: str, i: int) -> int:
    """Length of the maximal uppercase-letter run containing text[i]."""
    def caps(ch: str) -> bool:
        return ch.isalpha() and ch.isupper()
    if not caps(text[i]):
        return 0
    a = i
    while a > 0 and caps(text[a - 1]):
        a -= 1
    b = i
    while b + 1 < len(text) and caps(text[b + 1]):
        b += 1
    return b - a + 1


def fullwidth_cap_at(text: str, i: int, fullwidth_units: set[str]) -> bool:
    """Whether the capital at *i* must occupy a centered full-size tile.

    The unit is the whole uppercase run, so a pack names the label it means
    (`АТ`, `СЦЕНАРИЙ`) and not a fragment of one.
    """
    if not (0 <= i < len(text) and text[i].isalpha() and text[i].isupper()):
        return False
    run_len = caps_run_len(text, i)
    a = i
    while a > 0 and text[a - 1].isalpha() and text[a - 1].isupper():
        a -= 1
    return text[a:a + run_len] in fullwidth_units


def visual_penalty(text: str, i: int, width: int,
                   compact_interword_spaces: bool = False,
                   compact_caps_runs: bool = False) -> int:
    if width != 1:
        return 0
    ch = text[i]
    if ch.isupper():
        # Compact headings should not strand one full-size capital among
        # paired letters. A boundary pair with the adjacent space can often
        # tile the whole odd-length word uniformly.
        if compact_caps_runs and caps_run_len(text, i) >= 3:
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            return 20 if prev.isupper() and nxt.isupper() else 10
        # Lone capital followed by lowercase: the centered native glyph
        # leaves a gap before the left-aligned tail ("Y es", "Г из").
        # All-caps words (HARD, MP) stay penalty-free.
        nxt = text[i + 1] if i + 1 < len(text) else ""
        return 10 if nxt.islower() else 0
    if ch.islower():
        # A single lowercase is seamless at the end of a word, slightly
        # off elsewhere (half-cell gap before the next pair or hyphen).
        nxt = text[i + 1] if i + 1 < len(text) else ""
        return 1 if nxt.isalpha() or nxt == "-" else 0
    if ch == "-":
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        # A native standalone hyphen occupies a full cell despite its
        # narrow ink. Prefer an allocated boundary pair inside words.
        return 2 if prev.isalpha() or nxt.isalpha() else 0
    if ch == " " and compact_interword_spaces:
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        # A space of its own is a whole empty cell between two words, which
        # is the widest hole a line can have; the pairs that carry a space
        # next to a letter exist precisely to avoid it. Worth more than a
        # stranded hyphen, so a tie is broken towards spending the hyphen.
        return 3 if prev.isalpha() and nxt.isalpha() else 0
    return 0


def tile_text(text: str, has_unit, cost=None, base_pos: int = 0,
              compact_interword_spaces: bool = False,
              compact_caps_runs: bool = False,
              fullwidth_units: set[str] | None = None) -> list[str]:
    n = len(text)
    fullwidth_units = fullwidth_units or set()
    if cost is None:
        def cost(piece):
            return 1
    # dp[i] = (cost, visual_penalty, piece_list)
    dp: list[tuple[int, int, list[str]] | None] = [None] * (n + 1)
    dp[n] = (0, 0, [])
    for i in range(n - 1, -1, -1):
        best: tuple[int, int, list[str]] | None = None
        for width in (2, 1):
            piece = text[i : i + width]
            if len(piece) != width:
                continue
            # An explicitly fullwidth caps unit must consist entirely of
            # centered singles. This also rejects a boundary pair such as
            # "Т " in "АТ выросла", not only the "АТ" pair itself.
            if (width == 2 and any(
                    fullwidth_cap_at(text, pos, fullwidth_units)
                    for pos in (i, i + 1))):
                continue
            # An all-caps word of three or more letters renders as uniform
            # fullwidth singles; pairing part of it (e.g. a menu pair like НА
            # inside ВНИМАНИЕ) would make it lumpy. Preserve the established
            # boundary-spacing behavior used by existing language packs.
            #
            # `compact_caps_runs` turns that off for a script whose capitals
            # are prose rather than menu labels — a shouted line, a heading
            # written in caps — where full-size singles make the run twice the
            # width of the sentence it belongs to. The labels that do want the
            # full cell are then the ones the pack names in `fullwidth_units`,
            # checked above, instead of every run of three.
            if (width == 2 and not compact_caps_runs
                    and piece.isalpha() and piece.isupper()
                    and caps_run_len(text, i) >= 3):
                continue
            tok = piece if has_unit(piece) else None
            tail = dp[i + width]
            if tok is None or tail is None:
                continue
            cand = (
                cost(piece) + tail[0],
                visual_penalty(text, i, width, compact_interword_spaces,
                               compact_caps_runs)
                + tail[1],
                [tok] + tail[2],
            )
            if best is None or cand[:2] < best[:2]:
                best = cand
        if best is not None:
            dp[i] = best
    if dp[0] is None:
        for i, ch in enumerate(text):
            if not has_unit(ch) and not has_unit(text[i : i + 2]):
                raise ValueError(
                    f"cannot encode character {ch!r} at position {base_pos + i}"
                )
        raise ValueError(f"cannot encode text segment at position {base_pos}")
    return dp[0][2]
