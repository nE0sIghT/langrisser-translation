#!/usr/bin/env python3
"""Decode and rebuild the fixed-size L1/L2 window-template MAP.DAT.

MAP.DAT is an offset table followed by independently compressed tilemaps.  A
tile-font character occupies a 2x2 block of 8x8 tiles; this module exposes the
text runs without coupling the container codec to a particular language pack.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from langrisser import imgdat


TILE_BASE = 0x100
TILES_PER_CHARACTER = 4
ALIGNMENT = 4


@dataclass(frozen=True)
class MapString:
    entry: int
    x: int
    y: int
    codes: tuple[int, ...]


def split_map(data: bytes) -> tuple[int, list[bytes]]:
    """Return the directory size and compressed payloads in entry order."""
    if len(data) < 8:
        raise ValueError("MAP.DAT is too short")
    table_size = struct.unpack_from("<I", data)[0]
    if table_size < 8 or table_size % 4 or table_size > len(data):
        raise ValueError(f"invalid MAP.DAT table size {table_size:#x}")
    offsets = list(struct.unpack_from(f"<{table_size // 4}I", data))
    if offsets[0] != table_size or offsets[-1] > len(data):
        raise ValueError("invalid MAP.DAT offsets")
    if any(a > b for a, b in zip(offsets, offsets[1:])):
        raise ValueError("MAP.DAT offsets are not monotonic")
    return table_size, [data[a:b] for a, b in zip(offsets, offsets[1:])]


def decode_tilemap(payload: bytes) -> tuple[int, int, list[int]]:
    raw = imgdat.lz_decompress(payload)
    if len(raw) < 2:
        raise ValueError("MAP.DAT tilemap has no dimensions")
    width, height = raw[:2]
    expected = 2 + width * height * 2
    if len(raw) != expected:
        raise ValueError(
            f"MAP.DAT tilemap is {len(raw)} bytes, dimensions require {expected}")
    return width, height, list(struct.unpack_from(f"<{width * height}H", raw, 2))


def encode_tilemap(width: int, height: int, tiles: list[int]) -> bytes:
    if len(tiles) != width * height:
        raise ValueError("tile count does not match MAP.DAT dimensions")
    raw = bytes((width, height)) + struct.pack(f"<{len(tiles)}H", *tiles)
    return imgdat.lz_compress(raw)


def character_at(tiles: list[int], width: int, height: int,
                 x: int, y: int, limit: int) -> int | None:
    """Decode one 2x2 tile block at any origin, rejecting decorative groups."""
    if x < 0 or y < 0 or x + 1 >= width or y + 1 >= height:
        return None
    first = tiles[y * width + x]
    delta = first - TILE_BASE
    if delta < 0 or delta % TILES_PER_CHARACTER:
        return None
    code = delta // TILES_PER_CHARACTER
    if code > limit:
        return None
    expected = (first, first + 1, first + 2, first + 3)
    actual = (tiles[y * width + x], tiles[y * width + x + 1],
              tiles[(y + 1) * width + x], tiles[(y + 1) * width + x + 1])
    return code if actual == expected else None


def harvest(data: bytes, limit: int, min_length: int = 2) -> list[MapString]:
    """Find contiguous tile-font strings in all MAP.DAT templates."""
    _, payloads = split_map(data)
    found: list[MapString] = []
    for entry, payload in enumerate(payloads):
        if not payload:
            continue
        width, height, tiles = decode_tilemap(payload)
        cells: dict[tuple[int, int], int] = {}
        occupied: set[tuple[int, int]] = set()
        for y in range(height - 1):
            for x in range(width - 1):
                code = character_at(tiles, width, height, x, y, limit)
                if code is None:
                    continue
                footprint = {(x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)}
                if occupied & footprint:
                    raise ValueError(f"overlapping MAP characters in entry {entry} at {x},{y}")
                occupied.update(footprint)
                cells[x, y] = code
        for x, y in cells:
            if (x - 2, y) in cells:
                continue
            run: list[int] = []
            cursor = x
            while (cursor, y) in cells:
                run.append(cells[cursor, y])
                cursor += 2
            if len(run) >= min_length:
                found.append(MapString(entry, x, y, tuple(run)))
    return found


def replace_strings(data: bytes, replacements: dict[MapString, tuple[int, ...]]) -> bytes:
    """Replace harvested strings and rebuild the archive without growing it."""
    table_size, payloads = split_map(data)
    by_entry: dict[int, list[tuple[MapString, tuple[int, ...]]]] = {}
    for source, codes in replacements.items():
        if len(codes) != len(source.codes):
            raise ValueError("MAP.DAT replacement changes the cell count")
        by_entry.setdefault(source.entry, []).append((source, codes))

    for entry, rows in by_entry.items():
        width, height, tiles = decode_tilemap(payloads[entry])
        for source, codes in rows:
            for cell, code in enumerate(codes):
                x, y = source.x + cell * 2, source.y
                tile = TILE_BASE + code * TILES_PER_CHARACTER
                tiles[y * width + x] = tile
                tiles[y * width + x + 1] = tile + 1
                tiles[(y + 1) * width + x] = tile + 2
                tiles[(y + 1) * width + x + 1] = tile + 3
        payloads[entry] = encode_tilemap(width, height, tiles)

    out = bytearray(table_size)
    offsets: list[int] = []
    for payload in payloads:
        offsets.append(len(out))
        out += payload
        out += bytes((-len(out)) % ALIGNMENT)
    offsets.append(len(out))
    if len(offsets) * 4 != table_size:
        raise ValueError("MAP.DAT directory cardinality changed")
    if len(out) > len(data):
        raise ValueError(f"rebuilt MAP.DAT grows from {len(data)} to {len(out)} bytes")
    struct.pack_into(f"<{len(offsets)}I", out, 0, *offsets)
    out += bytes(len(data) - len(out))
    return bytes(out)
