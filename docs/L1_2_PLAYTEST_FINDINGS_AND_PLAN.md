# Langrisser I & II playtest findings and remediation plan

Status: investigation and partial inventory fixes in progress; no corrected
PPF built or runtime-accepted.
Recorded: 2026-09-20. Baseline: `f95dd253b5b372401a0f89edbc4f0a544fdd21c9`.

This document records the first two scenarios of the user's L1 playtest,
including the opening quiz and the briefing before scenario 3. Its purpose is
to fix the underlying pipeline and every affected consumer, rather than shorten
or patch only the reported lines. The investigation also checks applicability
to L2, which shares the disc, font assignments and tooling.

The existing uncommitted README update predates this investigation. Neither
that update nor this document establishes release readiness. The earlier
editorial completion gate did not include runtime acceptance, and these reports
demonstrate why that distinction matters.

## Evidence and reproducibility

- Original files: `work/l1/extracted/`, `work/l2/extracted/` and the release's
  original data track under `iso/l1-2-ps1-jp/`.
- Existing build, dated August 22: `work/build/l1-2-ps1-jp/`. No rebuild was
  performed during this investigation.
- Runtime evidence: `work/sstates/SLPM-86798_2.sav` (SAVE), `_3.sav`
  (Hawking's class preview), `_4.sav` (scenario 3 title).
- Derived evidence: `work/l1-2/playtest-20260920/`. `inspect_states.py` extracts
  the embedded screenshots, RAM and VRAM; `audit.py` inventories width
  candidates, MAP cells, class strings and movie sectors into `audit.json`.
  Run these with the project's `.venv/bin/python`; the audit also needs
  `PYTHONPATH=/workspace` when launched by its file path.
- Static analysis: `work/l1-2/current_l1_disasm.txt`, the original Ghidra L12
  project opened read-only, and derived decompilations in the evidence folder.
  The reusable `InspectFunctions.java` script does not modify the program.
- Save-state headers are version 87. Header and compression layout were checked
  against [DuckStation's save-state declaration](https://github.com/stenzek/duckstation/blob/master/src/core/save_state_version.h)
  and the local source's Bus/GPU serialization. Screenshots alone are scaled
  256 x 192 previews; native framebuffer inspection uses the extracted VRAM.

All three states contain a byte-identical copy of the existing translated
`FONT.ru.DAT` at RAM offset `0x170400`. In state 3, all 3,132 EXE bytes changed
by the existing build match the translated executable in RAM. This rules out
an entirely unpatched EXE or a different font for that state's observed card;
it is not a claim that every file on the user's disc has been fingerprinted.

State SHA-256 values:

| State | SHA-256 |
| --- | --- |
| 2 | `ab60fe856c2f45adee11bb178f39a235fc771ec38cdd80532e426c39a78c1b2e` |
| 3 | `4985b88004280b8d0f46561305c759e0183bef7b7e98c2f90916e2ed17457ac7` |
| 4 | `f4c7da46d193340222d432cdf86f393e35e8f027bb3980556b298cba6fbf2ed9` |

## Findings by reported issue

### 1. Damaged final letter in a quiz answer — unresolved runtime cause

The user clarified that the damaged character is the final lowercase letter
in the answer meaning "I am enough on my own", not a character in the quiz
question. The record is L1 `chunk_020`, part 5, record 69.

The tracked text and decoded built record agree. Under the exact generated
font table, the answer occupies 13 cells. Its final tile is slot 148, a
two-letter tile ending in the reported letter. Its 18-byte bitmap contains an
intact letter; the final letter occupies columns 7 through 11 of that tile.
The answer-list function `0x8003368C` maps 14 cells for each of three choices.
Consequently the confirmed 15-versus-14 dialogue-width error below does not
explain this specific 13-cell answer.

No supplied state captures this quiz answer. A cause such as clipping,
overwriting of the texture, a cursor interaction, or sampling cannot yet be
selected from the evidence. Do not mark this issue solved by globally reducing
text width, and do not replace the letter merely because its screen image is
wrong.

Required closure: capture the displayed answer, its RAM font, uploaded texture,
draw packets and selected/unselected choice states. Compare the final tile's
pixels through each stage. Test the same tile at other positions, other tiles
at the same position, and every answer row. Check native/software output as
well as the user's renderer settings. A renderer comparison is a diagnostic,
not a substitute for establishing which stage damages the pixels.

### 2. FMV subtitles — missing feature for an independent rendering path

The disc has a separate `/MOVIE.EXE`. The L1/L2 builder patches game scripts,
fonts, EXEs, MAP/IMG assets and launcher credits; it has no movie subtitle
stage. Translating SCEN cannot add subtitles to this independent player.

A fresh filesystem and sector inventory finds **21 STR files**, all with
256 x 240 video headers. The format document's older count of 22 must be
reconciled before it is used as a completeness target. The inventory includes
`MASAYA`, `PSOP`, `OP02`, `OP`, `PR`, `INT`, `ED`, `E_J`, and the `S_*` files.
The audit records each file's LBA, size, unique frame count and sector submodes.
Most streams contain interleaved XA audio; the logo differs. Movie membership
in L1 versus L2, spoken-content coverage and exact presentation timing have
not yet been established from the playback call sites.

Plan a release-wide movie manifest and JP transcript/timing workflow. First
trace movie selection, frame presentation, skipping and return-to-game in
`MOVIE.EXE`. Evaluate a frame-synchronized overlay against fixed-budget MDEC
re-encoding. Neither is yet a proven implementation choice. An overlay needs
proven executable/RAM/VRAM space and correct draw ordering; re-encoding must
fit each original frame/sector budget without shifting XA audio or ISO extents.
Ordinary Form-1 ISO injection must not be assumed sufficient for interleaved
STR sectors. No PS1 file or track may grow.

Acceptance must cover every voiced movie in the agreed game scope, all entry
paths, skips, audio synchronization, readable timing and unchanged audio/data
track boundaries. Shared movie-player changes also require L2 regression tests.

### 3. Briefing pages underuse available rows — confirmed layout mismatch

Example: L1 `chunk_000`, part 7, record 0, the opening legendary-sword synopsis.
It contains authored narration pages of three, four and two lines. The current
wrapper keeps existing page separators; it splits tall pages but does not
combine short narration pages.

The L1 briefing function `0x800603CC` creates **eight** text strips, each
mapping **16** glyph cells, with rows placed three 8-pixel tiles apart. It
then renders part 7 at texture position `(0x380, 0x80)`. The L1 pack instead
declares part 7 as **17 x 7**; L2 declares **17 x 8**. These are inferred
source maxima, not faithful descriptions of this measured L1 renderer.

The task is to model title, narration and objectives as separate page roles,
then repaginate narration using the verified visible rows. Preserve deliberate
scene/page boundaries, title layout and objective structure. Confirm first-page
and post-page cursor origins before treating every one of the eight mapped
strips as usable prose. Do not merge all `<wait><page>` boundaries indiscriminately.

### 4. Missing dialogue and briefing endings — confirmed systemic width error

Representative tracked/built records retain the supposedly missing letters:
L1 `000/5/1`, `000/5/3`, `000/5/24`, `001/5/2`, `001/5/7`, `001/5/11`,
`001/7/0`, and `002/7/0` (chunk/part/record).

`0x800331E0` maps ordinary dialogue rows using `0x8001C4F4(..., 0x0E)`:
**14 cells**, or 168 pixels of the 12-pixel text plane. Its special branch
for game states `0x15/0x16` uses 15 cells. The wrapper and validator permit
15 cells for all part-5 text. For example, the lines ending in "old friend",
"walls" and "I have been feeling" each encode to 15 cells. The last cell
is therefore written into the texture but falls outside the ordinary displayed
span. The runtime does not automatically wrap the excess.

The same discrepancy affects briefing text: the builder permits 17 cells,
whereas the L1 briefing path maps 16. The line ending in "Prince" in scenario
2 uses 17 cells. Other reported briefing endings follow the same pattern.

An audit under the current generated font table found:

| Pack | Part-5 lines above 14 cells | Distinct part-5 records | Part-7 lines above 16 cells | Distinct part-7 records |
| --- | ---: | ---: | ---: | ---: |
| L1 RU | 224 | 203 | 29 | 16 |
| L2 RU | 2,266 | 1,967 | 691 | 447 |

These are **candidates under the stated thresholds**, not counts of confirmed
visible failures. Part 5 includes special callers, and L2 renderer geometry
must be verified in its own executable before assigning those thresholds to
all its records. The audit also does not yet expand every dynamic composite
message. Full candidate coordinates and text are in `audit.json`.

The ordinary L1 function maps four text strips, while the pack's default
height is three. That does not alone prove that four rows are safe in every
dialogue: portraits, state, page callbacks and caller placement need separate
contracts. Geometry must be selected by runtime consumer, not just part number.

### 5. Unnatural dialogue — confirmed editorial issues, not only wrapping

Partial editorial correction (2026-09-25): L1 `001/5/7` now uses the
idiomatic Russian expression for undertaking a pilgrimage. Checked directly
against original `SCEN.DAT`: `私達は巡礼の旅を行っている者です`;
the following Salrath destination and unfinished explanation are unchanged.
No meaning was shortened. This does not close the full editorial pass or
the pending corpus-wide reflow with corrected renderer contracts.

L1 `000/5/11` is also corrected: the original
`指揮官も、傷を負ったら無理せず治療するのだ！` states a rule for
wounded commanders, not a personal address to someone named Commander.
The replacement retains `<name:32>` (the runtime role label), healing and
the prohibition on overexertion, with impersonal grammar valid for either
gender. The new sentence fits three rows at 14 cells under the protected
assignment table. Neither correction incurs compression debt. Remaining
dialogue, recipient dispatch and assembled UI still require review.

- L1 `000/5/11`: JP addresses the commander role and instructs wounded
  commanders to heal instead of overexerting themselves. The current wording
  makes the shared role reference sound like an awkward personal address.
  Review the whole tutorial exchange, including who speaks and who is addressed.
- L1 `001/5/7`: JP describes people undertaking a pilgrimage. The current
  Russian construction is an unnatural literal rendering. This is present in
  the authored text and survives into the build.

The previous proofreading ledger contains speaker, confidence and evidence,
but no addressee or assembled-screen context. Its generic attribution evidence
does not establish every grammatical choice. Reopen editorial acceptance for
all L1 dialogue and UI templates with explicit speaker/addressee and role
reference review, rather than approving two isolated rewrites. L2 shares the
need for this process, but has not received an equivalent full editorial audit
in this investigation.

### 6. Masculine insult addressed to Jessica — confirmed context failure

L1 `000/5/56` contains the masculine insult reported by the user. JP has a
gender-neutral insult; the user's encounter establishes Jessica as its target.
The ledger attributes the speaker to Digos but does not record the target.

Determine from battle-event dispatch whether this record is Jessica-specific
or reusable against multiple opponents. If reusable, its translation must
remain valid for every supported target; if specific, preserve that target's
grammar. Audit taunts, defeats, heals, rewards and other reused battle lines
across scenarios, and record recipient scope in the editorial model. Knowing
the speaker's gender is insufficient to validate an insult aimed at someone else.

### 7. Garbage before the button prompt — exact cause reproduced from bytes

The visible prefix comes from EXE-held script bytes, not from corruption of
SCEN part 0 record 102, which correctly contains the button instruction.
L1 function `0x8005FC58` copies the literal at RAM `0x8007EB5C`
(EXE file offset `0x6F35C`) before appending that SCEN record.

The literal is `FB F6 A0 FB F7 00`: button icon slot 1502, native character
slot 150 (JP "or"), and button icon slot 1503. The current generated font
assignments replace these with Russian pairs. Decoding those pairs produces
exactly the reported garbage prefix.

`l12_font_slots.survey` inventories SCEN, while its free-slot selection treats
unnamed map entries as cheap candidates. The icons have empty character fields,
so their symbol status is lost when the allocator uses the character-only map.
Slot 150 is another live EXE consumer absent from the SCEN-only inventory.
Both games share this font; the audit records the same literal's offsets in
both executables.

Fix the ownership model before translating the prefix: reserve symbols by
explicit role and inventory all external consumers, including literal streams,
immediate glyph codes, converters, credits and overlays. Translate/re-encode
complete external strings where necessary. A slot becomes reusable only when
every original consumer is replaced or proved unreachable. Add a build gate
that expands the actual EXE-prefix-plus-SCEN message with the shipped font.

### 8. SAVE heading and corrupted bottom option — two confirmed coverage gaps

SAVE heading implementation (2026-09-22): both packs now translate its four
cells. Isolated UI builds pass; all four cells were reconstructed from the
output MAP codes and output IMG tiles and compared to the intended glyphs.
L1 reuses existing cells; L2 allocates one additional cell and retains one
spare. Runtime acceptance and the remaining save/load messages are open.

State 2 shows the untranslated SAVE heading and a mixed-script bottom option.
Both come from MAP.DAT's tile font, not the SCEN text plane:

- Entry 4 contains `SAVE`; it is harvested but has no translation in the UI pack.
- Entry 5 contains the "next scenario" option at tile row **9**. Its seven
  2 x 2 character blocks are absent from `l12_map.harvest`, which only scans
  even x/y coordinates. The translated font reuses a native character in this
  unmodified option, producing mixed Japanese/Russian output.
- Entry 6 also has text starting at odd x=1. It is missed for the same reason.
- Single-cell labels are excluded by the harvest's minimum run length. Even
  when they should remain native, they still matter to glyph-liveness accounting.

In addition, `plan_codes` receives translated MAP values but does not include
all untranslated MAP glyph consumers in its reserved set. Thus expanding the
translation list alone does not repair the allocation guarantee.

Inventory all MAP entries at every valid tile origin, handle overlap explicitly,
separate translation coverage from glyph liveness, and include unmodified MAP
consumers when allocating UI cells. Audit the SAVE/LOAD paths, next/continue,
empty, corrupt and unavailable-card messages in both games. The identical
source MAP files and shared scanner make this a disc-wide issue.

### 9. Apparent split inside a word and lost grammatical ending — two causes

The scenario 2 narration is L1 `001/7/0`. The built record retains the full
Prince ending; the 17-versus-16 briefing-width mismatch explains that missing
last cell. The Japanese describes escape with Narm's guidance, so the
reported overall event is present in the source; the broken display must not
be mistaken for evidence to rewrite that event.

The current tiler encodes the guard-related word at the start of the next line
as one standalone lowercase letter followed by pairs. That standalone letter
uses a whole 12-pixel cell but only about half its width for ink. It creates
an apparent internal space even though neither authored nor decoded text
contains a space there. This is a pixel-spacing problem, not loss of Unicode
text. The exact unit sequence is recoverable from `Writer.codec.encode` with
the build's generated assignments.

Audit all words after final wrapping under the actual shared L1/L2 font table,
including word starts/ends, punctuation, spaces and macro boundaries. Pair
planning and wrapping are coupled: a boundary created by wrapping can expose
a singleton that corpus-wide pair statistics did not eliminate. Preserve
ordinary spaces and meaning; do not fix typography by deleting spaces or
shortening narration. The existing phrase compressor's token-preserving
expansion invariant must remain in place.

### 10. Level-up messages — shared composition and editorial coverage gap

L1 shared part 0 records 52–59 supply the name, level-up wording, stat labels,
numeric growth suffixes and learned-skill text. They are fragments composed by
runtime code, not independent sentences. The current wording is authored,
including a masculine level-up verb and a verbose growth suffix.

Create a screen-level template inventory for all supported combinations:
male/female names, all stats, both growth amounts, learned skills and class
change. Define natural, gender-safe notification wording and compact stat
deltas such as a plus sign with the amount. Validate the entire composed
message, its font support and positions. Do not assume checking each fragment
against a 15-cell default bounds the final screen.

### 11. Japanese on Hawking's card — confirmed unhandled code-built label

Implementation status (2026-09-22): corrected in the shared small-label packer;
isolated L1/L2 UI builds and binary/pixel checks pass. Runtime acceptance pending.

State 3 shows the command-range label in Japanese. Native-framebuffer and RAM
packet inspection finds small-font slots `0x30..0x34` at x=192..224, y=40.

The static-map replacements already exist and match the patched EXE in RAM.
The missing consumer is instead `0x80039194`, whose loop calls
`0x8001B9E0(surface, i+0x17, 2, i+0x30)` five times. It builds the same label
directly from consecutive glyph indices, bypassing the patched static arrays.

The existing "complete" static-map inventory is therefore not a complete
inventory of every label producer. Add code-built producers to a shared
semantic-label inventory and check all unit-card/class-preview/shop variants,
not just Hawking. Map the corresponding L2 loop independently. Preserve native
slots still used elsewhere unless every consumer is deliberately converted.

### 12. Hawking class-change confirmation — confirmed composition overflow

The confirmation is built by `0x800395C0`: shared name record, an inserted
line break, the converted class name, and shared part 0 record 74. There is no
automatic separator or width reservation between the class name and suffix.

The actual EXE class encoding for Silver Knight is **10 cells**, including
mostly standalone letters. Measuring the same displayed Unicode through the
general script tiler would report only 6 cells, which is not the path used by
the class converter. The first line of the current confirmation suffix adds
another **7 cells**, giving **17** in a normal **14-cell** dialogue span.
This directly explains why the question loses the end of its first line.

The wording also turns a dynamic class-change template into an awkward
sentence. Redesign and validate the complete template against the converted
width of every selectable class and every name. Keep role/class terminology
consistent across the preview, confirmation and result. The static audit
enumerates class-name candidates; the applicable selection set must be
derived from the actual class tables, not assumed to be every pointer entry.

### 13. Scenario 3 title split unnecessarily — confirmed authored hard break

L1 `002/7/0` contains an explicit line break inside the title. The complete
two-word title occupies 6 cells with the built table. State 4 displays that
authored break, including the detached closing bracket.

`l12_rewrap` classifies a page containing `<number>` as laid out by hand and
leaves it unchanged. Thus it correctly preserves the supplied hard break, but
there is no separate title-layout validator to reject an unnecessary split or
recompute centering after font changes. Review every title page and generate
or validate its layout from semantic title text and the renderer contract.
Do not enable ordinary prose wrapping for title/objective pages as a shortcut.

## Systemic plan and dependencies

### Progress tracker

Updated: 2026-09-25. Static investigation and MAP inventory repairs are in
progress; the existing PPF has not been rebuilt or accepted as a fix.

| Step | Status | Evidence and remaining work |
| --- | --- | --- |
| 1. Evidence and renderer contracts | IN PROGRESS | SHA-256 and sizes of 40 source/build/state files preserved in `work/l1-2/playtest-20260920/baseline-sha256.json`. L2 dialogue and briefing spans verified below. Quiz capture, recipient dispatch and complete cursor/height contracts remain open. |
| 2. Ownership and allocation | IN PROGRESS | MAP scan covers every origin and reserves untranslated consumers. Reusing fixed target glyphs resolves the exposed allocation deficit. Complete external-consumer inventory remains open. |
| 3. Layout and composition | PENDING | Requires consumer contracts and actual converter widths. |
| 4. Corpus reflow and typography | PENDING | Requires the corrected shared allocation and layout. |
| 5. Contextual editorial review | PENDING | Earlier proofreading is not runtime/context acceptance. |
| 6. FMV subtitles | PENDING | Selection, player, timing and fixed-size implementation remain open. |
| 7. Release/runtime gates | PENDING | No corrected patch submitted for runtime acceptance yet. |

#### Step 1: verified L2 strip geometry

The original `work/l2/extracted/LANG2.EXE` confirms these paths independently
of L1. Instruction words were read back from the executable using its load
address; the existing disassembly was used to follow arguments and branches.

| Consumer | L2 entry | Confirmed mapped span | Evidence |
| --- | --- | --- | --- |
| Ordinary dialogue | `0x80031C30` | 14 cells, four strips | `0x80031D48` loads 14 into `s0`; calls to `0x8001B964` pass it as argument 5. Destination rows are 1, 3, 5, 7; texture rows are `0x80`, `0x90`, `0xA0`, `0xB0`. |
| Special dialogue branch | `0x80031C30` | 15 cells, three strips | `0x80031CDC` subtracts `0x63`, followed by unsigned comparison with 2; `0x80031CF4` also requires the global at `gp+0xAFC` to be zero. `0x80031D08` loads 15; destination rows are 2, 4, 6. |
| Briefing | `0x8005E8E0` | 16 cells, eight strips | `0x8005E948` loads 16 into `s3`; `0x8005E9B8` passes it to `0x8001B964`. The loop increments destination row by 3 and texture row by 16, bounded by 8 at `0x8005E9C0`; part 7 is selected at `0x8005E9DC`. |

The strip helper reads argument 5 at `0x8001B9D8` after allocating a
`0x40`-byte frame, then converts the cell count to 8-pixel tile coverage using
`ceil(3 * cells / 2)`. Thus 14 cells cover 21 tiles (168 pixels), and 16 cover
24 tiles (192 pixels). This agrees with the 12-pixel plane geometry.

L2's special states are `0x63/0x64`, unlike L1's `0x15/0x16`; consumer
selection cannot copy those state IDs between games. These strip counts do
not yet prove usable prose height or first/subsequent-page cursor origins.
Record-to-caller bindings remain open, so the candidate counts above are
still not counts of confirmed runtime failures.

#### Step 2: MAP inventory and allocation checks

`l12_map.harvest` now scans every valid 2x2 origin, rejects overlapping
character footprints and groups runs without assuming even coordinates.
The UI builder requests single-cell runs as well as longer strings and
reserves every code in an untranslated MAP run. Reserved codes are excluded
from both named reusable cells and unnamed cells previously treated as blank.

Verification against both original MAP files found 16 runs containing 62
characters each. Expanded run coordinates match an exhaustive per-coordinate
scan exactly. Repacking identity replacements preserves the file length and
all decoded tilemaps. Newly covered locations include entry 5 at `(0,9)`,
entry 6 at `(1,0)`, and isolated numeric cells at odd rows in entries 5 and 8.

The isolated UI builds now reject the existing allocation: L1 needs 68 cells
with 64 available; L2 needs 67 with 65 available. This is an exposed ownership
deficit, not a completed UI fix. No symbols were released to bypass it and
the standard PPF remains unchanged. Next: complete the producer inventory,
translate complete MAP labels and prove which native cells their replacements
release. The other consumers in issue 8 and the other plan steps remain open.

Committed fixes: `9c7724c` covers MAP origins; `0840485` protects untranslated
MAP codes. The UI report now records every MAP run's coordinates, codes,
source, target and translated/preserved status, including when allocation
fails. Both failure reports were checked: 16 runs, 62 cells, and every preserved
MAP code included in the reserved set. Reports are under
`work/l1-2/playtest-20260920/ui-check/`.

Additional uncovered MAP messages include corrupted data (entry 2) and save
failure (entry 12). Entry 6 is a three-cell fragment and needs its surrounding
screen composition established before translation. Preserved status is a
coverage fact, not editorial approval to leave a label untranslated.

Allocation follow-up (2026-09-22): four target tiles already drawn by the
fixed-label producers were unnecessarily duplicated by ordinary strings.
The allocator now reuses their reserved codes: 1, 10, 11 and 12. Code 0 is
excluded because it terminates strings. Conflicting fixed-cell definitions
are rejected. Both isolated UI builds pass with this reuse (L1: zero spare
cells; L2: two). All 33 preserved MAP glyphs match their source pixels
byte-for-byte. EXE/MAP lengths remain unchanged; compressed IMG outputs
shrink from 439404 to 437948 and from 600072 to 598932 bytes respectively.
This removes the allocator blocker without releasing any additional native
glyphs; missing translations and full consumer coverage remain open.

#### Step 2: native plane symbols

The allocator now preserves the font map's explicit `symbol` role instead
of treating its empty Unicode field as an unused tile. Both the selected map
and the game's native map contribute protected slots. The FONT writer also
rejects assignments to native symbols, so a stale assignment CSV cannot
bypass the allocator's protection.

Verification on 2026-09-22: allocation produced 1,461 target slots; the two
button icons (1502 and 1503) retained byte-identical 18-byte tiles in the
rebuilt FONT. The old shipped assignment table was rejected before output
because it overwrites slot 1502. Diagnostic outputs are
`work/l1-2/playtest-20260920/symbol-protected-slots.csv` and
`symbol-protected.FONT` in the same directory.

Issue 7 remains open for complete-prefix translation and assembled-message
validation. Symbol protection alone does not establish complete liveness.

External-literal follow-up (2026-09-22): the release now records the two
button-prefix consumers in `data/releases/l1-2-ps1-jp/l12_plane_consumers.json`.
Both allocation and FONT writing check each original EXE signature and decoded
slot sequence before preserving slots 1502, 150 and 1503. A stale or mismatched
inventory fails explicitly. Allocation and font generation were exercised;
all three original tiles are byte-identical and absent from the target slot
table. The inventory explicitly remains incomplete, and the preserved linking
character remains Japanese until the entire prefix is translated.
The top-level builder forwards its selected release to the FONT writer as
well as to allocation, so both stages use the same consumer inventory.

Implementation commits so far: `9c7724c` (MAP origins), `0840485` (MAP
reservations), `f9e4bd7` (coverage reporting), `fc08928` (native symbols),
`c5c4cf9` (reuse fixed target cells). No standard PPF has been rebuilt from
these partial changes.

### Execution order

#### Surviving SCEN glyphs

The allocator no longer sacrifices rare glyphs used by untranslated SCEN
records. Verification on 2026-09-25 found 1,314 target slots and 160 surviving
native slots with zero overlap. This is a bounded guarantee for consumers
covered by `survey`, not proof of complete EXE/bitmap ownership.

Validation against this assignment table exposes 13 width errors in L1 and
187 in L2 under the existing, still incorrect geometry settings. The reports
are `work/l1-2/playtest-20260920/validate-protected.l1.txt` and `.l2.txt`.
These require the planned layout/reflow work; no text has been shortened to
avoid the failures and the existing standard PPF is unchanged.

#### Implemented code-built command-range label

L1's loop loads the source base at `0x80039298` (EXE offset `0x29A98`);
L2 independently has the same loop at `0x80037B38` (offset `0x28338`). It calls
`0x8001B208` in L2, increments `s0` and stops at five cells. Both signatures
are checked before changing the base immediate. Offsets live with the same
semantic label as the existing static-map copies in `l12_exe_layout.json`.

The shared packer reserves five contiguous writable small-font slots and
uses them for both static and code-built versions of the label. Their letters
are reusable by the normal small-font allocator. Isolated builds for both games
pass. Reading the resulting EXEs confirms that loop arithmetic and static
tables select slots 77..81; reading the compressed output atlas confirms the
five intended glyph bitmaps. Native slots `0x30..0x34` remain byte-identical.
This addresses the reported missing producer; it does not prove every other
code-built label has been inventoried or provide runtime acceptance.

1. **Freeze evidence and complete the remaining runtime attribution.** Preserve
   the existing states/artifact hashes; capture the quiz defect, resolve event
   recipients for reused battle lines, and verify L2's corresponding callers.
   Record renderer contracts for ordinary dialogue, quiz questions, quiz
   choices, briefing title/narration/objectives, endings and composite UI.
   A contract includes texture/destination spans, first/subsequent-page origins,
   usable rows, cursor/portrait reservations and the actual text converter.
2. **Repair inventories and allocation guarantees.** Unify native-glyph
   ownership across SCEN, EXE literal streams, converter tables, static maps,
   code-built labels, MAP, bitmaps and movie-related consumers. Preserve icons;
   account for untranslated consumers before any slot is reclaimed. Expose
   coverage gaps rather than silently returning a successful partial UI build.
3. **Implement context-aware layout and composition checks.** Use consumer
   contracts in wrapping, validation and review rendering. Expand dynamic
   fragments with real per-context maxima, including class/name encodings and
   numeric fields. `<pair>` is not always a four-cell player name; `<number>`
   is not always bounded by the current two-cell assumption. Validate the
   assembled output, not just each stored record independently.
4. **Reflow and audit the whole corpus with the final font.** Fix generated
   spacing and repaginate prose without removing meaning or controls. Handle
   titles/objectives explicitly. Iterate allocation and layout until the font
   and encoded widths used by validation are exactly those shipped. Report all
   affected L1/L2 records; regression-test the shared font in both games.
5. **Reopen editorial acceptance with screen context.** Review L1's entire
   script and shared UI against JP with speaker, addressee, recipient scope,
   grammatical role and assembled-screen evidence. Fix the underlying review
   process for the tutorial address, pilgrimage, insults, level-up and class
   change. Use neutral reusable wording where runtime targets vary, not guessed
   gender. Populate durable review evidence rather than relying on a blanket
   completion claim in an uncommitted ledger.
6. **Build the independent FMV subtitle path.** Complete movie/player analysis,
   choose a proven fixed-size implementation, author JP-based transcripts and
   translations with frame timing, and integrate movie coverage into release
   validation. This can be designed alongside text work but must obey the same
   disc-growth invariant.
7. **Run release and runtime gates.** Preserve original PS1 file sizes, catalog
   constraints, controls, audio and font ceilings. Run applicable L1/L2
   roundtrips, completeness, composition, typography and build checks, plus
   the repository's mandatory checks before any overall success claim. Test
   every renderer/producer family, branches and boundary lengths; then replay
   the reported scenarios from a fresh boot or compatible in-game save.
   Old emulator states retain RAM/VRAM and cannot alone prove a rebuilt patch
   was loaded. Keep the original states as evidence, not as the sole acceptance
   path for new artifacts.

## Acceptance and open evidence

Layout correction in progress (2026-09-25): both RU packs now limit part 5
to 14 cells, the conservative intersection of the verified ordinary and
special dialogue spans, without increasing the existing three-row limit.
Part 7 now uses 16 x 8 in both games. First/subsequent briefing origins and
control dispatch were checked in both original EXEs; durable evidence is in
`L1_2_DISC_FORMAT.md`. This fixes the unsafe defaults, not the still-open
per-caller binding or dynamic-substitution model. Corpus reflow and fixed-size
packing checks must follow before a new standard PPF is offered for testing.

Corpus reflow pass: 222 L1 and 3,086 L2 records changed using the protected
font assignment table. A before/after comparison confirms identical text and
non-layout controls after removing whitespace and layout tags. Repeating
rewrap reports zero changes in both games. Existing authored page boundaries
were retained; short narration pages have not yet been consolidated.

L1 insertion succeeds at its original 530,432 bytes. L2 insertion currently
fails the fixed-size gate by 18,432 bytes; no output disc or new standard PPF
was produced. Do not solve this by restoring sacrificed live glyphs, growing
the file or deleting meaning. Review native liveness against the actual
shared-table relocation and phrase rebuild before considering text changes.
Current validation reports 8 L1 and 85 L2 issues, mainly sentence pagination;
the remaining width failures include ending/objective parts and laid-out
titles. Logs: `validate-reflow.*.txt` and `insert-reflow.*.log` in the evidence
directory. This is a committed intermediate reflow, not release acceptance.

Follow-up: the fixed-size failure above is resolved without shortening text.
The allocator now shares the inserter's source-identity matching, physical
shared-table mapping and unchanged-record filtering. It also respects the
phrase rebuilder's pinned entries rather than reserving every discarded JP
phrase. Explicit native glyph references in rewritten text remain protected.
The old survey both over-reserved discarded phrases and lacked the inserter's
handling of alternate/relocated shared tables; its 160-slot result was not an
exact model of what the build retains.

Verification: shared resolution and edited-record selection are unchanged in
all 21 L1 and 106 L2 chunks. The corrected survey retains 24 native slots,
none assigned to target text, and allocates 1,450 target tiles. The resulting
FONT preserves those 24 tiles plus all three inventoried EXE-prefix tiles
byte-for-byte. Reflow with this table changes a further 7 L1 and 491 L2 rows;
both SCEN outputs now pack at their exact original sizes (530,432 and
2,232,320 bytes), without relocating chunks. L2 correctly leaves 395 shared
records with nonmatching source variants alone. Remaining validator failures:
6 L1 sentence-page boundaries; 84 L2 findings, including two oversized titles.
These are not waived and the standard PPF remains unchanged.

Title layout corrections: L1 `002/7/0` now keeps the short scenario title
on one line (15 cells including its authored padding/brackets). L2 `008/7/0`
loses one padding cell (16 total); `029/7/0` puts its long unchanged title
on two rows (7 and 10 cells). All three first pages fit 16 x 8 under the
resolved protected table. No title words or scenario-number controls changed.
Runtime acceptance is still pending.

L1 `003/5/17,54`: reordered the gift explanation to keep the cross on the
same page as its delivery. Original JP identifies the Salrath residents,
cross and gratitude for rescue from bandits; all remain. The three prose
rows measure 14/12/12 cells, with the player-name introduction unchanged.

L1 `005/5/34`: moved the consequence to its own complete sentence/page
instead of stranding its last word. JP's urgency, recovery of Langrisser,
sealing evil and warning of trouble all remain; no wording is shortened.

L1 `013/5/49`: moved the page break to the existing subordinate-clause
comma after the resurrection, rather than between the preposition and
victory. Text, named-character reference and meaning are unchanged; both
halves fit their page budgets.

L1 quiz `020/5/3,8`: reordered the introductory question sentence so the
page break follows a clause comma. Original JP's several questions and
testing whether the hero can really save the world remain, without adding
archaic diction or shortening meaning. The quiz's post-page blank/line
prefix is retained. Rows fit 14 cells under the resolved table.

Closure requires each of the 13 reports to link to a root cause, the complete
affected consumer set, the implemented correction and a regression check.
Passing the current `l12_validate` is insufficient: it shares the faulty
geometry assumptions and skips records identical to source, so it is not an
independent runtime or translation-completeness proof.

Already established: L1 dialogue/briefing width mismatches; authored title
break; EXE prompt glyph reassignment; odd-origin MAP omissions and missing
SAVE translation; code-built card label; converted-class composition overflow;
an internal singleton spacing discontinuity; authored editorial defects; and
the absence of an FMV subtitle build stage.

Still open: the precise runtime damage to the final quiz letter; complete
caller-to-record bindings and usable heights; remaining L2 renderer contracts
and producer addresses; reusable insult recipient sets; movie-to-game bindings,
transcripts/timing and a proven subtitle implementation. These are explicit
investigation tasks, not confirmed fixes or reasons to patch individual lines.
