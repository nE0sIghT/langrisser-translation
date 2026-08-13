"""Explicit cell layouts for L1/L2 records with fixed UI widths."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FixedCells:
    scope: str
    part: int
    records: tuple[int, ...]
    text: str
    cells: tuple[str, ...]


def load_fixed_cells(path: Path) -> list[FixedCells]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise SystemExit(f"{path}: fixed-cell layout must be a list")
    result: list[FixedCells] = []
    seen: set[tuple[str, int, int]] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SystemExit(f"{path}: entry {index} must be an object")
        scope = item.get("scope")
        part = item.get("part")
        records = item.get("records")
        text = item.get("text")
        cells = item.get("cells")
        if scope != "shared":
            raise SystemExit(f"{path}: entry {index} has unsupported scope {scope!r}")
        if not isinstance(part, int) or part < 0:
            raise SystemExit(f"{path}: entry {index} has invalid part")
        if (not isinstance(records, list) or not records
                or any(not isinstance(value, int) or value < 0
                       for value in records)):
            raise SystemExit(f"{path}: entry {index} has invalid records")
        if not isinstance(text, str) or not text:
            raise SystemExit(f"{path}: entry {index} has invalid text")
        if (not isinstance(cells, list) or not cells
                or any(not isinstance(cell, str) or not 1 <= len(cell) <= 3
                       for cell in cells)
                or "".join(cells) != text):
            raise SystemExit(
                f"{path}: entry {index} cells must reproduce text in 1-3 character units")
        for record in records:
            key = (scope, part, record)
            if key in seen:
                raise SystemExit(f"{path}: duplicate fixed-cell record {key}")
            seen.add(key)
        result.append(FixedCells(scope, part, tuple(records), text, tuple(cells)))
    return result
