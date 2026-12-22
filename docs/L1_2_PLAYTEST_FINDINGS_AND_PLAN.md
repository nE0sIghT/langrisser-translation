# Langrisser I & II playtest findings and remediation plan

Status: technical remediation in progress. Interim corrected PPF builds pass;
runtime acceptance and the open technical items below remain outstanding.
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

## Execution tracker

Updated: 2026-12-22. This is the authoritative current status. Findings below
record the original defect and its evidence, not a second status ledger.

Status vocabulary: **DONE** = scoped implementation and stated static checks
complete; **PARTIAL** = some work remains; **TODO** = not implemented;
**WAITING USER** = a specific runtime observation is required. DONE never
implies runtime acceptance. Each fix is committed with its tracker update.

### Preview 1 preparation (2026-12-22)

- C9: explicit phrase references in translated records are now expanded
  for language and layout validation. Each stored glyph counts as one tile;
  unresolved references fail. The new check caught the untranslated monster
  role in both L2 endings (100 and 106, part 6, record 108). Both are fixed.
  The original title/logo records are unchanged. Dynamic macros remain open.
- C2: reviewed the 82 flagged L2 page transitions. Sentences continue on
  the following page; no missing text identified at those joins. These are
  editorial suggestions, not a reason to delete text or force shorter pages.
- F3 remains open. This preview is for playtesting, not runtime acceptance.

### Historical pause checkpoint (2026-11-14)

Paused at the user's explicit request, not because the technical plan is
complete or every remaining item requires user input. No build or analysis
process remains running.

Committed progress in this session:

- `05eec10`: built level-notification name, level and stat-row validation.
- `f5a6fe4`: complete scoped title-body audit/centering and validation (C4).
- `328da4c`: original-disc movie count and size correction, not subtitles.
- `51bacba`: combined text/container roundtrip flags now run both checks.
- `d753f2a`: shared original-event inventory with independent L1/L2 lengths
  and explicit unresolved successors; not a complete caller-binding gate.
- `85ed7f7`: ordered interpreter-state controls preserved by validation.

The final standard build completed from `85ed7f7`, without bypass options:
`patches/langrisser_1_2_ru.ppf`, SHA-256
`5940c19280380cc79d39406a9a0186b30f89a11733fb3f41fe63b32edf7a5af9`.
Log: `work/l1-2/playtest-20260920/review-corrections/final-build.log`.
No-edit roundtrips pass 21/21 and 106/106 chunks; text roundtrips pass
24,957/24,957 and 126,445/126,445 nonempty records. Both packs have zero
reported technical errors under the implemented gates; L2 still has 82
editorial suggestions. Rewrap dry runs propose zero changes for both packs.
Review pages are under `work/l1-2/playtest-20260920/review/`.

One additional C9 gap was found by inspection (fixed in Preview 1):
translated explicit `<phrase:N>` references are compared for references, but
their rendered contents are not expanded for the Japanese-text check or
layout measurement. `layout_for` currently gives an unresolved phrase tag
zero cells. In L2 `chunk_100` and `chunk_106`, part 6 record 108 retains
`<phrase:32>` before the translated credit name; the original phrase expands
to the Japanese monster-role label. Resume with a tile-preserving phrase
expansion check, not Unicode re-tiling across phrase boundaries or a guessed
zero width. The unchanged logo/title phrase records are a separate context
and must not be indiscriminately rewritten.

Then continue A4/C9's caller bindings, C7/C8's whole-message bounds, C6's
ownership/allocation work, B5's external consumers, C2/C3/C5 and the movie
player/subtitle implementation. Their individual statuses below remain
authoritative. A3 and F3 still need the user evidence/runtime checks stated
there. The pre-existing README edit remains untouched and uncommitted.

Current checks using `B5-slots.csv`: L1 2,417 records / zero technical errors
and zero editorial suggestions; L2 14,959 records / zero technical errors
and 82 editorial suggestions. These are the existing validator's checks;
unresolved context and substitution coverage remains A4/C9.
Both games packed at original SCEN sizes after the latest text/prompt fixes;
isolated UI/FONT/composite checks also pass. This is not a full release build.
The full standard build completed on 2026-11-14; its PPF includes the
implemented fixes and is an interim playtest artifact. Open findings below
remain unresolved.
The pre-existing README edit is not part of this work.

The validator now also compares ordered `<state:N>` controls. Neither JP
corpus uses them, but a translation could previously introduce an encodable
state change without a reference mismatch. The existing L1/L2 packs pass the
stricter check; changed, added, removed or reordered state operands are no
longer treated as layout edits.

### A. Evidence and renderer contracts

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| A1 | DONE | Original states and 40 artifact hashes retained in the evidence directory; old FONT and EXE matched against RAM. | Preserve originals during subsequent builds. |
| A2 | DONE | L1 and L2 ordinary/special dialogue spans verified independently; briefing origins, page reset and 16 x 8 geometry documented in `L1_2_DISC_FORMAT.md`. Commit `af17f55`. | Scoped geometry evidence complete, not all caller bindings. |
| A3 | WAITING USER | Issue 1: the supplied states do not capture the damaged quiz answer. The source tile is intact and the answer fits the mapped span. | User supplies a state on that answer; trace RAM glyph, uploaded pixels and draw packet. Do not guess a cause. |
| A4 | PARTIAL | L1's resident event program matches the complete LZ-expanded section 0 of chunk 1 in supplied RAM. The shared `l12_events` inventory now parses all 21 L1 / 106 L2 event programs with release-fingerprinted, independently checked opcode lengths and six header groups. Both message loaders are identified. It rejects unknown opcodes, invalid targets and overlaps; 51/336 stateful successor sites remain explicitly unresolved. Evidence: `review-corrections/events.l1.json`, `events.l2.json`; format details in `L1_2_DISC_FORMAT.md`. | Resolve stateful successors and actual record/caller bindings, then first/subsequent-page limits. The structural inventory is not a reachability or layout-completeness gate; missing traversal records are not proved dead. Do not infer editable names or a four-cell macro limit from JP defaults. |

### B. Glyph ownership and inventories

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| B1 | DONE | Issue 8: MAP scans all valid origins and singletons; 16 runs / 62 cells per game match exhaustive scanning. Identity repack preserves tilemaps and size. `9c7724c`, `0840485`, `f9e4bd7`. | Scanner and coverage-report scope complete. |
| B2 | DONE | Reuse fixed target cells without overwriting untranslated MAP consumers; isolated UI builds pass. `c5c4cf9`. | Full-build and runtime checks remain in F. |
| B3 | DONE | Actual SCEN replacement selection shared with inserter, including relocated/variant shared tables and pinned phrases. 24 native slots retained, no collisions; 1,450 target tiles. `7f5c8f7`. | Source matching checked across all 127 chunks; both SCEN budgets passed. |
| B4 | DONE | FONT writer now reuses B3's survey and shared translation-root resolution; top-level build forwards the same roots to allocation and FONT writing. Valid 1,450-slot table passes; all 24 native SCEN and three EXE-prefix tiles remain byte-identical. | Stale CSV, different corpus and invalid game are rejected without changing an existing output file. Evidence: `B4-check/results.json` in the evidence directory. |
| B5 | PARTIAL | Issue 7 prompt implementation and assembled checks are complete in B5a/B5b; native icons remain protected. | Complete the wider external-consumer inventory. The inventory explicitly remains incomplete; runtime acceptance belongs to F2/F3. |
| B5a | DONE | Complete static prompt checked from built EXE + expanded SCEN + FONT: 21 L1 and 105 L2 chunks, 10/14 cells. L2 chunk 106 lacks the source record and is explicitly reported, not claimed covered. Gate integrated before disc writing. | Ten deliberate corruptions (prefix, glyph, suffix, overflow, consumer code in each game) rejected. Evidence: `composites.*.json`, `composite-negative-checks.json`. |
| B5b | DONE | RU packs author the complete prompt and both original icon slots in SCEN `0/102`. UI insertion owns the EXE prefix edit; composite validation is read-only. Full prompt: 9/14 cells, 14 bytes including NUL, below the source message footprint. | Both UI/FONT/SCEN builds and composite checks pass (21 L1 / 105 L2 chunks). After moving the writer out of the validator, both games' EXE/IMG/MAP outputs remain byte-identical to B5 artifacts; checks pass. Evidence: `review-corrections/`. User runtime check remains open. |
| B6 | DONE | Issue 11: command-range loop and static copies use one five-cell allocation in both games; binary and pixel checks pass. `99a7c98`. | Scoped producer fix complete; runtime confirmation belongs to F2. |

### C. Layout, UI composition and typography

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| C1 | DONE | Issue 4: conservative 14-cell dialogue width; 16 x 8 briefing in both packs. Reflow retains wording and non-layout controls. `af17f55`, `b9d2e16`, `7f5c8f7`. | Scoped defaults/reflow complete; per-context limits remain A4. |
| C2 | PARTIAL | Technical fit and punctuation-based editorial suggestions are now separate. Both packs pass existing technical checks; L2 retains 82 editorial suggestions. Wrapper and validator share one boundary-punctuation rule. | Review reading flow after A4/C9 establishes actual screen limits. `--strict-editorial` enables a separate editorial gate; suggestions do not prove overflow or establish how a page break originated. |
| C3 | TODO | Issue 3: short briefing prose pages remain separate. | Identify title/prose/objectives and deliberate scene boundaries; consolidate prose only within approved boundaries, using eight rows. |
| C4 | DONE | Audited 115 scenario-number cards: 106 bracketed titles and nine source cards without a title. Recentered 63 titles using actual font and nested-name widths in the verified 16-cell span, without changing wording. Two L2 titles genuinely need two rows (18/17 cells when joined). Wrapping and validation share the title-layout routine; malformed, oversized, uncentered or needlessly split titles fail. | Scoped title-body layout complete; numeric-header substitutions remain A4/C9. A second centering pass makes no changes. Evidence: `review-corrections/title-layouts.json`, `titles.validate.*.log`, `titles-build.log`. |
| C5 | TODO | Issue 9: final word-level spacing audit not implemented. | Audit actual tile sequences after final wrapping, including macros and punctuation; preserve the phrase expansion invariant. |
| C6 | PARTIAL | SAVE heading translated and pixel-checked. Full translations for corrupt-data and cannot-save messages fit their nine/eight MAP cells, but the current conservative UI allocator rejects their combined 77-code demand against 67 available codes. Proposals and failure log: `review-corrections/save-translations.tsv`, `save.l1.log`; working packs remain buildable. | Audit code ownership and storage options before increasing the allowed pool. This is an allocator-policy limit, not a proven physical format ceiling. Finish next/continue composition and resolve entry 6 in context; do not abbreviate meaning or sacrifice unconverted glyphs to bypass allocation. |
| C7 | PARTIAL | Both packs now start the confirmation question with a line break in shared `0/74`. Actual EXE converter widths checked across all 255 class entries per game: at most 10 cells; question: 7 cells on its own row. The character-name introduction is unchanged. | Finish persistent assembled-message validation and the dynamic name-row contract in C9. Runtime check remains open; evidence: `review-corrections/class-confirmation.json`. |
| C8 | PARTIAL | Both packs use impersonal level text, numeric increments and a gender-neutral learned-status label. The build checks concatenated learned rows against actual CLASS.DAT skill IDs: at most 14 cells. It also checks every part-1 name, the notification and all six stat/delta concatenations: maxima 8/12, 8 and 4 cells, respectively. L2's six source-layout exceptions are reported, not counted as covered. Release data carries independent producer signatures. Evidence: `review-corrections/level-rows.json`, `level-rows-build.log`. | Finish overall assembly-buffer and page-count validation across notification combinations, and bindings for the reported source-layout exceptions; runtime acceptance remains open. |
| C9 | PARTIAL | One SCEN token decoder serves Reader, allocation, phrase inventory and static measurement. Original decoded results are unchanged across 153,444 records. Lookup disassembly proves bytewise NUL boundaries; splitting and encoding enforce them. Missing names fail explicitly. Combining `--roundtrip --verify-text` now actually runs both checks instead of exiting after the first: 21/21 and 106/106 no-edit chunks, plus 24,957/24,957 and 126,445/126,445 text records pass. | Finish per-consumer `<pair>`/`<number>` substitutions and composed-stream validation. These format checks do not prove dynamic maxima. Evidence: `review-corrections/decoder-baseline.json`, `final-roundtrip.l1.log`, `final-roundtrip.l2.log`. |

### D. Japanese-based editorial review

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| D1 | DONE | Issue 5: pilgrimage and generic commander-healing wording corrected against JP. `9b275e7`, `906a897`. | These two local findings only; no compression debt incurred. |
| D2 | PARTIAL | Issue 6 wording is corrected against JP `フッ！バカめ！` using a common-gender Russian insult valid for a male or female addressee. Full standard build passes (`review-corrections/decoder-build.log`). | Runtime-check the reported encounter. The broader audit of recipient reuse remains D3; do not infer speaker or target identity from the neutral wording. |
| D3 | TODO | Full L1 contextual review has not been reopened record by record. | Extend review evidence with addressee, recipient scope and assembled context; review each scenario/UI unit, recording any compression debt. |

### E. Independent movie subtitles

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| E1 | PARTIAL | Issue 2: a fresh original-disc filesystem scan confirms 21 STR files / 391,555,072 ISO logical bytes. The old 22-file / 340-MB claim is corrected in the format document, with the exact file list and size semantics. Player string names are explicitly not treated as existing files. | Identify L1/L2 membership and voiced content, and trace playback/skip/return/frame timing. Count reconciliation is complete, not the player analysis. |
| E2 | TODO | No proven subtitle rendering or packing implementation. | Prove overlay or fixed-budget re-encode, author JP transcript/translation/timing, integrate build and coverage checks without disc growth. |

### F. Build and user acceptance

| ID | Status | Work and result | Completion condition / next action |
| --- | --- | --- | --- |
| F1 | PARTIAL | Full standard build succeeds with the decoder and level-up changes (`review-corrections/level-build.log`). No validation bypass flags used. No-edit roundtrips: 21/21 and 106/106 chunks; text roundtrips: 24,957/24,957 and 126,445/126,445 strings. Review HTML now accepts the generated `--assignments` directly, avoiding stale manually merged font maps. | Context-specific composition, coverage and the remaining families must pass before final acceptance. Current technical checks do not close A4/C9. |
| F2 | PARTIAL | Interim patch built at `patches/langrisser_1_2_ru.ppf`. Optional user-run deployment is local-only: `bash work/deploy_l12.sh`; `work/` is ignored by Git. | User checks the implemented subset below; remaining fixes need later builds at the same standard path. |
| F3 | TODO | No runtime acceptance for this remediation. | Record each user result against its finding; fix failures, rebuild the same PPF; close only individually confirmed findings. |

### Work order

1. Complete A4/C9 by renderer family: dialogue, quiz questions/choices,
   briefings, endings and composed notifications. Record entry point, cell
   span, cursor origins/reset, usable rows and substitutions. Derive these
   from code and data; repeated JP formatting is evidence to investigate,
   not a rule from which to infer the caller. Finish one family before
   expanding the model. Do not reflow the whole corpus again first.
2. Use those same decoding/layout routines to fix C7/C8/C6. Keep EXE writes
   in insertion/build code and validation read-only. Preserve the existing
   tile-preserving phrase compressor and shared-table identity resolution.
3. Complete C2/C3/C4/C5 with the resulting font and contracts, separating
   technical failures from editorial suggestions. Keep every suggestion
   available for review; never change meaning merely to satisfy punctuation.
4. Run F1 and issue an interim F2 patch for each completed renderer family,
   with the exact implemented fixes and outstanding findings listed. F3 user
   checks can overlap remaining work. A full project acceptance still needs
   every item; an interim patch is not final completion.
5. Continue B5 external ownership inventory with named producer entry points
   and explicit unresolved consumers. It is not an unbounded prerequisite
   for unrelated fixes. A3 waits for user evidence while independent work
   proceeds. Complete D2/D3 against JP and actual recipient contexts; record
   any meaningful shortening in `docs/COMPRESSION_DEBT.md`.
6. Complete E1/E2 as an independent player task. After all families and movie
   work, repeat F1/F2/F3 for the full release. Update the corresponding row
   in each fix commit; retain concrete remaining conditions.

## Acceptance rule

Interim playtest list (2026-11-14):

1. Replay the opening ordinary dialogue and scenario 1/2 briefings: check
   rightmost letters and page transitions (issues 3/4/9). Briefing page
   consolidation and word-spacing audit are still open.
2. Check the SAVE heading and bottom option for damaged glyphs (issue 8).
   Remaining Japanese messages are still tracked in C6.
3. Check the command-range label in the class preview (issue 11), the joined
   scenario 3 title (issue 13), and both icons plus the localized button
   instruction (issue 7).
4. Check the revised commander-healing and pilgrimage sentences (issue 5),
   the opening insult directed at Jessica (issue 6), the class confirmation
   question on its own row (issue 12), and the impersonal level notification
   plus numeric AT/DF/MP increments (issue 10).
5. Quiz-letter corruption (issue 1), FMV subtitles (2), the wider recipient
   audit (6), learned-skill composition (10) and dynamic name validation in
   class confirmation (12) remain open. Shared changes also need L2
   dialogue, briefing, SAVE and button-prompt regression checks.

Load the updated disc from a fresh boot or an in-game save. The old emulator
states preserve the previous RAM/VRAM and serve as evidence for investigation.

Each of the 13 findings must have a root cause, affected-consumer inventory,
implemented correction, reproducible static check and a separately recorded
user runtime result. Passing `l12_validate` alone does not establish this:
it still lacks context-specific dynamic expansion and skips unchanged source
records. The current 14-cell limit is deliberately conservative, not a claim
that every caller has the same window. Do not close parent work merely because
one local example works.

## Evidence and reproducibility

- Original files: `work/l1/extracted/`, `work/l2/extracted/` and the release's
  original data track under `iso/l1-2-ps1-jp/`.
- Current standard build: `work/build/l1-2-ps1-jp/`. The August 22 build was
  the investigation baseline; current build logs and isolated verification
  outputs live in the evidence directory.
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

## Original findings and supporting evidence

This section describes the reported baseline. Current completion status lives
only in the execution tracker above; historical counts are not current gates.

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
