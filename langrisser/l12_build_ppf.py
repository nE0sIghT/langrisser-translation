#!/usr/bin/env python3
"""Build the Langrisser I & II patch: plane, both scripts, one PPF.

The disc carries two complete games that share a glyph plane, so the build is
one pass over the release rather than one per game: assign slots from what both
translations need, draw the plane once and write it into both game directories,
insert each script, inject, diff.

The alphabet is reassigned on every build on purpose. Which kanji can be
sacrificed depends on how much Japanese is left, so the pool grows as the
translation does and the packing gets better by itself; pinning yesterday's
assignment would freeze the worst version of it.

Nothing may change size — the data track is followed by CD audio — so the
inserter keeps the container's length and the injector refuses to grow a file.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from langrisser import imgdat
from langrisser.game import add_game_args, game_from_args, load_game
from langrisser.l12_scen import SLOT_TABLE
from langrisser.media import writer_for
from langrisser.ppf3 import write_ppf3
from langrisser.project import (add_language_args, language_from_args,
                                load_language)
from langrisser.release import add_release_args, release_from_args


def run(*cmd: object) -> None:
    subprocess.run([sys.executable, *(str(c) for c in cmd)], check=True)


def changed_spans(before: bytes, after: bytes) -> list[dict[str, int]]:
    """Contiguous byte ranges changed between equal-size executable images."""
    if len(before) != len(after):
        raise ValueError(f"cannot diff unequal files: {len(before)} != {len(after)}")
    spans: list[dict[str, int]] = []
    start = None
    for pos, (old, new) in enumerate(zip(before, after)):
        if old != new and start is None:
            start = pos
        elif old == new and start is not None:
            spans.append({"start": start, "end": pos, "bytes": pos - start})
            start = None
    if start is not None:
        spans.append({"start": start, "end": len(before), "bytes": len(before) - start})
    return spans


def img_change_manifest(before: bytes, after: bytes) -> dict[str, object]:
    """Describe payload and directory changes in an IMG.DAT build product."""
    old_entries = imgdat.parse_toc(before)
    new_entries = imgdat.parse_toc(after)
    if len(old_entries) != len(new_entries):
        raise ValueError("IMG.DAT entry count changed")
    changed = []
    relocated = []
    for old, new in zip(old_entries, new_entries):
        old_payload = before[old.offset : old.end]
        new_payload = after[new.offset : new.end]
        if old_payload != new_payload:
            changed.append(old.index)
        if (old.offset, old.end) != (new.offset, new.end):
            relocated.append(old.index)
    return {
        "size_before": len(before),
        "size_after": len(after),
        "changed_assets": changed,
        "relocated_assets": relocated,
        "directory_changed": before[:old_entries[0].offset] != after[:new_entries[0].offset],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_language_args(ap)
    add_game_args(ap, default="l1")
    add_release_args(ap, default="l1-2-ps1-jp")
    ap.add_argument("--orig-bin", default=None)
    ap.add_argument("--work-bin", default=None)
    ap.add_argument("--out-ppf", default=None)
    ap.add_argument("--build-dir", default=None)
    ap.add_argument("--translation-root", default=None,
                    help="Override the selected --game's SCEN directory. The "
                         "other game on the disc keeps its language pack; useful "
                         "for throwaway builds that must not touch tracked text.")
    ap.add_argument("--skip-ui", action="store_true",
                    help="Diagnostic build: keep the original EXE/tile font, "
                         "but retain script, FONT.DAT, and translated bitmap assets.")
    ap.add_argument("--skip-img", action="store_true",
                    help="Diagnostic build: keep IMG.DAT byte-identical.")
    ap.add_argument("--patch-version", default="dev",
                    help="Version rendered in translated title credits.")
    ap.add_argument(
        "--jobs", type=int, default=0,
        help="Parallel L1/L2 SCEN chunk compressors (default: up to 8).",
    )
    args = ap.parse_args()

    release = release_from_args(args, platform="ps1")
    games = list(release.games)
    # The language pack has to be this disc's. Resolved without a game it
    # falls back to Langrisser V's, whose description would then be stamped
    # into a Langrisser I & II patch.
    game = game_from_args(args)
    if game.code not in games:
        raise SystemExit(f"{game.code} is not on release {release.code}")
    args.lang_root = str(game.root / "lang")
    lang = language_from_args(args)
    build = Path(args.build_dir) if args.build_dir else release.build_root
    build.mkdir(parents=True, exist_ok=True)
    orig_bin = Path(args.orig_bin) if args.orig_bin else release.image
    if orig_bin is None:
        raise SystemExit(f"release {release.code} declares no source image")
    if release.l12_exe_layout is None:
        raise SystemExit(f"release {release.code} declares no L1/L2 executable layout")
    release_layout = json.loads(release.l12_exe_layout.read_text(encoding="utf-8"))
    launcher_layout = release_layout.get("launcher_credits")
    if launcher_layout is not None and not isinstance(launcher_layout, dict):
        raise SystemExit("launcher_credits in the release layout must be an object")

    roots = {
        code: load_language(
            args.lang, load_game(code, args.game_root).lang_root, code
        ).script_dir
        for code in games
    }
    if args.translation_root:
        roots[game.code] = Path(args.translation_root)
    for code, root in roots.items():
        if not root.is_dir():
            raise SystemExit(f"{code} translation root is not a directory: {root}")

    # One generated table for the disc: the plane is shared, so a slot spent on
    # one game is spent on the other. Written here rather than over the pack's
    # copy, so an ordinary build leaves the tree alone.
    build_assignments = build / SLOT_TABLE.format(suffix=lang.suffix)
    slot_args: list[object] = [
        "-m", "langrisser.l12_font_slots",
        "--lang", args.lang, "--game", games[0], "--release", release.code,
        "--out", build_assignments,
    ]
    for code in games:
        slot_args.extend(["--translation-root", f"{code}={roots[code]}"])
    run(*slot_args)

    font_dat = build / f"FONT.{lang.suffix}.DAT"
    font_args: list[object] = ["-m", "langrisser.l12_build_font",
        "--lang", args.lang, "--game", games[0], "--release", release.code,
        "--assignments", build_assignments,
        "--out-font-dat", font_dat]
    for code in games:
        font_args.extend(["--translation-root", f"{code}={roots[code]}"])
    run(*font_args)

    injections = {}
    launcher_manifest = None
    for game in games:
        # Checked against the table this build actually drew with, because a
        # width depends on which pairs the plane holds and a stale table would
        # answer for a plane nobody is shipping.
        run("-m", "langrisser.l12_validate",
            "--lang", args.lang, "--game", game, "--release", release.code,
            "--translation-root", roots[game],
            "--assignments", build_assignments)
        out_scen = build / f"SCEN.{game}.{lang.suffix}.DAT"
        insert = ["-m", "langrisser.l12_sceninsert",
                  "--lang", args.lang, "--game", game, "--release", release.code,
                  "--translation-root", roots[game],
                  "--assignments", build_assignments,
                  "--jobs", args.jobs,
                  "--out-scen", out_scen]
        run(*insert)
        injections[release.media_path("SCEN.DAT", game)] = out_scen
        # Both game directories hold their own copy of the same plane.
        injections[release.media_path("FONT.DAT", game)] = font_dat
        # Screens that are painted rather than typeset. Each game's archive is
        # its own, so this runs per game against that game's pack.
        out_img = build / f"IMG.{game}.{lang.suffix}.DAT"
        if args.skip_img:
            out_img = Path("work", game, "extracted", "IMG.DAT")
        else:
            run("-m", "langrisser.l12_build_img",
                "--lang", args.lang, "--game", game,
                "--out-img-dat", out_img)
        # Screens the engine typesets from its own tile font. The archive is
        # threaded through, because the font lives in it and the pack's own
        # redraws have already been applied to that copy.
        exe_path = f"{release.game_root(game).rstrip('/')}.EXE"
        src_exe = Path("work", game, "extracted", Path(exe_path).name)
        out_exe = build / f"{Path(exe_path).stem}.{lang.suffix}.EXE"
        out_ui = build / f"IMG.{game}.{lang.suffix}.ui.DAT"
        src_map = Path("work", game, "extracted", "MAP.DAT")
        out_map = build / f"MAP.{game}.{lang.suffix}.DAT"
        ui_report = build / f"ui.{game}.{lang.suffix}.json"
        if args.skip_ui:
            out_ui = out_img
            ui_data = {"game": game, "skipped": True}
        else:
            run("-m", "langrisser.l12_build_ui",
                "--lang", args.lang, "--game", game, "--release", release.code,
                "--exe", src_exe, "--img-dat", out_img,
                "--map-dat", src_map,
                "--out-exe", out_exe, "--out-img-dat", out_ui,
                "--out-map-dat", out_map,
                "--assignments", build_assignments,
                "--report", ui_report)
            ui_data = json.loads(ui_report.read_text(encoding="utf-8"))

        class_source = Path("work", game, "extracted", "CLASS.DAT")
        if not class_source.exists():
            from langrisser import iso_mode2

            with orig_bin.open("rb") as fh:
                iso_mode2.extract_file(fh, release.media_path("CLASS.DAT", game),
                                       str(class_source))
        run("-m", "langrisser.l12_validate_composites",
            "--lang", args.lang, "--game", game, "--release", release.code,
            "--exe", src_exe if args.skip_ui else out_exe,
            "--scen", out_scen, "--font-dat", font_dat,
            "--assignments", build_assignments,
            "--translation-root", roots[game],
            "--report", build / f"composites.{game}.{lang.suffix}.json")

        # The disc launcher is shared by both games but samples its menu
        # texture from L2's IMG.DAT.  Apply it only after every ordinary L2
        # bitmap/font edit, so there is one final archive to inject.
        if (launcher_layout and game == str(launcher_layout["source_game"])
                and not args.skip_img and not args.skip_ui
                and lang.title_credits.is_file()):
            from langrisser import iso_mode2

            launcher_media = str(launcher_layout["media_path"])
            launcher_source = build / f"{Path(launcher_media).name}.source"
            with open(orig_bin, "rb") as fh:
                iso_mode2.extract_file(fh, launcher_media, str(launcher_source))
            launcher_out = build / f"{Path(launcher_media).name}.{lang.suffix}"
            title_img = build / f"IMG.{game}.{lang.suffix}.credits.DAT"
            run("-m", "langrisser.l12_title_credits",
                "--img-dat", out_ui,
                "--exe", launcher_source,
                "--layout", release.l12_exe_layout,
                "--credits-json", lang.title_credits,
                "--version", args.patch_version,
                "--out-img-dat", title_img,
                "--out-exe", launcher_out,
                "--out-preview", build / f"launcher_credits_{lang.suffix}.png")
            out_ui = title_img
            injections[launcher_media] = launcher_out
            source_launcher = launcher_source.read_bytes()
            launcher_manifest = {
                "media_path": launcher_media,
                "size_before": len(source_launcher),
                "size_after": launcher_out.stat().st_size,
                "changed_spans": changed_spans(
                    source_launcher, launcher_out.read_bytes()),
            }
        source_img = Path("work", game, "extracted", "IMG.DAT").read_bytes()
        source_exe = src_exe.read_bytes()
        manifest = {
            "game": game,
            "img": img_change_manifest(source_img, out_ui.read_bytes()),
            "exe": {
                "size_before": len(source_exe),
                "size_after": (len(source_exe) if args.skip_ui
                               else out_exe.stat().st_size),
                "changed_spans": ([] if args.skip_ui else
                                  changed_spans(source_exe,
                                                out_exe.read_bytes())),
            },
            "ui": ui_data,
        }
        if launcher_manifest is not None and game == str(launcher_layout["source_game"]):
            manifest["launcher"] = launcher_manifest
        (build / f"changes.{game}.{lang.suffix}.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        injections[release.media_path("IMG.DAT", game)] = out_ui
        if not args.skip_ui:
            injections[release.media_path("MAP.DAT", game)] = out_map
        if not args.skip_ui:
            injections[exe_path] = out_exe

    work_bin = Path(args.work_bin) if args.work_bin else build / f"{release.code}.{lang.suffix}.bin"
    written = writer_for(release).write(orig_bin, work_bin, injections)

    out_ppf = Path(args.out_ppf) if args.out_ppf else Path(
        "patches", f"langrisser_1_2_{lang.suffix}.ppf")
    out_ppf.parent.mkdir(parents=True, exist_ok=True)
    # The patch covers the whole disc, so it is described by the release
    # rather than by whichever game's pack supplied the fonts.
    description = f"{release.label} {lang.label} script+font"
    records = write_ppf3(orig_bin.read_bytes(), written.read_bytes(), out_ppf,
                         description)
    print(f"ppf_records={records} out={out_ppf}")


if __name__ == "__main__":
    main()
