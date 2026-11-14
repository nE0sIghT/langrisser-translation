# Langrisser I & II (PS1) Disc Format

Reverse-engineering notes for the PlayStation release of *Langrisser I & II*,
written while working out what a Russian translation would have to touch. The
disc holds two complete games side by side, each with its own copy of every data
file, and they run on a different engine from the `l45` family the rest of this
repository targets.

Everything below is confirmed against the disc or the executable. Where a claim
is inference, it says so.

Source: `iso/l1-2-ps1-jp/Langrisser I & II (Japan) (Track 1).bin`, matching the
Redump entry for `SLPM 86798 / SLPS 00897 / SLPS 01822` (data track `b2ebdb90`,
286345 sectors).

## Disc layout

### Static button-prompt composition

L1 `0x8005FC58` and L2 `0x8005E174` copy exactly six bytes from
`0x8007EB5C` / `0x8007F040` to `sp+0x18`. The `lwl/lwr` pair copies
four bytes and two byte loads/stores copy the remaining two, including NUL.
These are fixed-size copies, not a string-length-based read. Extending the
literal does not extend the copy.

L1 `0x8005FE94` / L2 `0x8005E3A8` copy the stack string to a global
message buffer, overwrite its terminating NUL with part 0 record `0x67`
(one-based, pack record 102), and copy that suffix through its NUL.
The strip lengths are 14 cells at `0x8005FF0C` / `0x8005E420`;
the script starts at `(0x380, 0x10)`. Prefix source slots are 1502,
150 and 1503. Current protection preserves the Japanese connector as well
as the two button symbols; it does not translate the whole prompt.

RU packs now select `standalone_script_prompts: ["button_prompt_prefix"]`:
the fixed-size prefix is replaced with six NUL bytes and the entire translated
instruction, including native icon references, lives in SCEN `0/102`.
The existing copy loop sees an empty prefix and appends SCEN at the buffer
start. No instructions, pointer positions or EXE sizes change. Packs without
this option retain the original prefix. The complete RU stream is nine cells
and 14 bytes including NUL; the source composite occupies 19 bytes. The gate
requires both icons exactly once, counts blank controls as cells, and refuses
to exceed the source byte footprint without a separately proven buffer bound.

`l12_plane_consumers.json` records the literal and code signatures, source
suffix and window bound. `l12_validate_composites` verifies the built
EXE/FONT/SCEN combination, including phrase-expanded suffix bytes and total
cell count, before disc injection. This is a bounded static-prompt gate,
not support for arbitrary dynamic controls or a complete external-consumer
inventory. The missing source record in L2 chunk 106 is reported explicitly;
its runtime reachability is not inferred from absence.

### Script window geometry verified in the original executables

For the supplied L1 class-preview state, the complete 1,353-byte program at
RAM `0x80177800` equals LZ-expanded section 0 of source SCEN chunk 1.
The existing IMG LZ decoder expands it; the full byte comparison, rather than
only a plausible header, establishes this sample's association. The program
contains signed-halfword offsets; `0x80039B98` reads group 0, processes
six-byte entries, and reads an absolute program-relative script offset at
entry byte 4 (`0x80039C58`). `0xFF` in the first entry byte terminates the
group. Other groups still need independent interpretation.

L1 dispatcher `0x8003F3FC` indexes the function table at `0x80079FD4`
by opcode byte, advances the operand pointer by one byte, and calls the
handler. Opcode 2 points to `0x8003B0D8`, and opcode 29 to `0x8003C1F8`.
Both call message loader `0x8003ADF4`. That loader uses operand byte 4
as a one-based text-record index, selects part 5 (part 6 in state `0x16`),
clears all four pair-record indices at `0x800B88E2/E6/EA/EE`, and prepends
control 8 to the copied text. The pair interpreter's zero-index branch at
`0x800164C4` selects part 1, record 2. Thus these calls provide a specific
record substitution, not a generic four-cell player-name field. The initial
line control also matters when counting visible prose rows. Full command
decoding, branch coverage, other callers and L2 bindings remain open.

`python -m langrisser.l12_events --game l1 --report work/l1-2/events.l1.json`
inventories the original programs using one decoder for both games. Its
release descriptor is `data/releases/l1-2-ps1-jp/l12_events.json`; it checks
the original EXE fingerprint before using the independently derived lengths.
L2's dispatcher is `0x8003DC60`, table `0x8007A424`, and program base
`0x8016F400`. Its message loader `0x800396C0` selects part 6 in state
100, otherwise part 5, and prepends control 8 while clearing four pair indices.

The six signed header offsets lead to these entry structures. Script offsets
inside these structures are also signed halfwords relative to program base:

| Group | Entry size | Script-offset field |
| --- | --- | --- |
| 0 | 6 bytes | +4 |
| 1 | 8 bytes | +6 |
| 2, byte +1 = FF | 8 bytes | +6 |
| 2, other count N | N + 4 bytes | N + 2 |
| 3 | 10 bytes | +8 |
| 4 | 6 bytes | +4 |
| 5 | startup caller dereferences the first halfword | +0 |

Groups 0..4 terminate when the next entry's first byte is FF. The startup
caller does not execute group 5's offset word as an opcode. These structures
were checked separately in the L1 and L2 consumers, not inferred from their
spacing. Command lengths differ: opcodes 71/72/80 use 2/1/1 bytes in L1 but
3/2/2 in L2; opcode 83 uses 2 versus 4. Opcode 51 consumes six halfwords
through its operand pointer before the dispatcher resumes, hence 13 bytes
total despite its explicit length assignment of one.

The inventory rejects unknown opcodes, out-of-range targets and overlapping
commands. It follows both conditional arms and conservatively includes call
continuations, but does not simulate the return stack or scheduling. Opcodes
15/20/21/85 do not assign their successor length; they remain unresolved
rather than inheriting a guessed length. Opcode 44's missing-actor path also
remains unresolved. Both original corpora are inventoried (21 L1 and 106 L2
programs), with 51/336 unresolved successor sites explicitly reported. This
is not a complete reachability, record-binding or layout gate. A missing
record in this traversal must not be labelled dead or untranslated without
resolving its remaining paths.

SCEN record boundaries are bytewise NUL boundaries. The lookup loops at
L1 `0x80015B94` and L2 `0x80015C6C` advance one byte at a time until
zero; they do not skip glyph-bank or control operands. Consequently an
embedded zero, even as an operand, splits a stored record. A direct text
interpreter may understand the same byte sequence as a glyph, but it cannot
be stored that way in these indexed SCEN strings. The writer uses nonzero
canonical bank encodings and rejects zero control operands; part assembly
rejects embedded NULs independently. Both original corpora contain none.
The reader now matches the lookup scan rather than treating bank escapes as
an exception to record termination.

`python -m langrisser.l12_scen --game l1 --roundtrip --verify-text` runs
both independent checks: rebuilding unchanged chunk containers, and decoding
then re-encoding each nonempty text record. The combined command returns
failure if either check fails; it no longer exits after the text check while
silently skipping the requested container check. The same interface applies
to L2.

Translation validation preserves the ordered control-1 state operands as well
as name and numeric references. Control 1 changes interpreter state; it is not
a freely editable layout control like a line or page break. Neither original
corpus uses it, which means adding it to a translation must also fail rather
than silently acquiring a runtime effect.

Level-up messages are assembled by L1 `0x8003898C` and L2 `0x8003722C`.
They copy shared record 52, append a row separator, then copy record 53 and
append another separator. The row helpers `0x800388FC` / `0x8003719C`
count logical rows: each fourth append writes controls 6 and 7 and resets
the counter; other appends write control 8. The name and level notification
are therefore separate rows. Stats concatenate labels 54..56 with record
`56 + delta` (delta one or two) before one separator. RU uses an impersonal
notification and mathematical increments; this preserves the source's level
increase and exact stat amount without a gendered verb.

The learned-skill loop reads up to four IDs, skips `0xFF`, copies shared
record `16 + skill_id`, then record 59 and a separator. Its copy calls are
L1 `0x80038B14` / `0x80038B24` and L2 `0x800373B4` / `0x800373C4`.
Thus the skill name and learned-skill suffix share one row. Validating either
fragment alone does not prove that the composed row fits. Embedded line/page
controls in a fragment would also bypass the helper's logical-row count and
need separate accounting; they must not be added as an unverified workaround.

`CLASS.DAT` has 255 records of 28 bytes (7,140 bytes). The four learned-skill
candidate bytes occupy offsets 24..27; `0xFF` means no candidate. L1's
record base is `0x8016E800` (also matches the supplied class-preview RAM),
while L2's producer uses `0x80166400`. The producers check level thresholds
and existing skill bits before adding candidate IDs to the notification.
The original class files contain 29 distinct non-sentinel IDs in L1 and 31
in L2, all in 1..31. These counts describe the source files, not an arbitrary
restriction on future translated text.

The build's learned-row check reads those candidate IDs, expands the actual
built SCEN name and suffix records independently, concatenates their bytes
and measures them with the common script token decoder. It never retile-packs
the joined Unicode text. The release layout records class-field offsets,
SCEN record positions and original producer/copy signatures. Both games'
current RU learned rows fit 14 cells; names and total message-buffer capacity
require their own context checks. The build extracts CLASS.DAT from the source
image if the extracted copy is absent.

The level-row gate also checks record 53, the six independently encoded
label/delta combinations (54..56 followed by 57 or 58), and every record in
part 1, rather than guessing the name selected by the pair macro. It requires
record 52 to remain the sole control 2. This gives a conservative name-width
bound without treating the macro as editable player input. The current maxima
are 8/12 cells for L1/L2 names, eight for the notification, and four for a
stat row, all below 14. This is a row-width contract, not a proof of the global
assembly buffer's capacity or of every runtime caller. L2 chunks 101..105
have no source part-1 table (their name tables are relocated), and chunk 106
also lacks part 0; these variants are explicitly reported as outside this
producer contract. They are not silently counted as checked. Producer byte
signatures are verified independently in both original and built executables.

The class-confirmation producers are L1 `0x800395C0` and L2 `0x80037E60`.
They copy shared part 0 record 53 (one-based; pack record 52), append control
8, convert the selected class into `sp+0x10`, append it, and then append
shared record 75 (pack record 74). The converter calls are at `0x80039628`
and `0x80037EC8`; the suffix calls at `0x8003966C` and `0x80037F0C`.
They call the dialogue wrappers `0x80033640` / `0x80032090`.
Consequently suffix record 74 must reserve any separation it needs from the
class; the engine does not insert a separator there. The RU suffix now
starts with control 8 so the question occupies its own row.

The class-transition pointer tables used by the eligibility routines are
L1 `0x80079DE8` and L2 `0x8007A218`. The routines bound actor IDs below
11 and 20, respectively, then read triples of current class and two candidate
classes, terminated by `0xFF`. Entry zero contains `0xFF` rather than a
valid pointer; no runtime eligibility claim for actor zero follows from this
table. Entries 1..10 contain 33 triples and 23 distinct non-sentinel targets;
entries 1..19 contain 152 triples and 117 distinct non-sentinel targets.
Checking all 255 translated class-pointer entries in each output executable
through `read_converter` / `drawn_slots` gives a maximum of ten cells,
which also bounds these subsets. This is separate from the dynamic name
substitution in the introduction, whose full context remains under analysis.

The ordinary dialogue mapper uses 14 cells (L1 `0x800332F8`, L2
`0x80031D48`). Its special branch uses 15 (L1 `0x800332B8`, L2
`0x80031D08`). A pack-wide 15-cell allowance is therefore unsafe. Until
caller-specific record bindings are complete, part 5 uses their conservative
14-cell intersection; its existing three-row allowance is not a claim that
all mapped rows or all dynamic composites have been verified.

The briefing consumers are L1 `0x800603CC` and L2 `0x8005E8E0`.
They set a 16-cell strip length at `0x80060434` / `0x8005E948` and
map eight strips in the loops at `0x80060488` / `0x8005E99C`.
Source Y starts at `0x80` and advances by `0x10`; destination tile rows
advance by three. Both start part 7 record 1 (one-based) at `(0x380, 0x80)`.

The script initializers (`0x80015C20` / `0x80015CF8`) save those X/Y
origins. Control 7 dispatches to `0x800166CC` / `0x800167A4`, which
invokes the page callback and then restores both saved coordinates.
The briefing callbacks (`0x80060398` / `0x8005E8AC`) clear eight strips.
Control 8 dispatches to `0x80016704` / `0x800167DC`: Y advances by
`0x10` and X returns to the saved origin. The control dispatch tables are
at `0x8001016C` / `0x8001017C`, indexed by control byte minus one.
Thus all eight briefing rows are addressable on both first and subsequent
pages. Blank title rows still count; this does not authorize merging authored
title, objectives or scene boundaries.

Scenario title bodies use this same 16-cell span. `l12_rewrap.center_title_page`
only operates on a scenario-number page containing a bracketed title. It
measures each title row through the shared layout, including separately
expanded name references, and sets its left padding to `(16 - cells) // 2`.
It rejects an unnecessary title split rather than guessing how to join the
words; it never wraps objective or narration pages as a side effect. The validator uses the same routine and
also checks that a source title has not disappeared. Across the RU packs,
115 number cards contain 106 named titles and nine originally untitled cards.
The two remaining multiline L2 titles need 18 and 17 cells when joined, so
their breaks are necessary. Numeric-header substitutions have a separate,
still-open context contract; title centering does not establish their bounds.

Two games, one filesystem, one boot executable:

```text
/SYSTEM.CNF              BOOT = cdrom:\SLPS_008.97;1
/SLPS_008.97   118,784   loader
/LANG1.EXE     456,704   Langrisser I
/LANG2.EXE     458,752   Langrisser II
/MOVIE.EXE     126,976   full-motion video player
/MOVIE/*.STR             21 files, 391,555,072 ISO logical bytes in total
```

All three are `PS-X EXE` images loading at `0x80010000`, so a file offset `f`
maps to address `0x80010000 + f − 0x800`.

The STR count above is a filesystem inventory of the original
`l1-2-ps1-jp` release, rechecked with `iso_mode2.walk_iso`, not a count of
strings in the player executable. Its exact file stems are `E_J`, `ED`, `INT`,
`MASAYA`, `OP`, `OP02`, `PR`, `PSOP`, `S_04`..`S_07` and `S_10`..`S_18`.
The previous claim of 22 files / 340 MB was not supported by that directory.
The size sum is ISO logical bytes, not raw 2352-byte sectors or video-only
payload. `MOVIE.EXE` also contains names such as `S_08`, `S_09` and other
`E_*` variants that are absent from this ISO directory; finding such a name
does not establish a file or an active playback path. Game membership,
playback call sites, synchronization and subtitle injection remain open.

Each game directory carries the same file names, so a tool that understands one
understands the other. Sizes differ because Langrisser II is the larger game:

| File | LANG1 | LANG2 | What it is |
| --- | ---: | ---: | --- |
| `SCEN.DAT` | `530,432` | `2,232,320` | scenario script |
| `FACE.DAT` | `3,657,728` | `21,671,936` | portrait art |
| `IMG.DAT` | `439,404` | `600,072` | screen graphics |
| `FONT.DAT` | `27,648` | `27,648` | glyph plane |
| `CLASS.DAT` | `7,140` | `7,140` | unit classes |
| `FIGHT.DAT` | `9,823` | `9,888` | battle tables |
| `COL.DAT` | `3,840` | `2,880` | palettes |
| `MAP.DAT` | `1,300` | `1,300` | compressed window-template tilemaps |
| `VOICE.PAC` | `21,135,360` | `128,778,240` | speech |
| `BG.DAT` | — | `4,091,904` | backgrounds |
| `BGM.PAC`, `SE_SEQ.PAC`, `SE_VAB.PAC` | — | `9,158,656` + `1,057` + `946,176` | music and effects |

Langrisser I has no `BG.DAT` and no separate sound archives; its audio rides in
`VOICE.PAC` and CD audio (track 2).

The two-games-one-disc shape fits this repository's axes without a new concept:
one release (`l1-2-ps1-jp`) listing two games (`l1`, `l2`), each rooted at its
own directory, exactly as `l4-ps1-jp` and `l5-ps1-jp` root theirs at `/L4` and
`/L5`.

### Launcher selection screen

The boot executable reads the selection-screen textures from
`/LANG2/IMG.DAT`, not from either game executable. The menu artwork is 4bpp
asset `#28`, a kind-1 bitmap measuring 88 x 64 pixels. It is uploaded at VRAM
word coordinate `(865, 4)`; in the 4bpp texture page beginning at x=832 this
places its first pixel at UV `(132, 4)`.

The visible menu consists of three GPU primitives whose static packet bodies
are in `/SLPS_008.97`:

| EXE file offset | Primitive | Screen | UV | Size | Purpose |
| ---: | --- | --- | --- | --- | --- |
| `0x1AD68` | `SPRT` | `(92, 216)` | `(132, 20)` | `72 x 8` | NCS mark |
| `0x1AD7C` | semi-transparent `SPRT` | `(101, 176)` | `(132, 36)` | `56 x 32` | game selector |
| `0x1AD90` | `SPRT_8` | `(109, 182)` | `(212, 4)` | `8 x 8` | cursor |

`0x80014654` submits them each frame. Its helper at `0x8001460C` supplies the
packet length, primitive code and CLUT, then calls the ordering-table routine;
the NCS and selector packets are passed at `0x80014664` and `0x800146E0`.
The CLUT used in the launcher is `0x7840`, loaded at VRAM `(0, 481)`.

The translated-credit overlay expands asset `#28` to 120 x 232 in texture
space observed empty on this screen. The original NCS packet is expanded from
four to eight GPU words, which lets its one DMA packet carry two independent
`SPRT` commands. Together they cover screen x=`8..247` at y=`4`: the two credit lines
are laid out once on a 240 x 42 surface and only then split at x=120. Neither
line nor glyph is scaled to fit a half.

The original unused packet at file offset `0x1AD54` becomes a 72 x 48
selector composite at screen `(92, 176)`. The selector remains at local
`(9, 0)` and the NCS mark at `(0, 40)`, preserving their original screen
coordinates. Keeping this primitive 72 px wide is also essential: the cursor's
source tile begins at local x=80 and must not be reproduced as part of the
composite. The right credit sprite also carries the 41 x 41 QR at screen
`(195, 104)`, leaving twenty pixels to the right edge and keeping clear of the
sword.

The Terminus Bold ink occupies screen y=`11..34`; positioning by the complete
VRAM frame is wrong here because the launcher output clips the top rows.
The original cursor source tile at asset-local `(80, 0)`, size 8 x 8, is copied
unchanged into the rebuilt top strip; the cursor packet itself also remains
byte-identical.

The common helper at `0x8001460C` originally hard-coded a four-word packet and
opaque `SPRT` command. It now derives the DMA word count from the stable packet
address: `0x8002A554 & 0xC = 4` for the selector composite and
`0x8002A568 & 0xC = 8` for the two-command credit packet. The count cannot live
in the packet's RGB bytes because the existing `0x800126D8` path calls
`setRGB0` every frame and overwrites them with `128`. The helper emits
raw-texture semi-transparent `SPRT` (`0x67`). The cursor uses a separate
`SPRT_8` path and stays byte-identical. The selector call at `0x800146E0` is
redirected to the former unused packet.

Palette index zero remains transparent. Selector pixels retain index `11`,
whose RGB555 word has the STP bit; the NCS pixels that used index `11` are
remapped to the otherwise unused index `12`, assigned an opaque matching
colour, so extending the semi-transparent primitive does not blend the mark.
Credits use the bundled Terminus Bold native `6x12` bitmap strike
(`data/fonts/ter-u12b.bdf`), rendered directly at 12 px. There is no
supersampling, antialiasing or geometric resampling. The
resulting binary mask is quantised like
the measured `corp.` bitmap: its ink height is divided into equal top, middle
and bottom bands using exactly palette indices `3`, `2`, `1` (dark green,
bright green, white). Its one-pixel right shadow uses index `12`, whose RGB555
value `0x28E0` is index `11` with the STP bit removed. This reproduces the
opaque appearance that index `11` has in the original non-semitransparent
`corp.` sprite even though the new text packet itself is semi-transparent. The
release layout records the source asset
hash, original packet bodies and original instructions, so the build refuses a
different executable or texture instead of applying these coordinates
heuristically.

## FONT.DAT — the glyph plane

`LANG1/FONT.DAT` and `LANG2/FONT.DAT` are byte-identical, so both games draw
from one plane.

| Property | Value |
| --- | --- |
| File size | `27,648` bytes |
| Glyph size | 12 × 12 pixels |
| Depth | 1 bit per pixel, MSB first, no padding between rows |
| Bytes per glyph | 18 (144 bits, used exactly) |
| Slots | 1536 |

The executable confirms it: the glyph writer at `0x800163c4` computes
`slot × 18` against a plane loaded at `0x80170400`, where an unpatched RAM
capture holds `FONT.DAT` byte for byte.

This is the same cell geometry as `l45` — `data/engines/l45/manifest.json`
describes exactly these 18-byte cells — so the renderer that builds target
glyphs there produces cells of the right shape here. **The artwork is not
shared.** Comparing every tile against Langrisser V's plane, at every byte
alignment, matches 35 tiles of 1536, and 34 of those are blank. The slot order
differs too: Langrisser V opens with punctuation, digits and Latin, this plane
with katakana.

So `langrisser/derive_font_map.py`, which recovers a map by finding a
byte-identical tile in an already-mapped plane, has nothing to inherit here.

### The map

`data/common/font_mapping/l1_2_font_map.csv`, under `common/` because the two
games share the file byte for byte.

| | Slots |
| --- | ---: |
| Characters | 1500 |
| Icons, no character value | 2 |
| Blank | 34 |

All 1536 are accounted for. The plane was **read**, not recognised: recognisers
get the kana and guess the kanji, because at 12 × 12 ア and 了, エ and 工, カ and
力 are one drawing, and a homoglyph is wrong the same way in every context, so
agreement across contexts confirms it rather than catching it. Each slot was
then checked against the character rendered beside it.

Two slots were corrected afterwards by how the script uses them rather than how
they look: 818 is `Ｘ` and not `×`, 781 is `Ｉ`.

The blanks are literally zero — all 18 bytes — at slots **84**, **902**, and the
tail **1504–1535**. The thinnest real glyph has four lit pixels, so there is no
grey area between "blank" and "faint".

### Slot order

Katakana first, then a pool with no character-code order:

| Slots | Contents |
| --- | --- |
| `0`–`44` | katakana, ア through ロ |
| `45`–`69` | voiced and semi-voiced katakana, ガ through ポ |
| `70` | ヴ |
| `71`–`74` | ！ ？ ・ ー |
| `75`–`83` | small katakana, ァ through ッ |
| `85`–`95` | full-width digits, then `Ｄ` |
| `96`+ | hiragana, kanji, Latin, punctuation, in no code order |

Laid out in sequence the pool reads as fragments of running wording, so it was
built from some text in the order that text needed glyphs. It is **not**
`SCEN.DAT`'s order — first appearances there rise only 54% of the time, which is
chance.

### How a unit card reaches this plane

The unit card's name and class are drawn from this plane, not from the tile
font and not from the small font in `IMG.DAT` asset `#0`. The stat block beside
them (`LV`, `AT`, `DF`, `MP` and its digits) is the small font, on an
eight-pixel pitch against the plane's twelve. Its letters are the first row of
asset `#0`, matched pixel for pixel out of an unpatched framebuffer: cell `0x01`
is `A`, `0x02` `T`, `0x03` `D`, `0x04` `F`, `0x05` `M`, `0x06` `P`, `0x07` `V`,
`0x08` `H`, `0x09` `P`, `0x0A` `L`. So `LV` is the pair `0x0A 0x07` and `HP` the
pair `0x08 0x09` — the row is not in label order, and each label is two
independent cells.

**Those cells are named one byte at a time, from anywhere in the data.** The
`L` is a one-character string at `0x80010320` in `LANG1.EXE` — the byte `0x0A`
and a NUL — which `0x8002f44c` copies onto the stack before the card is drawn.
It sits immediately after the twelve unterminated cells of the unit command
menu at `0x80010314`, so a scan that reads to the next NUL swallows it into
that menu and reads thirteen cells where there are twelve. Translating the menu
then overwrote it, and the card drew asset `#0` cell `0x70` — two dots — in
place of the `L`.

This is a general hazard on this disc, not one bad byte: labels are stored as
fixed-length runs that cannot be null-terminated, because character code 0 is
`ア`. The rule the build follows is that **a harvested string ends at the next
address any `lui`/`addiu` pair names**, since whatever else the executable
points at is a datum of its own. Records addressed by offset are checked the
same way and refused if they cover a named byte.

Read out of `work/vram_ledin_jp.bin`, an unpatched capture of the pre-battle
screen, the class label `ファイター` is plane slots 27, 75, 1, 15, 74 and the
name `レディン` is 43, 58, 76, 39. Every cell matches its plane tile exactly,
144 pixels of 144, on a twelve-pixel pitch.

The key stages in `LANG1.EXE`, out of a longer chain that also runs through
`0x80016a60`, `0x8001c83c` and `0x80015c20`:

| Address | What it does |
| --- | --- |
| `0x800168e8` | half-width byte -> script code |
| `0x80016410` | script code -> plane slot |
| `0x800163c4` | plane slot -> glyph at `0x80170400 + slot * 18` |

`0x80016410` is the script text interpreter, the same one the dialogue uses:
a byte under 10 is a control code, `0x0A`–`0xF6` is `slot + 10`, and `0xF7` and
above open a two-byte escape worth `(byte - 0xF7) * 0xFF + next + 0xEC`. So
`レディン` encodes as `35 44 56 31`, which is how it appears 118 times in
`SCEN.DAT`.

Class names do not live in `SCEN.DAT`. They are half-width katakana in the
executable, reached through the 255-entry pointer table at `0x8007a4cc`, and
`0x800168e8` converts them. That converter is a mix of arithmetic and lookup:

Each branch produces a converter value, and they all meet
`addiu $v1, $v1, 0xa` at `0x80016a20`, which turns it into a script code. The
tables hold converter values, and what the value becomes depends on two
boundaries, one at the writer and one at the reader:

| Converter value | Script code | What happens |
| --- | --- | --- |
| up to `0xEC` | `0x0A`–`0xF6` | one byte; the plane slot equals the value |
| `0xED`–`0xF5` | `0xF7`–`0xFF` | one byte, but the reader takes it as an escape lead |
| `0xF6` and above | `0x100` and above | the writer emits two bytes |

| Input | Converter value |
| --- | --- |
| `0x20` | `0x54` |
| `0x30` | `0x5E` |
| other below `0x3A` | `byte + 0x24` |
| `0x47` (L1 only) | `0x1D0` |
| `0x3A`–`0xB0` | `u16` table at `0x80077eb8` (L2: `0x800763b8`), index `byte * 2` |
| `0xB1`–`0xD6` | katakana, combined with a following `0xDE`/`0xDF` for voicing |
| `0xD7` and above | `u8` table at `0x80077f45` (L2: `0x80076445`) |

Two entries confirm the `u16` table directly: byte `0xA7` yields slot 75 (`ァ`)
and byte `0xB0` yields slot 74 (`ー`), matching the pixels above.

The tail at `0x80016a28` writes the code out: below `0x100` it is one byte,
otherwise it emits `(code >> 8) + 0xF7` followed by the low byte. Note that
neither emitted byte is the slot — the interpreter recovers it as
`(first - 0xF7) * 0xFF + second + 0xEC`, and `0xFF` is not `0x100`.

The lookup table holds one hazardous but unused mapping in that middle row:
input `0xA3`, half-width `｣`, converter value `0xEE`, code `0xF8`. The writer
would emit that as a single byte because it is under `0x100`, and the
interpreter would then read `0xF8` as an escape lead and swallow the character
after it. No original class string contains `0xA3` — across 133 unique strings
in `LANG1` and 129 in `LANG2` the only bytes in the table's range are `0x47`
and `0xA7`–`0xB0` — so the original class renderer never takes that path. It
is a hazard for a new encoding, not an observed fault: any new encoding must
stay at or below `0xEC` or go deliberately two-byte. Byte `0x47`
is the worked example: converter value `0x1D0`, code `0x1DA`, emitted `F8 DA`,
and the interpreter reads back plane slot `0x2C5`, which is `Ｇ` — the
half-width `G` that starts `Gアント`, stored in the pool as `47 B1 DD C4`.

That escape is something the converter *produces*, never something the class
pool may contain: every pool byte is converted first.

**A translation must go through this converter.** Script codes cannot be
written into the class pool, because every byte of it passes through
`0x800168e8` first.

The names themselves are variable-length NUL-terminated strings behind the
pointer table, not fixed records, so what bounds a translation is the capacity
of each string region, one terminator per unique string, and every pointer
staying valid — plus the converter's own output, since a value of `0xF6` or
more becomes two bytes and the routine bounds-checks nothing it writes.

The pool is read by other code as well, on at least three further paths, so
nothing here says the small font is unused; it says this card does not use it.
Those paths are described below.

### Icons

Slots **1502** and **1503** are the controller buttons. Both are drawn in a
heavy stroke unlike anything else on the plane, and neither is named by either
script even once — while the thin `×` at slot 275, which looks similar at a
glance, is ordinary text used 375 times.

They are recorded the way Langrisser V records its icons: `group` is `symbol`
and **`char` is empty**. An icon with no character value cannot be handed to a
font and cannot be named by target text; the empty cell is the enforcement, not
a convention someone has to remember.

### Latin

All 26 capitals are present and used, plus two lower-case letters (`ｍ`, `ｚ`)
and the ten digits. It is not decoration — the game writes real Latin words:
`ＧＡＭＥＯＶＥＲ`, `ウィンドウＯＰＥＮ`, `ＮＰＣ`, `ＢＧＭ`,
`Ｆ．Ａ．Ｉインターナショナル`, and monster cries like `ＧＵＷＡＡＡＡＡ！` and
`Ｚｚｚｚｚｚ`. It also carries the stat abbreviations `ＡＴ`, `ＤＦ`, `ＭＰ`,
`ＭＶ` with `＋`, `－`, `×`, `（`, `）` — `ＡＴ＋８・ＤＦ－３`,
`ＭＰ×２・魔法射程＋３`, `ＭＶ＋２（部下含）`.

Of the 1502 drawn slots the script names 1372; 130 it never names. Those 130 are
**not** free: most are the surname kanji at 1408–1471, which the staff credits
draw from somewhere other than `SCEN.DAT`. `SCEN.DAT` silence alone does not
make a slot reusable.

## SCEN.DAT — the script container

### Catalog

The file opens with a `u32` little-endian pointer table; the last pointer equals
the file size, so N pointers describe N−1 chunks. Every chunk starts on a
`0x800` boundary — one CD sector — and the first pointer is `0x800`, so the
catalog owns the first sector.

| | `LANG1/SCEN.DAT` | `LANG2/SCEN.DAT` |
| --- | ---: | ---: |
| File size | `530,432` | `2,232,320` |
| Chunks | 21 | 107 |

This is the same catalog Langrisser V uses — `langrisser/scen.py` documents
`u32 chunk_pointers[]` with the last equal to the file size. Below it the two
formats part company.

### Chunk interior

A chunk begins with its own `u32` section table whose first entry is the table's
own byte size, which is what makes it self-describing. Section counts vary by
chunk (7, 9, 10, 13, 16 and 46 were all observed); most sections hold packed art
or code.

**Section 2 is the text**, in every chunk that has one — 21 of 21 in Langrisser
I, 106 of 107 in Langrisser II. It is a table in the same self-describing form
holding nine parts, and the executable addresses those parts by number:

| Part | Holds | Scope |
| --- | --- | --- |
| 0 | menu and system wording | shared |
| 1 | **character names** — the target of control `0x09` | shared |
| 2 | item, weapon and armour names | shared |
| 3 | spell and skill names, debug menu labels | shared |
| 4 | **the phrase table** — the target of control `0x04` | shared |
| 5 | dialogue | per chunk |
| 6 | short on-map labels | per chunk |
| 7 | narration and event text | per chunk |
| 8 | always empty | — |

"Shared" means literally the same bytes: parts 0–4 are one table copied into
every chunk. Langrisser I has a single variant of each across all 21 chunks;
Langrisser II has two or three across 106. A translation has to write each
variant back into every chunk that carries it.

### Text codec

Confirmed from the decoder at `0x800164E8` in `LANG2.EXE`:

| Byte | Meaning |
| --- | --- |
| `0x00` | end of string |
| `0x01`–`0x09` | control codes, four of which take the next byte |
| `0x0A`–`0xF6` | glyph, slot = byte − `0x0A` (slots 0–236) |
| `0xF7`–`0xFB` | two bytes: slot = 236 + (byte − `0xF7`) × **255** + next byte |

```mips
lbu   $a0, ($a1)          ; byte
sltiu $v0, $a0, 0xa       ; < 0x0A -> control
sltiu $v0, $a0, 0xf7      ; < 0xF7 -> slot = byte - 0x0A
addiu $v1, $a0, -0xf7     ; else bank = byte - 0xF7
sll   $v0, $v1, 8
subu  $v0, $v0, $v1       ; bank * 255
addiu $a0, $a0, 0xec      ; arg + 236
addu  $a0, $v0, $a0
```

A bank is **255** slots wide, not 256, and that is worth stating loudly because
a 256-wide guess reads as plausible nonsense: the neighbour of the right
character is still a real character, and the error grows by one per bank, so one
string looks almost right while another is clearly wrong.

Because the step is 255 and the argument is a full byte, **the banks overlap at
their seams**: `0xF7 0xFF` and `0xF8 0x00` both name slot 491. The game's own
packer takes the lower bank, and a rebuilt chunk has to do the same or it
differs from the original for no reason at all.

### Control codes

Codes `0x01`–`0x09` index a jump table at `0x8001017C`:

| Code | Handler | What it does |
| --- | --- | --- |
| `0x01` | `0x80016914` | takes one byte and stores it in a global — state, not text |
| `0x02` | `0x80016938` | selects a part/record pair from a `u16` table, advancing its own counter |
| `0x03` | `0x80016948` | prints a decimal number from a `u16` table |
| `0x04` | `0x8001689C` | takes one byte; prints string `byte` of part 4 |
| `0x05` | `0x80016968` | calls the glyph writer with `-1` — a blank |
| `0x06` | `0x80016978` | calls a hook — waits |
| `0x07` | `0x800167A4` | calls a hook and resets the cursor — new page |
| `0x08` | `0x800167DC` | advances Y by `0x10`, resets X — line break |
| `0x09` | `0x80016850` | takes one byte; prints string `byte + 2` of part 1 |

The cursor reset performed by `0x07` is caller-dependent. In the opening quiz
(`LANG1/SCEN.DAT`, chunk 20, part 5), every original internal page continues
with `0x05 0x08` (`<blank><line>`). Runtime verification shows why: without
that prefix the page appears blank. Together with the original control pattern,
this indicates that the first post-page row is outside the visible quiz window;
the exact caller-side cursor offset has not been disassembled. Other dialogue
callers begin drawing immediately after `0x07` and must not receive this prefix.
`l12_rewrap` infers such a prefix from the original records for each chunk/part
and applies it only when at least two continuations use it consistently.

`0x04` and `0x09` are one mechanism. Both call `0x80015C30(part, number)`, which
walks `number − 1` NUL-terminated strings from the start of that part and
returns a pointer; the caller then runs it as a nested stream and restores its
own pointer. This is `l45`'s macro — `F600` with an argument word — written for
a byte codec, and `0x09` is its `FBxx` dialog command.

Numbers are 1-based, so the zero-based index is `byte − 1` for `0x04` and
`byte + 1` for `0x09`.

### Part 4 is the phrase table

There is no separate macro table anywhere on the disc. Part 4 holds 239 strings,
`0x04` has 237 distinct operands, and the strings are what a compression table
looks like: `ラングリッサー`, `レイガルド帝国`, `手に入れた！`, `ごめんなさい`,
`そんなある日`, `ありがとう、`. Checked against the contexts that forced the
reading:

| Operand | Part 4 string | Reads as |
| --- | --- | --- |
| `0xD9` | `ない！` | `今度こそ負けない！`, `いけない！`, `危ない！` |
| `0xDA` | `のです` | `見つけたのですが` |
| `0x57` | `ません。` | `召喚できません。`, `装備できません。` |

About a third of the bytes in a line of dialogue are references into it. Part 1
is the same story for `0x09`: `カオス様を復活させ` comes out of it, which is the
plot of Langrisser II.

The translated build reconstructs part 4 after the shared text codec has tiled
each complete printable run. Repeated sequences of whole encoded tiles are
replaced by `0x04,index`; controls remain hard boundaries. Compressing Unicode
substrings before tiling is incorrect: a phrase boundary can split a pair glyph
and make a word render with full-cell gaps even though decoding still returns
the same letters. The packer expands every generated reference after rebuilding
the table and requires byte-for-byte equality with the pre-compression tiled
stream, so phrase compression cannot change spacing or pair alignment.

### How much text there is

Counting each shared table once rather than once per chunk:

| | Strings | Glyphs |
| --- | ---: | ---: |
| Langrisser I | 2,197 | 28,094 |
| Langrisser II | 10,364 | 216,460 |
| **Total** | **12,561** | **244,554** |

Counting the copies instead gives 150,885 strings and 1.13 million glyphs, which
is what a naive extractor reports. The duplication is 4.6× overall. For scale,
the Langrisser V pack carries 10,244 translated script records.

These are counts of stored bytes, so they under-count what a reader sees — every
`0x04` expands to a phrase — and over-count what has to be translated, since the
phrase table is written once and referenced everywhere.

## Writing it back

### There is no SYSTEM file, but SCEN.DAT is not the only text pool

This engine has no counterpart to `l45`'s `SYSTEM.BIN`. Most UI text lives in
`SCEN.DAT` like everything else, as parts 0–4 of each chunk's text section:
menu wording, character names, item names, spell and skill names, and the
phrase table. So "system" and "script" are one packing problem here, not two —
and a change to a shared part has to be written into every chunk that carries
that variant.

Two pools sit outside it, though, and neither is reachable through the pack
files.

**Half-width class names in the executables.** `LANG1.EXE` and `LANG2.EXE`
carry a 255-entry table of 32-bit pointers to pooled, NUL-terminated JIS X
0201 strings. The records are variable length, not twelve-byte fixed fields.
The release-specific offsets and the regions occupied by the pools are stored
in `data/releases/l1-2-ps1-jp/l12_exe_layout.json`:

| | Pointer table | String regions |
| --- | ---: | --- |
| L1 | `0x6ACCC` | `0x6AB28..0x6ACCA`, `0x6EDD8..0x6F0C2` |
| L2 | `0x6B128` | `0x6AF78..0x6B126`, `0x6F378..0x6F63C` |

The executables also carry a character-name pool with the same storage model.
It is distinct from character names in SCEN and is consumed by the same
small-font paths:

| | Pointer table | Records | String regions |
| --- | ---: | ---: | --- |
| L1 | `0x6B140` | 196 | `0x6B0C8..0x6B140`, `0x6F0C4..0x6F33C` |
| L2 | `0x6B59C` | 167 | `0x6B524..0x6B59C`, `0x6F63C..0x6F81C` |

Index 0 is blank. Indices 1–254 correspond in order to SCEN shared-part-3
records 222–475, but the class card does not read those SCEN strings.

The unit card reads this pool through `0x80016a60` and the converter, and
draws with the 12x12 plane, as described above. Four further paths in L1 read
the same pool and end somewhere else:

| Path | Ends in |
| --- | --- |
| `0x80045618` -> `0x800454c4` | the small font, IMG asset `#0` |
| `0x8002f31c` -> `0x8001b9e0` | the small font as well, via a different decoder |
| `0x80055850` -> `0x80055610` | combat atlas `#342`, copied out with `StoreImage`/`LoadImage` rather than drawn |
| `0x800395c0` -> `0x80033640` | the plane again: the name is spliced into a script message behind control byte 8 |

The ordinary small font is IMG asset `#0`, a 128x128 grid of 256 8x8 glyphs
whose slots `0xAE..0xFF` are blank in both games. The first and third paths
reach it through separate decoders. The combat setup is different:
`0x80046380` uploads 128x88 asset `#342` at exactly the same VRAM origin
`(0x300, 0)`, replacing asset `#0` before `0x80055610` copies class names into
the status panel. Thus the second decoder reads a different atlas even though
its source coordinates are identical:

| Reached by | L1 | L2 | Shape |
| --- | --- | --- | --- |
| first `$a0` decoder | `0x800454C4`; default at `0x800455C8`; additionally `0x47` -> `0x8F` | `0x80043D08`; default at `0x80043E0C`; additionally `0xA6` -> `0xAD` | the common branches below, plus the release-specific branch shown here |
| second `$a0` decoder | `0x80055610`; default at `0x800556E0` | `0x80053FF8`; default at `0x800540C8` | the common branches below; no `0x47` or `0xA6` branch |
| `$a3` decoder | `0x8002F31C`; default at `0x8002F404` | `0x8002DE08`; default at `0x8002DEF0` | no `0x47`/`0xA6`, `0x20` or below-`0x3A` branch |

All three answer `0xDE`/`0xDF` with `0x70`/`0x71`, subtract `0x70` from
`0xB1` and above, map `0xB0` to `0x6E` and `0xA5` to `0x20`, then compute
`byte - 0x35` for the rest. The two `$a0` decoders additionally map `0x20` to
`0x40` and subtract `0x1E` below `0x3A`. The `$a3` decoder subtracts in `$a3`,
which is why a search for `addiu $a0, $a0, -0x35` finds only the first two.
For class-pool inputs the common default addresses cells `0x05..0x7A`, glyphs
that are occupied, not blank. Per-game assignment must also exclude every
release-specific interception: `0x47`, `0xA5`, `0xB0` in L1 and `0xA5`,
`0xA6`, `0xB0` in L2.

Asset `#0` is blank at `0x00`, `0x0B..0x0C`, `0x1E`, `0x40` and `0xAE..0xFF`
and nowhere else: 87 cells total, 82 of them in the one contiguous run
`0xAE..0xFF`. The original asset is byte-identical between L1 and L2.

Changing the default subtraction is global, not private to classes. In L1 the
same decoders consume the character-name table at `0x8007A940`; that table
contains `0xA7`, `0xA8` and `0xAA..0xAF`, all of which take the default branch.
A global slide therefore corrupts names unless every affected pool is
re-encoded atomically, or the translated pools are routed through a
context-specific branch which leaves unrelated inputs unchanged. Merely
drawing new cells in the blank run does not make a global decoder patch safe.

**The implemented small-font encoding is an atomic codebook, not a slide.**
The class and character-name pools are resolved and tiled together. Class
labels may occupy ten cells and character names nine. Space uses blank slot
`0x00`; every target-language unit is rendered from the language pack's 8x8
font. Native Latin lookalikes are not reused: their palette indices and
baseline are part of the stored pixels, so a visually similar `C` or `O` can
have the wrong colour or placement for Russian text.

The verified blank cells are allocated first. If they are exhausted, the
allocator may use only the release-specific kana cells listed in
`small_font_reclaimable_slots`. The direct writer inventory, complete fixed-map
inventory and preserved `オープニング` / `エンディング` paths do not reach
these cells. The current build reclaims 12 cells in L1 (`41 42 43 46 47 49 4A
4B 4C 4D 4E 4F`) and 14 in L2 (the same set plus `50 51`). Every other
occupied native cell remains unchanged. Both the allowed set and the actually
used subset are emitted in the build report.

The source-byte allocator intersects the converter's free cells with the
default branch of all three small-font decoders. It excludes the converter's
live `0x74..0x83` data, release-specific decoder interceptions, and every byte
used by the preserved native `オープニング` / `エンディング` labels. Class
tokens are assigned first, and their native `byte - 0x35` results must avoid
the combat atlas slots used by digits, `+`/`-`, `%` and the strength bars.
Name-only tokens may use those source bytes because they never reach the combat
decoder.
Each converter-table entry assigned to the codebook carries two values: the
low byte is the 12x12 `FONT.DAT` slot and the high byte is the 8x8 asset-`#0`
slot. The large converter's indexed `lhu` is changed to `lbu`, so it consumes
only the low byte. All class units are therefore allocated to plane slots
`0..236`; the high byte cannot affect their script code.

The first `$a0` small-font decoder replaces its default subtraction with a
`jal` to a helper built inside the rewritten `$a3` decoder. The helper indexes
`table + source * 2 + 1` and returns the high byte. The `$a3` decoder itself is
replaced in place by one loop that performs the same high-byte lookup and calls
its original writer. The combat `$a0` decoder remains native; matching target
glyphs are written to the `byte - 0x35` slots of asset `#342`. No new code is
placed outside the original decoder functions, and no writable executable tail
is used.

L1 runtime confirmed this split-atlas design on the combat panel: native
`パイレーツ` / `パイク` became `Пират` / `Пикинер` instead of sampling
unrelated rectangles from asset `#342`. The protected digit, sign, percentage
and strength-bar slots remained intact.

The first implementation incorrectly treated a zero-filled EXE tail as a code
cave. A runtime RAM dump captured after the hire card froze proved that
`0x8007EB7C` had been overwritten by runtime data even though those bytes were
zero on disc. The hook jumped into that data. That model is rejected: zero
bytes in the file do not establish executable ownership or runtime stability.
The replacement leaves `0x6F37C..0x6F800` in L1 and `0x6F860..0x70000` in L2
byte-identical to the original executables. The L1 hire card subsequently
opened normally and rendered the class label `Солдат`, confirming the revised
path at runtime.

The release layout records every decoder site, resume address, direct call
site, fixed pool region and preserved-label pointer. The build refuses a
changed instruction signature or direct-call inventory, an intercepted
codebook byte, a class unit above plane slot 236, an over-capacity pool or
converter output buffer, a destination that is neither blank nor explicitly
reclaimable, or a pool round-trip that reaches the wrong 12x12/8x8 slot. UI and
small-font payloads are then merged into one `IMG.DAT` repack, bounded by the
original archive size.

The fourth is not a fifth renderer: `0x800395c0` clears a VRAM rectangle,
converts the name into a 24-byte local, writes control byte 8 in front of it
and passes the result to `0x80033640`, which reaches the script interpreter
through `0x800331e0 -> 0x80015c20 -> 0x80015bd0`. It therefore ends on the same
12x12 plane the card uses.

**Which screen each path serves has not been established** by static reading
alone, but two are now visible in a patched run: the mercenary-hire and
equipment screens draw the class name **twice**, once through the plane, where
it reads correctly, and once through a `byte - 0x35` small-font decoder, where
the same bytes land on occupied 8x8 slots and come out as six cells of garbage.
So a translated pool serves the plane path and breaks the small-font paths, and
the two cannot both be right until those decoders take a branch of their own.

**How the card's class names are translated.** The converter's own table is
the whole mechanism, and no instruction is patched. For a source byte in
`0x3A..0xB0` it reads a `u16` at `table + byte * 2` and adds ten, so the map
from source byte to plane slot is data. The class pool is rewritten whole, so
its own bytes are free to reassign.

**The two games share the design and nothing else.** Each has its own
converter and its own table, and they sit `0x1B00` apart:

| | L1 | L2 |
| --- | --- | --- |
| converter | `0x800168E8` | `0x800169C0` |
| `u16` table, `0x3A..0xB0` | `0x80077EB8` | `0x800763B8` |
| `u8` table, `0xD7` and above | `0x80077F45` | `0x80076445` |
| voicing pairs, 21 and 5 | `0x80077FC0`, `0x80077FEC` | `0x800764C0`, `0x800764EC` |
| block read from outside | `0x80077FA0..0x80077FBF` | `0x800764A0..0x800764BF` |
| `0x47` answered before the table | yes | **no** |

The last row is not a detail: in L1 the converter returns `0x1D0` for `0x47`
without ever reading the cell, so a symbol assigned there draws the wrong
glyph, and in L2 that branch does not exist and the cell is ordinary. Applying
either game's addresses to the other writes glyph codes over unrelated data and
leaves the real table untouched, which is exactly what happened to L2 between
`25301a8` and `3c2a2ba`.

So the build does not carry these numbers. `l12_class_plane.read_converter`
decodes the routine in the executable in front of it — the `lui`/`addiu` pair
that builds the table, the two `sltiu` bounds that give `0x3A..0xB0`, and every
`addiu $v0, $zero, imm` a `bne` compares the source byte with — and refuses to
write anything it cannot recognise. The release layout supplies only the
converter's address and the spans inside its table that other code reads —
the destination buffer's capacity is not recorded but followed through `$a1`
at every call site on each build, each buffer bounded by the next word-aligned
frame slot in its function; it comes out at 24 bytes in both games, six of 24
and two of 32, and every site is listed in the build report.
Each span is checked at both ends — its start because some `lui`/`addiu` outside the
converter builds it, its end because the second of the two `u16` arrays it
covers closes on `0x7FFF` — and compared with the original once more after the
table is written.

What that leaves free is `0x3A..0xB0` minus the block another function reads —
`0x80077FA0..0x80077FBF`, two arrays of eight `u16` ending in the sentinel
`0x7FFF` that `0x8001452c` block-copies out with `lwl`/`lwr`, which is bytes
`0x74..0x83` — minus `0x47` in L1: **102 cells in L1 and 103 in L2**, against
the class-only demand. The joint small-font codebook applies further exclusions
for decoder branches and preserved labels; it has 99 safe source bytes in each
game for the current 94 L1 / 95 L2 class-and-name units.

The voicing tables at `0x80077FC0` and `0x80077FEC` lie inside the table's span
too, at bytes `0x84..0x98` and `0x9A..0x9E`, and the build *does* hand those
cells out. They are read only for a source byte of `0xB1` or more followed by
`0xDE`/`0xDF`, and every byte the rewritten pool contains is a table index of
`0xB0` or less. The build proves that rather than assuming it: after writing,
it follows every pointer, converts the bytes it finds with the table it just
wrote, and requires the plane slots to be the ones the layout was planned in.

Two further branches of the same converter are mappable and currently unused:
the `u8` table (L1 `0x8007801C..0x80078044`, indexed `0x80077F45 + byte` for
`0xD7` and above), whose 32 free cells reach any slot up to 236; and the
arithmetic branch below `0x3A`, where the slot is `byte + 0x24`, so 56 free
bytes address slots 37..93 at fixed positions. Neither is needed at the
present unit count.

Two limits shape the encoding, and the build enforces both:

- slots `237..490` are unreachable, so the slot allocator keeps the class
  alphabet out of that hole and fails the build rather than emitting one
  inside it;
- a two-byte code may not end in `0x00`. The interpreter would cope, but
  `0x800395c0` copies the converted string onward until a NUL, so an embedded
  zero truncates the name.

Worked through the current L1 executable, the pool's `42 88 62 9c` becomes
plane slots 81, 31, 18, 104 and the glyphs `Боец`.

**The field is ten cells.** Text starts at x=136 on a twelve-pixel pitch and
the card's frame stands at x≈256, so an eleventh character runs past it: 33 of
the 131 Russian class names in L1 are too long as written.

**Long labels use deterministic pair glyphs.** A cell may hold two letters
drawn into one tile, the same packing principle used by script text. The joint
planner enumerates every non-overlapping pair placement that meets the field
limit, favours layouts that introduce the fewest shared pair units, then prunes
any pair no label still requires. It operates over both class labels and
character names, because they share the source codebook and small atlas.
Layouts are chosen per game, so a label shared by both games may be split
differently. The small-font hooks described above map those same units to the
8x8 atlas, so the plane and small-font paths consume one representation.

An earlier attempt gave the class strings a private single-byte alphabet in
asset `#0` and patched the two small-font decoders; it left the card in
garbage, because the card never samples asset `#0`.

Full terms come from each game's `names.csv`; shortened card forms live in
`class_names.tsv`. The twelve-character ceiling those forms are held to is the
tooling's own limit; the card field itself is ten cells, which pair glyphs
bring twelve characters inside. Class identity and English fan-canon naming were
cross-checked against the Saturn/PlayStation class charts at
<https://www.langrisser.wiki/wiki/Langrisser_I_Class_Charts>,
<https://www.langrisser.wiki/wiki/Langrisser_II_Class_Charts>, and the Fandom
class list at
<https://langrisser.fandom.com/wiki/Langrisser_I_%26_II_%28Remake%29_Classes>.
Where a term is already shared with another translated game, the existing
Russian project term takes precedence; an external disagreement must be
resolved explicitly rather than silently changing that term.

**Screens the engine typesets itself.** The title menu, the world-map header
`シナリオ　１`, the pre-battle menu
(`兵士配属`, `アイテム装備`, `指揮官配置`, `出撃`), the shop, the options
screen and the unit command menu are all drawn with the tile font described
above, not with `FONT.DAT`.

**The battle status bar uses the 8x8 small font in IMG asset `#0`.** Fresh
L1 RAM/VRAM dumps identify each letter of `SCENARIO` and `TURN` as a `SPRT_8`
primitive. `SCENARIO` reads the slot table
`9a 9b 9c 8d 9d 8c 9e 9f`, at EXE file offset `0x6EDC8` in L1 and `0x6F368`
in L2. `TURN` loops over four consecutive slots from base `0x8A`; the two
`addiu a0,s2,0x8a` instructions are at L1 file offsets `0x36614`/`0x36634`
and L2 offsets `0x34E58`/`0x34E78`.

These sources share native cells: `SCENARIO` uses slot `0x8C` for `R` and
`0x8D` for `N`, both inside the original `TURN` run. Overwriting that run with
`ХОД ` was rejected in runtime: it changed `R` to orange `Д` and `N` to a
blank, producing `SCE AДIO`. The builder instead reserves a separate
contiguous four-slot run for `ХОД `, patches both loop immediates, and rewrites
the `SCENARIO` table to independently allocated coloured glyphs. It preserves
the native coloured `C`, `E` and `A` cells for the identical Cyrillic shapes
`С`, `Е` and `А`. The source table and all four instructions are validated
against release data before writing. IMG asset `#3` is unrelated to this
status row and must not be patched for either label.

**The combat status panel is a different renderer and a different source.**
The lower panel shown during a combat animation is cached in VRAM and drawn as
two 128x104 sprites. In L1, `0x80046380` uploads IMG assets `#334` and `#335`
as the frame halves. Assets `#337` and `#338` hold the fixed `HP`, `AT`, `DF`
and `地形` labels split at the same 128-pixel boundary. The engine overwrites
the first eight pixels of the `地形` row with the current terrain icon, leaving
24 pixels for its translated caption. During a magic attack,
`0x80047a64` uploads `#339` and `#340` over the first sixteen rows, replacing
`HP` with `魔法`. `0x80055b44` then samples the two halves from the 4bpp page at
VRAM `0x2e0,0x100`.

The spell name is not part of those bitmaps. `0x80047a64` resolves SCEN part 0
record `spell_id + 0x11`, typesets it to the 12x12 plane at `0x380,0`, and the
combat panel samples that plane separately. This is why a translated spell can
appear beside native fixed labels. It also proves that neither the asset-`#0`
writer `0x8001b9e0` nor `FIGHT.DAT` supplies the labels. Assets `#334..#340`
used here are byte-identical between the shipped L1 and L2 IMG archives.

**The main-menu save-list screen uses the same tile font through `MAP.DAT`.**
This is the screen opened through `Загрузка` (`LOAD`) in the main menu, not a
pre-battle or scenario-loading screen. `LANG1.EXE` does hold
`データがありません` at `0x800103c8`, but that literal belongs to another
card-management path and is not the source used here.

The active L1 chain is `0x80034838 -> 0x8001b44c / 0x80033af4`. The first
function creates a 32 x 32 surface. `0x8001b44c` decompresses window-template
type 7 for the `LOAD` heading, while `0x80033af4` composes the four save rows.
A write breakpoint on the first visible `デ` stopped in the generic surface
initializer at `0x8001a8c8`; its saved caller identified `0x80034838`. The
surface's tile groups then matched the decoded templates exactly.

`/LANG1/MAP.DAT` and `/LANG2/MAP.DAT` are byte-identical 1,300-byte
containers. The first word is both the directory size and first payload offset:
`0x3c`, so the directory has fifteen little-endian offsets describing fourteen
payloads. Equal adjacent offsets denote an empty entry. Every non-empty payload
is an independent stream using the same LZ codec as `IMG.DAT`. Its decoded
form is:

```text
u8 width_in_tiles
u8 height_in_tiles
u16 tiles[width_in_tiles * height_in_tiles]
```

Tile-font characters occupy aligned 2 x 2 groups. For character code `c`, the
four entries are `0x100 + c*4` through `0x103 + c*4`, in row-major order.
Entry 3 is an 18 x 2 tilemap containing the nine characters
`データがありません`; entry 7 is an 8 x 2 tilemap containing `LOAD`; entry 13
is a 17 x 2 tilemap whose six aligned character cells contain `面の続きから`. The
load-list producer prepends the
save-slot number to entry 13, so the visible original line is, for example,
`1面の続きから`. The similar EXE literal `の続き` belongs to another path and
does not translate this row. `langrisser.l12_map` rebuilds the offset directory
after recompression and refuses output larger than the original file. The
standard build patches these entries through the common UI-cell allocator and
injects a fixed-size `MAP.DAT` for each game. Runtime verification in L1
confirmed `Загрузка` and all four `Пусто` rows; entry 13 is translated as
`Продолжить` and remains a runtime check.

`0x8001c248(surface, x, y, code)` expands one character code into the four
8 x 8 tiles at `code * 4 + 0x100`; four tiles in a row of the texture unfold
into a 16 x 16 character, four characters fit a 128-pixel row, and sixty-four
fill one asset. Assets `#37`, `#38` and `#63` therefore hold codes 0-63,
64-127 and 128-165; 166 upwards is empty. The set is recorded in
`data/common/font_mapping/l1_2_ui_font_map.csv`.

The strings are literals in the executables, one byte per character,
terminated by `0x00`, with **no offset table** — each is reached by a
hard-coded `lui`/`addiu` pair, so `l12_uistrings` finds them by walking those
pairs and keeping the ones a function that reaches the character writer refers
to. Both executables carry the same sixteen.

That last filter is a confidence test, not a fact: dropping it turns up 137
decodable strings in `LANG1.EXE` against 18, most of it data that happens to
decode. It bounds what the build **writes**, and nothing else.

Character code 0 is `ア`, so a run of labels **cannot** be null-terminated
and the engine reads fixed lengths instead. The pre-battle menu is one such
run: four six-character cells end to end at `0x80079b48` in `LANG1.EXE` and
`0x80079c50` in `LANG2.EXE` — `兵士配属`, `アイテム装備`, `指揮官配置`,
`出撃`. No scan for strings finds it, which is why a pack may also address a
record directly, as `@<file offset>:<characters>`.

Two properties govern a translation:

- **Length is fixed.** A string is often a table read by position: the options
  screen is fifteen six-character labels in one 90-byte run and the cursor
  lands on a fixed character column, so a cell may not move. A pack therefore
  writes cells, one per original character.
- **A cell is sixteen pixels.** Too narrow for a Russian word, so a cell holds
  two letters drawn side by side — the pair-glyph trick the plane already uses
  — and each distinct pair becomes one new character code. The font leaves 26
  cells empty; the rest have to be taken from Japanese characters nothing
  needs any more, and **which those are is a different question from where a
  string ends**. A string ends at a terminator because that is where the
  engine stops reading. A code is free only if nothing anywhere names it, and
  a terminator says nothing about that: `アイテム装備` is `00 01 02 03 04 05`,
  so a scan that stops at the first `0x00` declares everything behind it
  unused. That is exactly how a pass once handed out the codes for `置` and
  `属` and the RAM dumps caught the pre-battle menu drawing them in Russian.
  `l12_uistrings.code_runs` answers the second question instead: from every
  address a `lui`/`addiu` pair names, read on past a single `0x00`, treat two
  in a row as padding, keep a run of one byte — the unit card's `L` is one —
  and keep what has been read when the run turns into something that is not
  text. Pointers are not the only way to name a glyph, either: a routine can
  build a label in registers and store it nowhere, as the shop's heading does,
  so `immediate_codes` also keeps every code a function that reaches the
  character writer loads as a constant, in any register. A run is excused only
  for as far as this build actually overwrites it, by address and length, so
  what a run holds past the translation still counts. On those rules Langrisser
  I frees 10 codes and Langrisser II 12, for budgets of 36 and 38 cells against
  the 36 the pack spends. Neither rule is a proof of freedom — a code named
  through `$gp`, an index or a table this scan does not model would still slip
  through — so the budget is spent knowing it rests on an incomplete inventory,
  and the build reports the released codes, which of them it overwrote, and
  what is left spare. `l12_build_ui` does the
  assignment, redraws the font assets and rewrites the executables.

Some labels have no byte string at all. Both executables build the same four
labels in code, and `l12_build_ui` recognises their instruction shapes rather
than assuming either executable's addresses:

| Label | L1 producer | L2 producer | Representation |
| --- | --- | --- | --- |
| `アイテム装備` | loop at `0x8003765c` | loop at `0x80035f50` | codes `0..5` in order |
| `指揮官` | loops calling at `0x8002ffd0`, `0x80030528` | loops calling at `0x8002eabc`, `0x8002ef78` | codes `0x0a..0x0c` in order |
| `決定` | calls at `0x80030d04`, `0x80030d18` | calls at `0x8002f754`, `0x8002f768` | immediate codes `0xa0`, `0x32` |
| `戦果報告` | calls at `0x8005ec1c..0x8005ec58` | calls at `0x8005d148..0x8005d184` | immediate codes `0x3c`, `0x9b..0x9d` |

The two loops cannot name arbitrary non-contiguous replacement codes, so their
source glyph cells are redrawn in place. The two direct sequences have their
`$a3` immediates changed to ordinary assigned codes. The build requires exactly
one shop loop, two commander loops and one occurrence of each direct sequence;
it refuses a changed executable before writing anything.

The 60-cell and 30-cell option runs are complete fixed-position records. A
language pack marks them `!reclaim:` only when it replaces the whole run. Their
non-ASCII source codes, together with the patched direct-label codes, then stop
being live and may be allocated to target cells. The sequential loop codes
remain reserved. With the current Russian pack this supplies 32 proven
replacement codes in addition to the 26 blank cells and the separately
reported scan-based codes: 66 target cells are allocated, leaving two spare in
L1 and four in L2. Reports keep the proven replacements separate from the ten
L1 / twelve L2 scan candidates whose risk is described above.

Runtime verification in L1 confirmed the code-built pre-battle and shop UI:
the commander heading renders as `Отряд`, the shop heading as `Вещи`, and the
hire confirmation as `OK`.

Generated phrase references are forbidden in translated speaker-name records.
The name renderer switches to the plate colour while expanding a phrase but
does not restore that colour before drawing a direct suffix. Compressing
`Командир империи` as a phrase-backed `Команд` plus an inline `ир империи`
therefore rendered the two parts in different colours. `l12_phrases` keeps the
entire name part inline and rejects an explicitly authored phrase reference in
that part.

The unit-card captions are a separate fixed representation. They are not byte
strings and do not pass through any of the three small-font decoders. The
executables hold arrays of little-endian `u16` values, one direct asset-`#0`
glyph slot per cell; a screen function copies each array to its stack frame
and submits the resulting tilemap. The complete translated inventory in these
maps is `しきはんい`, `しゅうせい`, `MP`, `MV`, `LV` and the individual `A`, `T`,
`D`, `F` cells used to compose `AT`, `DF`, `A+`, `D+`, `A` and `D`. Their
release-specific locations are:

| Label | Native slots | L1 file offsets | L2 file offsets |
| --- | --- | --- | --- |
| `しきはんい` | `30 31 32 33 34` | `0xAAC`, `0xC9C` | `0xABC`, `0xCAC` |
| `しゅうせい` | `30 35 36 37 34` | `0xAE4`, `0xCAA` | `0xAF4`, `0xCBA` |
| `MP` | `05 06` | `0xAC0`, `0xB44`, `0xC70`, `0xD1C`, `0xD96` | `0xAD0`, `0xB54`, `0xC80`, `0xD28`, `0xDA2` |
| `MV` | `05 07` | `0xAD2`, `0xBA4`, `0xC8C`, `0xD24` | `0xAE2`, `0xBB4`, `0xC9C`, `0xD30` |
| `LV` | `0A 07` | `0xB08`, `0xB20`, `0xD7E` | `0xB18`, `0xB30`, `0xD8A` |
| `A` | `0301` | 11 copies in the recorded regions | 11 copies in the recorded regions |
| `T` | `0302` | 6 copies in the recorded regions | 6 copies in the recorded regions |
| `D` | `0303` | 11 copies in the recorded regions | 11 copies in the recorded regions |
| `F` | `0304` | 6 copies in the recorded regions | 6 copies in the recorded regions |

These offsets, native slot sequences and the bounds of every copied static-map
region are release data in `l12_exe_layout.json`; target cells are `!small:`
records in the language pack. `l12_classes.patch_labels` scans those regions
and requires the discovered copies to equal the recorded offsets, then
validates every native sequence before it writes anything, allocates all
target cells through the same asset-`#0` codebook as class and character
names, and reads every replacement back. Thus an added or omitted copy is a
build failure rather than untranslated UI. The inventory currently contains
50 map-cell occurrences per executable. If a pack supplies one static
small-font label it must supply the complete set, so a partially translated
map cannot build.

Colour is part of the 8x8 glyph pixels, not a property applied to the whole
label. Native status glyphs use palette index 2 or 14, while ordinary generated
Cyrillic uses index 1. The release records a `custom_ink` for labels that need
a colour-specific private glyph. The same letter therefore receives separate
cells when it occurs in ordinary white text and in a coloured status label.
The Russian mapping is `Зона`, `Бонус`, `ОМ`, `ОД`, `УР`,
`А`, `Т`, `З` and `Щ`. Thus the composed status labels become `АТ`, `ЗЩ`,
`А+` and `З+`; the isolated `A`/`D` cells become `А`/`З`.

The 12x12 card has a measured ten-cell class field. A `class_names.tsv` row
may add a third, stricter cell limit when another established renderer clips
that layout. The observed 8x8 rendering of `Мастер меча` is constrained to
eight cells and becomes `Ма|ст|ер| |м|е|ч|а`, without shortening the displayed
name or changing the ten-cell default for other classes.

The joint class/name cell planner also performs bounded two-for-one pair-set
reductions. This keeps the translated text unchanged while limiting how many
verified kana cells must be reclaimed after the blank pool is exhausted.

An explicit limit also requests a uniform per-word layout before the general
pair minimizer runs. A word is therefore entirely single-cell or entirely
paired when that can satisfy the limit; mixed forms such as `М|а|ст|ер` are
rejected for the constrained label.

Some shared UI records have a still tighter field than the normal script
window. Their target text remains ordinary text in `SCEN/shared.txt`; a
language pack may provide `fixed_cells.json` to state only the cell layout.
For the five `歩兵` records, Russian `Пехота` is encoded as two explicit
12x12 units, `Пех|ота`. Triple units use a compact three-glyph renderer and
are reserved by the common font-slot planner. Other occurrences of `Пехота`
continue to use normal singles and pairs, so dialogue typography is unchanged.
At three pixels wide, nearest-neighbour reduction removes the crossing strokes
of Terminus `х`; the compact renderer therefore supplies its measured 3x6 form
directly instead of treating that broken reduction as font data.

Vertical corrections belong to the character that needs them, not its whole
cell. In particular the source font's ellipsis is moved down inside a pair,
while the adjacent character stays on the normal baseline. Moving the entire
tile made `Идёт запись…` encode its final `ь…` with a dropped soft sign and
made `А-а…!` drop the lowercase `а`.

All-caps objectives are compact but uniform. The Russian packs reserve the
boundary pairs needed to tile `×УСЛОВИЯ ПОРАЖЕНИЯ` as
`×У|СЛ|ОВ|ИЯ| П|ОР|АЖ|ЕН|ИЯ`; this avoids a lone full-width `П` among paired
letters without making every capital full-width.

Two earlier readings of these screens were wrong and are withdrawn: that they
draw `FONT.DAT` at 4/3 scale (the tile font is genuinely 16 x 16, and matching
upscaled framebuffer samples against 1536 tiles produced coincidences), and
that no table names their glyphs.

### The round trips

There are two, and a translation needs both. `--verify-text` decodes every
string to text and encodes it back:

| | Strings | Byte-identical |
| --- | ---: | ---: |
| `LANG1/SCEN.DAT` | 24,957 | **24,957** |
| `LANG2/SCEN.DAT` | 126,445 | **126,445** |

Two things make that exact rather than approximate. The plane draws some
characters twice, so a character alone does not say which slot wrote it; the
first slot is canonical and any other is written as a raw `<$XXXX>` tag, the way
`l45` writes one. And the bank seams are honoured, as above.

`--roundtrip` then reads every chunk, rebuilds it from what it read, and
compares:

| | Chunks | Byte-identical |
| --- | ---: | ---: |
| `LANG1/SCEN.DAT` | 21 | **21** |
| `LANG2/SCEN.DAT` | 106 | **106** |

Rebuilding means the text section is written afresh from its parts, the chunk's
own section table is recomputed because every section after the text one moves,
and the chunk is padded back to the length it had. Nothing is copied through
except the sections this format does not touch.

### Writing a pack back

`langrisser/l12_sceninsert.py` is the counterpart of the dump and the same
shape `sceninsert` has for `l45`: the original file is the base, the pack
supplies the records it has translated, and a record it leaves out stays as it
was, because a partial translation has to build. Records are addressed
`chunk / part / index`, which is how the dump writes them, so nothing has to
agree on a separate id scheme.

Feeding the dump straight back in reproduces both files byte for byte —
24,957 records for Langrisser I and 126,445 for Langrisser II, none of them
written, because none of them changed. Editing one record changes exactly two
bytes and the file still rebuilds and re-reads.

That works because a record is one line and breaks are tags, not real
newlines. With real newlines a break at the edge of a record is
indistinguishable from the separator after it, and the last record of every
part silently gained one.

The encoder refuses a character the plane does not have rather than dropping
it. Right now that means Cyrillic is refused: the target glyphs are not in
`FONT.DAT` yet, and building them is the next stage, not a detail of this one.

### The growth budget

Chunks start on `0x800` boundaries, so each one ends with padding that a longer
text section can eat before anything has to move:

| | Chunks | Padding | Median per chunk |
| --- | ---: | ---: | ---: |
| `LANG1/SCEN.DAT` | 21 | 24,233 bytes | 1,203 |
| `LANG2/SCEN.DAT` | 106 | 120,805 bytes | 1,101 |

About a kilobyte per chunk is the first local budget. When a chunk needs more,
the shared fixed-size container rebuilder gives it another sector, rewrites the
catalog and reclaims trailing sectors from later chunks. Every chunk remains
`0x800`-aligned and the file-level size stays unchanged; the build refuses if
the complete set no longer fits.

Two things make the budget go further than it looks. The phrase table is one
indirection the target text can use as well: a Russian ending or a recurring
name costs a two-byte reference per use once it is in part 4. And parts 0–4 are
shared, so translating them is paid for once per variant, not once per chunk.

## How the target text will use the plane

Same two mechanisms Langrisser V already builds, and for the same reason — a
slot is one 12 × 12 cell whatever is drawn in it:

- **Menu and interface**: single letters, mostly capitals, one per slot, centred
  in the cell. This is what the game already does with `ＡＴ`, `ＤＦ`, `ＭＰ`,
  `ＭＶ`, and what `build_font` renders for Langrisser V. Which labels these are
  is the language pack's `fullwidth_units`: an uppercase run named there (`АТ`,
  `ЗЩ`, `ОМ`, `СЦЕНАРИЙ`, `КОНЕЦ`, `ИГРЫ`) draws one full cell per letter, and
  no letter of it may be folded into a pair with an adjacent space or
  punctuation.
- **Everything else** — dialogue, inscriptions, monster cries, and capitals
  that are prose rather than a label: two target letters packed into one cell,
  the compact pair glyphs `build_font` already generates.

Langrisser V infers the first group instead of declaring it — any run of three
or more capitals is a menu label there — and that inference is wrong for this
script. The objectives heading `勝利条件` is drawn at the size of the panel
under it, so `УСЛОВИЯ ПОБЕДЫ` has to be too: as full-size singles it is
fourteen cells against a panel of fifteen, and its `敗北条件` counterpart is
seventeen and does not fit at all. In pairs they are eight and ten. The same
holds for the katakana-voiced demon of Langrisser II scenario 18, whose shouted
lines are body text in the original and would otherwise render at twice the
width of the sentences around them. So `compact_caps_runs` turns the inference
off for this engine and `fullwidth_units` carries the list instead.

Which of the two a run of text gets is not a matter of taste, and it decides how
wide a line is: `УСЛОВИЯ ПОБЕДЫ` is fourteen cells where `Условия победы` is
seven. So a width may only be measured by tiling the text through the plane the
build draws with — `Writer.cells`, which is what `l12_rewrap` lays out by and
`l12_validate` checks against. A rule of thumb ("Cyrillic pairs up, so halve the
letters") is right for prose and silently wrong for every heading.

Digits have no narrow form here. The plane carries the Japanese full-width
`０`–`９` and no ASCII ones, so a number written as `23` cannot be drawn at all;
it has to be `２３`, one cell per digit, exactly as the original writes it.

The slot budget is tight: 34 blank slots, and the 130 the script never names are
mostly credit surnames that something outside `SCEN.DAT` still draws.

## Where this lives in the project

Nothing here needed a new concept — the disc fits the axes the repository
already has:

| Path | What it holds |
| --- | --- |
| `data/engines/l12/manifest.json` | the container family: glyph cell, container list, codec |
| `data/games/l1/manifest.json`, `data/games/l2/manifest.json` | one per game, both naming engine `l12` and the shared font map |
| `data/releases/l1-2-ps1-jp/manifest.json` | the disc: two games, their roots and boot files, and the Redump fingerprint of its data track |
| `data/common/font_mapping/l1_2_font_map.csv` | the slot map, in `common/` because the two `FONT.DAT` files are byte-identical |

The tools take `--game` and `--release` like the rest, so `l12_scen --game l1`
resolves its script, its slot map and its disc from the manifests.

`langrisser/l12_scen.py` carries only what differs from `l45`: the section
table, the nine parts, the byte codec and the control codes. The chunk pointer
table comes from `scen.read_chunk_spans` and the slot map from
`scen.load_charmap_csv`; `langrisser/l12_review_html.py` builds its styling on
`review_html`'s.

## Still open

- **Chunk to scenario binding is done**, but the scenario *number* the title
  card prints comes from control `0x03`, so the card reads `SCENARIO-<number>`
  rather than a literal.
- **`0x02` and `0x03` require caller-specific substitutions.** Control 2
  selects a runtime part/record pair; known message callers default it to
  part 1, record 2. That does not establish editable input or a universal
  four-cell name limit. Control 3 prints a decimal value supplied by its
  caller. Resolve both against the actual built tables and numeric producer,
  rather than borrowing Langrisser V's player-name contract.
- **`0x01` never appears.** Not once in either script. Its handler stores a byte
  in a global and prints nothing, so there is nothing to preserve and nothing to
  measure.
- **Writing back.** Do not compact a rebuilt chunk merely because translated
  text made it smaller. A runtime bisect identified `8caa7b7` as the first
  black-background build: its slot optimisation made L1 chunks cross lower
  sector boundaries, and the packer shifted 19 chunk starts. The same commit,
  font assignments and encoded records display the pre-battle background when
  every fitting chunk is padded back to its original span. This proves that
  the movement causes the regression, but not why the engine is sensitive to
  it. `container.pad_chunk` therefore preserves an original span whenever the
  rebuilt chunk fits; genuine overflow still enters the fixed-size repack path.
