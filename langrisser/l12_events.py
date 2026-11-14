"""Inventory original L1/L2 event programs without guessing command boundaries.

This is a structural analysis, not an emulator or a reachability proof. Both
arms of conditions and call continuations are explored. Stateful successors
that are not modelled are reported explicitly, never treated as ordinary
fallthroughs. Nothing in the build is modified by this tool.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from langrisser.game import add_game_args, game_from_args
from langrisser.imgdat import lz_decompress
from langrisser.l12_scen import offset_table
from langrisser.release import add_release_args, release_from_args
from langrisser.scen import read_chunk_spans


def halfword(data: bytes, offset: int, *, signed: bool = False) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise ValueError(f"halfword outside event program at {offset:#x}")
    return struct.unpack_from("<h" if signed else "<H", data, offset)[0]


def event_roots(program: bytes) -> list[dict]:
    """Read the six header groups as their independently checked callers do."""
    if len(program) < 12:
        raise ValueError("event program has no six-offset header")
    headers = [halfword(program, index * 2, signed=True) for index in range(6)]
    roots = []
    for group, start in enumerate(headers[:5]):
        cursor = start
        while True:
            if not 12 <= cursor < len(program):
                raise ValueError(f"event group {group} outside program at {cursor:#x}")
            if program[cursor] == 0xFF:
                break
            if group in (0, 4):
                size, field = 6, 4
            elif group == 1:
                size, field = 8, 6
            elif group == 2:
                count = program[cursor + 1]
                size = 8 if count == 0xFF else count + 4
                field = size - 2
            else:
                size, field = 10, 8
            roots.append({"group": group, "entry": cursor,
                          "target": halfword(program, cursor + field, signed=True)})
            cursor += size
    roots.append({"group": 5, "entry": headers[5],
                  "target": halfword(program, headers[5], signed=True)})
    if any(not 12 <= root["target"] < len(program) for root in roots):
        raise ValueError("event script root is outside the program")
    return roots


def inventory_program(program: bytes, lengths: dict[int, int],
                      branches: dict[int, tuple[int, int]]) -> dict:
    roots = event_roots(program)
    pending = [root["target"] for root in roots]
    commands, owners, unresolved = {}, {}, []
    while pending:
        pc = pending.pop()
        if pc in commands:
            continue
        if not 12 <= pc < len(program):
            raise ValueError(f"event target outside program at {pc:#x}")
        opcode = program[pc]
        edges, note, lower_bound = [], None, False
        if opcode == 0xFF or opcode == 24:
            size = 1
        elif opcode in (15, 20, 21, 85):
            # These handlers do not assign a command length. Do not borrow
            # the last handler's length or assume the scheduler never returns.
            size = 2 if opcode == 20 else 1
            note, lower_bound = "stateful successor/length not established", True
        elif opcode in branches:
            size, field = branches[opcode]
            edges = [pc + size, halfword(program, pc + field)]
            if opcode == 44:
                note = "missing-actor path retains the operand pointer; not followed"
        elif opcode in (22, 23):
            size = 3
            edges = [halfword(program, pc + 1)]
            if opcode == 23:
                edges.append(pc + size)  # Superset: no return-stack simulation.
        elif opcode == 39:
            if pc + 2 >= len(program):
                raise ValueError("truncated variable event command")
            count = program[pc + 2]
            size = count + 5
            edges = [pc + size, halfword(program, pc + count + 3)]
        elif opcode == 67:
            size = 12
            edges = [pc + size, halfword(program, pc + 8), halfword(program, pc + 10)]
        elif opcode in lengths:
            size = lengths[opcode]
            edges = [pc + size]
        else:
            raise ValueError(f"unmodelled event opcode {opcode:#x} at {pc:#x}")
        if size < 1 or pc + size > len(program):
            raise ValueError(f"truncated event opcode {opcode:#x} at {pc:#x}")
        for position in range(pc, pc + size):
            if position in owners and owners[position] != pc:
                raise ValueError(f"overlapping event commands at {pc:#x} and {owners[position]:#x}")
            owners[position] = pc
        item = {"pc": pc, "opcode": opcode, "bytes": size, "edges": edges}
        if lower_bound:
            item["size_is_lower_bound"] = True
        if note:
            unresolved.append({"pc": pc, "opcode": opcode, "reason": note})
        if opcode in (2, 29):
            item["message_record_one_based"] = program[pc + 5]
        elif opcode == 67:
            item["choice_records_one_based"] = list(program[pc + 5:pc + 8])
        commands[pc] = item
        pending.extend(edges)
    return {"bytes": len(program), "sha256": hashlib.sha256(program).hexdigest(),
            "roots": roots, "commands": [commands[pc] for pc in sorted(commands)],
            "unresolved_successors": unresolved,
            "reachability_complete": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_game_args(parser, default="l1")
    add_release_args(parser, default="l1-2-ps1-jp")
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    game, release = game_from_args(args), release_from_args(args, platform="ps1")
    model = json.loads((release.root / "l12_events.json").read_text())
    spec = model["games"][game.code]
    source = Path("work") / game.code / "extracted"
    exe = (source / spec["executable"]).read_bytes()
    if hashlib.sha256(exe).hexdigest() != spec["sha256"]:
        raise ValueError("original executable differs from the event model's release fingerprint")
    lengths = {int(op): size for op, size in model["fixed_lengths"].items()}
    lengths.update({int(op): size for op, size in spec["length_overrides"].items()})
    branches = {int(op): tuple(fields) for op, fields in model["conditional_branches"].items()}
    scen = (source / "SCEN.DAT").read_bytes()
    programs = []
    for index, (start, end) in enumerate(read_chunk_spans(scen)):
        chunk = scen[start:end]
        sections = offset_table(chunk)
        if sections is None:
            continue
        if len(sections) < 2:
            raise ValueError(f"chunk {index}: no event section boundary")
        program = lz_decompress(chunk[sections[0]:sections[1]])
        try:
            result = inventory_program(program, lengths, branches)
        except (ValueError, IndexError) as exc:
            raise ValueError(f"chunk {index}: {exc}") from exc
        programs.append({"chunk": index, **result})
    report = {"game": game.code, "scope": model["scope"], "programs": programs}
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{game.code}: {len(programs)} event programs inventoried; "
          f"{sum(len(p['unresolved_successors']) for p in programs)} unresolved successors; "
          "not a reachability or layout-completeness proof")


if __name__ == "__main__":
    main()
