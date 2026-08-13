#!/usr/bin/env python3
"""Add translated credits and the project QR to the L1/L2 launcher.

The launcher already draws sprites from one L2 ``IMG.DAT`` asset.  The credit
overlay extends that asset into verified unused texture space and stores the
release-specific packet edits in data.  Text is laid out once on a 240-pixel
surface and only then split between two sprites, so the glyphs are not scaled
to fit either 120-pixel texture strip.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from PIL import Image
from PIL import ImageDraw, ImageFont

from langrisser import imgdat


def _number(value: object) -> int:
    return int(str(value), 0)


def _pair(values: object, name: str) -> tuple[int, int]:
    if not isinstance(values, list) or len(values) != 2:
        raise ValueError(f"launcher credits {name} must be a two-element array")
    return _number(values[0]), _number(values[1])


def _layout(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    value = data.get("launcher_credits")
    if not isinstance(value, dict):
        raise ValueError(f"{path}: missing launcher_credits object")
    return value


def _resize_bitmap(expanded: bytes, width: int, height: int) -> Image.Image:
    decoded = imgdat.lz_bitmap(expanded)
    if decoded is None:
        raise ValueError("launcher credit asset is not a 4bpp bitmap")
    old_width, old_height, old_pixels, palette = decoded
    source = imgdat.lz_bitmap_image(expanded)
    if source is None:
        raise ValueError("failed to decode launcher credit asset")
    out = Image.new("P", (width, height), 0)
    out.putpalette(source.getpalette())
    out.paste(source, (0, 0))
    if old_width > width or old_height > height:
        raise ValueError(
            f"launcher credit canvas {width}x{height} cannot hold "
            f"the original {old_width}x{old_height} asset"
        )
    if len(old_pixels) != old_width * old_height // 2 or palette is None:
        raise ValueError("launcher credit asset layout changed")
    return out


def _expanded_bitmap(expanded: bytes, image: Image.Image) -> bytes:
    decoded = imgdat.lz_bitmap(expanded)
    assert decoded is not None
    old_pixels = decoded[2]
    header_size = len(expanded) - len(old_pixels)
    header = bytearray(expanded[:header_size])
    if image.width % 8 or image.height % 8:
        raise ValueError("launcher credit canvas dimensions must be multiples of eight")
    struct.pack_into("<2H", header, header_size - 4,
                     image.width // 8, image.height // 8)
    return bytes(header) + imgdat.lz_bitmap_pixels(image, image.width, image.height)


def _patch_palette(expanded: bytes, replacements: object) -> bytes:
    if not replacements:
        return expanded
    if not isinstance(replacements, dict):
        raise ValueError("launcher credits palette_words must be an object")
    if struct.unpack_from("<H", expanded, 0)[0] != imgdat.LZ_CLUT_KIND:
        raise ValueError("launcher palette replacement requires a kind-1 bitmap")
    out = bytearray(expanded)
    for raw_index, raw_word in replacements.items():
        index = _number(raw_index)
        if not 0 <= index < imgdat.LZ_CLUT_ENTRIES:
            raise ValueError(f"launcher palette index is out of range: {index}")
        struct.pack_into("<H", out, 4 + index * 2, _number(raw_word))
    return bytes(out)


def _bitmap_text_mask(text: str, font_path: str, font_size: int) -> Image.Image:
    """Render a native bitmap-font strike without resampling or antialiasing."""
    font = ImageFont.truetype(font_path, font_size)
    bbox = font.getbbox(text)
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    if width <= 0 or height <= 0:
        raise ValueError(f"empty bitmap text mask for {text!r}")
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    draw.fontmode = "1"
    draw.text((-bbox[0], -bbox[1]), text, font=font, fill=255)
    return mask


def _draw_overlay(
    canvas: Image.Image,
    original: Image.Image,
    overlay_layout: dict[str, object],
    lines: list[str],
    font_path: str | None,
) -> None:
    source_xy = _pair(overlay_layout["source"], "overlay.source")
    overlay_size = _pair(overlay_layout["size"], "overlay.size")

    overlay = Image.new("P", overlay_size, 0)
    overlay.putpalette(original.getpalette())
    preserve = overlay_layout.get("preserve", [])
    if not isinstance(preserve, list):
        raise ValueError("launcher credits overlay.preserve must be an array")
    for item in preserve:
        if not isinstance(item, dict):
            raise ValueError("launcher credits preserve entry must be an object")
        preserve_source = _pair(item["source"], "preserve.source")
        preserve_size = _pair(item["size"], "preserve.size")
        preserve_target = _pair(item["target"], "preserve.target")
        box = (*preserve_source,
               preserve_source[0] + preserve_size[0],
               preserve_source[1] + preserve_size[1])
        fragment = original.crop(box)
        remap = item.get("remap")
        if remap:
            if not isinstance(remap, dict):
                raise ValueError("launcher credits preserve.remap must be an object")
            table = list(range(256))
            for source, target in remap.items():
                table[_number(source)] = _number(target)
            fragment = fragment.point(table)
        overlay.paste(fragment, preserve_target)

    text = overlay_layout.get("text")
    if text is not None:
        if not isinstance(text, dict):
            raise ValueError("launcher credits text must be an object")
        line_y = text.get("line_y")
        if not isinstance(line_y, list) or len(line_y) != len(lines):
            raise ValueError(
                f"launcher credits layout has {len(line_y or [])} text rows "
                f"for {len(lines)} configured lines"
            )
        font = imgdat.resolve_title_font(
            str(text.get("font")) if text.get("font") else font_path)
        font_size = _number(text["font_size"])
        stroke_width = float(text.get("stroke_width", 0.0))
        threshold = _number(text.get("threshold", 80))
        ink = _number(text.get("ink", 1))
        align = str(text.get("align", "center"))
        if align not in {"center", "left", "right"}:
            raise ValueError("launcher credits text.align must be center, left or right")
        padding = _number(text.get("padding", 0))
        alpha_steps = text.get("alpha_steps")
        alpha_table: list[int] | None = None
        if alpha_steps is not None:
            if not isinstance(alpha_steps, list) or not alpha_steps:
                raise ValueError("launcher credits text.alpha_steps must be an array")
            parsed_steps = []
            for step in alpha_steps:
                if not isinstance(step, list) or len(step) != 2:
                    raise ValueError(
                        "launcher credits alpha step must be [minimum, index]")
                parsed_steps.append((_number(step[0]), _number(step[1])))
            if parsed_steps != sorted(parsed_steps):
                raise ValueError("launcher credits alpha steps must be ascending")
            alpha_table = [0] * 256
            for alpha in range(256):
                for minimum, index in parsed_steps:
                    if alpha >= minimum:
                        alpha_table[alpha] = index
        gradient_bases = text.get("gradient_bases")
        gradient: list[int] | None = None
        if gradient_bases is not None:
            if not isinstance(gradient_bases, list) or len(gradient_bases) < 3:
                raise ValueError(
                    "launcher credits gradient_bases must have at least three entries")
            gradient = [_number(value) for value in gradient_bases]
        gradient_bbox_threshold = _number(
            text.get("gradient_bbox_threshold", threshold))
        gradient_edge_max = _number(text.get("gradient_edge_max", 5))
        virtual_size = text.get("virtual_size")
        text_image = overlay
        if virtual_size is not None:
            text_image = Image.new("P", _pair(virtual_size, "text.virtual_size"), 0)
            text_image.putpalette(original.getpalette())
        pixels = text_image.load()
        for line, y_value in zip(lines, line_y):
            if text.get("bitmap_font", False):
                if stroke_width:
                    raise ValueError("bitmap launcher font does not support stroke")
                mask = _bitmap_text_mask(line, font, font_size)
            else:
                mask = imgdat.title_text_mask(line, font, font_size, stroke_width)
            raster_height = text.get("raster_height")
            if raster_height is not None:
                mask = mask.resize(
                    (mask.width, _number(raster_height)),
                    Image.Resampling.LANCZOS,
                )
            horizontal_scale = float(text.get("horizontal_scale", 1.0))
            if horizontal_scale <= 0:
                raise ValueError("launcher credits horizontal_scale must be positive")
            if horizontal_scale != 1.0:
                mask = mask.resize(
                    (max(1, round(mask.width * horizontal_scale)), mask.height),
                    Image.Resampling.LANCZOS,
                )
            display_height = text.get("display_height")
            if display_height is not None:
                mask = mask.resize(
                    (mask.width, _number(display_height)),
                    Image.Resampling.NEAREST,
                )
            max_width = _number(text.get("max_width", text_image.width))
            if mask.width > max_width and text.get("fit_width", False):
                mask = mask.resize((max_width, mask.height), Image.Resampling.LANCZOS)
            if mask.width > max_width or max_width > text_image.width:
                raise ValueError(
                    f"launcher credit line is {mask.width}px wide, "
                    f"limit is {max_width}px in a {text_image.width}px surface: {line!r}"
                )
            if align == "left":
                x0 = padding
            elif align == "right":
                x0 = text_image.width - padding - mask.width
            else:
                x0 = (text_image.width - mask.width) // 2
            y0 = _number(y_value)
            if x0 < 0 or y0 < 0 or y0 + mask.height > text_image.height:
                raise ValueError(
                    f"launcher credit line is outside the overlay: {line!r}")
            mask_pixels = mask.load()
            gradient_bbox = None
            if gradient is not None:
                gradient_bbox = mask.point(
                    lambda value: 255 if value >= gradient_bbox_threshold else 0
                ).getbbox()
                if gradient_bbox is None:
                    continue
            shadow = text.get("shadow")
            if shadow is not None:
                if not isinstance(shadow, dict):
                    raise ValueError("launcher credits text.shadow must be an object")
                shadow_index = _number(shadow["index"])
                dx = _number(shadow.get("dx", 1))
                dy = _number(shadow.get("dy", 0))
                shadow_threshold = _number(shadow.get("threshold", 48))
                for y in range(mask.height):
                    for x in range(mask.width):
                        xx, yy = x0 + x + dx, y0 + y + dy
                        if (mask_pixels[x, y] >= shadow_threshold
                                and 0 <= xx < text_image.width
                                and 0 <= yy < text_image.height):
                            pixels[xx, yy] = shadow_index
            for y in range(mask.height):
                for x in range(mask.width):
                    alpha = mask_pixels[x, y]
                    if gradient is not None:
                        if alpha < threshold:
                            continue
                        assert gradient_bbox is not None
                        ink_top, ink_bottom = gradient_bbox[1], gradient_bbox[3]
                        band = max(0, min(
                            len(gradient) - 1,
                            (y - ink_top) * len(gradient)
                            // max(1, ink_bottom - ink_top),
                        ))
                        edge = 0 if alpha >= 208 else 1 if alpha >= 128 else 2
                        pixels[x0 + x, y0 + y] = min(
                            gradient_edge_max, gradient[band] + edge)
                    elif alpha_table is not None:
                        if alpha_table[alpha]:
                            pixels[x0 + x, y0 + y] = alpha_table[alpha]
                    elif alpha >= threshold:
                        pixels[x0 + x, y0 + y] = ink
        if virtual_size is not None:
            raw_slice = text.get("slice")
            if not isinstance(raw_slice, list) or len(raw_slice) != 4:
                raise ValueError("launcher credits virtual text needs a four-value slice")
            crop = tuple(_number(value) for value in raw_slice)
            target = _pair(text.get("target", [0, 0]), "text.target")
            overlay.paste(text_image.crop(crop), target)

    qr = overlay_layout.get("qr")
    if qr is not None:
        if not isinstance(qr, dict):
            raise ValueError("launcher credits qr must be an object")
        pixels = overlay.load()
        qr_xy = _pair(qr["position"], "qr.position")
        matrix = imgdat.qr_matrix_for_url(
            str(qr.get("url") or imgdat.TITLE_QR_URL))
        light = _number(qr.get("light", 1))
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                xx, yy = qr_xy[0] + x, qr_xy[1] + y
                if not (0 <= xx < overlay.width and 0 <= yy < overlay.height):
                    raise ValueError("launcher QR does not fit the overlay")
                pixels[xx, yy] = 0 if dark else light

    canvas.paste(overlay, source_xy)


def patch_launcher(
    img_data: bytes,
    exe_data: bytes,
    layout: dict[str, object],
    lines: list[str],
    font_path: str | None = None,
) -> tuple[bytes, bytes, Image.Image]:
    asset_index = _number(layout["asset_index"])
    _, packed = imgdat.get_asset(img_data, asset_index)
    expanded = imgdat.lz_decompress(packed)
    expected_hash = str(layout["expanded_sha256"])
    actual_hash = hashlib.sha256(expanded).hexdigest()
    if actual_hash != expected_hash:
        raise ValueError(
            f"launcher asset {asset_index} expanded SHA-256 changed: "
            f"{actual_hash} != {expected_hash}"
        )
    original_size = _pair(layout["original_size"], "original_size")
    decoded = imgdat.lz_bitmap(expanded)
    if decoded is None or decoded[:2] != original_size:
        got = None if decoded is None else decoded[:2]
        raise ValueError(f"launcher asset dimensions changed: {got} != {original_size}")

    expanded = _patch_palette(expanded, layout.get("palette_words"))
    original = imgdat.lz_bitmap_image(expanded)
    assert original is not None
    canvas_size = _pair(layout["canvas_size"], "canvas_size")
    canvas = _resize_bitmap(expanded, *canvas_size)
    overlays = layout.get("overlays")
    if not isinstance(overlays, list) or not overlays:
        raise ValueError("launcher credits overlays must be a non-empty array")
    for overlay in overlays:
        if not isinstance(overlay, dict):
            raise ValueError("launcher credits overlay must be an object")
        _draw_overlay(canvas, original, overlay, lines, font_path)
    replacement = imgdat.lz_compress(_expanded_bitmap(expanded, canvas))
    rebuilt = imgdat.rebuild_img_within(img_data, {asset_index: replacement}, len(img_data))
    if len(rebuilt) > len(img_data):
        raise ValueError(
            f"launcher credits grow IMG.DAT: {len(img_data)} -> {len(rebuilt)}"
        )

    patched_exe = bytearray(exe_data)
    packets = layout.get("sprite_packets", [])
    if not isinstance(packets, list):
        raise ValueError("launcher credits sprite_packets must be an array")
    for packet in packets:
        if not isinstance(packet, dict):
            raise ValueError("launcher credits sprite packet must be an object")
        offset = _number(packet["offset"])
        before = bytes.fromhex(str(packet["before_hex"]))
        if exe_data[offset:offset + len(before)] != before:
            raise ValueError(
                f"launcher sprite packet at 0x{offset:X} no longer matches "
                "the release layout"
            )
        screen_xy = _pair(packet["screen"], "sprite_packet.screen")
        uv = _pair(packet["uv"], "sprite_packet.uv")
        size = _pair(packet["size"], "sprite_packet.size")
        after = bytearray(before)
        struct.pack_into("<2h", after, 8, *screen_xy)
        struct.pack_into("<2B", after, 12, *uv)
        struct.pack_into("<2H", after, 16, *size)
        patched_exe[offset:offset + len(after)] = after

    exe_patches = layout.get("exe_patches", [])
    if not isinstance(exe_patches, list) or not (packets or exe_patches):
        raise ValueError(
            "launcher credits needs at least one sprite packet or EXE patch")
    for patch in exe_patches:
        if not isinstance(patch, dict):
            raise ValueError("launcher credits EXE patch must be an object")
        offset = _number(patch["offset"])
        before = bytes.fromhex(str(patch["before_hex"]))
        after = bytes.fromhex(str(patch["after_hex"]))
        if len(before) != len(after):
            raise ValueError(f"launcher EXE patch at 0x{offset:X} changes size")
        if exe_data[offset:offset + len(before)] != before:
            raise ValueError(
                f"launcher EXE patch at 0x{offset:X} no longer matches "
                "the release layout")
        patched_exe[offset:offset + len(after)] = after

    return rebuilt, bytes(patched_exe), canvas


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--img-dat", required=True)
    ap.add_argument("--exe", required=True)
    ap.add_argument("--layout", required=True)
    ap.add_argument("--credits-json", required=True)
    ap.add_argument("--version", default="dev")
    ap.add_argument("--font", default=None)
    ap.add_argument("--out-img-dat", required=True)
    ap.add_argument("--out-exe", required=True)
    ap.add_argument("--out-preview", default=None)
    args = ap.parse_args()

    layout = _layout(Path(args.layout))
    text_rows = max(
        (len(overlay.get("text", {}).get("line_y", []))
         for overlay in layout.get("overlays", [])
         if isinstance(overlay, dict) and isinstance(overlay.get("text"), dict)),
        default=0,
    )
    lines = imgdat.load_title_credit_lines(
        args.credits_json, args.version, imgdat.git_short_hash(),
        max_lines=text_rows or 1)
    out_img, out_exe, preview = patch_launcher(
        Path(args.img_dat).read_bytes(), Path(args.exe).read_bytes(),
        layout, lines, args.font)
    Path(args.out_img_dat).write_bytes(out_img)
    Path(args.out_exe).write_bytes(out_exe)
    if args.out_preview:
        path = Path(args.out_preview)
        path.parent.mkdir(parents=True, exist_ok=True)
        preview.save(path)
    print(
        f"launcher credits: {layout['asset_index']} -> "
        f"{args.out_img_dat}; sprite -> {args.out_exe}"
    )


if __name__ == "__main__":
    main()
