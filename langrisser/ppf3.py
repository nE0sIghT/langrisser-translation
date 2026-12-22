#!/usr/bin/env python3
import argparse
import mmap
from pathlib import Path

# PPF3.0 image validation ("blockcheck"): tools read 1024 bytes from the image
# being patched at this offset (imagetype BIN) and compare them to the block
# stored in the patch header, refusing to patch a mismatched image.
BLOCKCHECK_OFFSET = 0x9320
BLOCKCHECK_SIZE = 1024
COMPARE_BLOCK_SIZE = 1 << 20


def write_ppf3(
    original: bytes,
    modified: bytes,
    out_path: Path,
    description: str,
    blockcheck: bool = True,
) -> int:
    if len(original) != len(modified):
        raise ValueError("PPF3 requires images of the same size.")

    # Only embed the validation block when the image is large enough to contain
    # it; otherwise emit a valid PPF3.0 patch without blockcheck.
    use_blockcheck = blockcheck and len(original) >= BLOCKCHECK_OFFSET + BLOCKCHECK_SIZE

    desc = description.encode("ascii", errors="replace")[:50].ljust(50, b"\x00")
    out = bytearray()
    out += b"PPF30"          # format id
    out += b"\x02"           # encoding method: 2 = PPF3.0
    out += desc              # 50-byte description
    out += b"\x00"           # image type: 0 = BIN
    out += b"\x01" if use_blockcheck else b"\x00"  # block check enabled/disabled
    out += b"\x00"           # undo data disabled
    out += b"\x00"           # dummy
    if use_blockcheck:       # 1024-byte image validation block
        out += original[BLOCKCHECK_OFFSET:BLOCKCHECK_OFFSET + BLOCKCHECK_SIZE]

    original_view = memoryview(original)
    modified_view = memoryview(modified)
    i = 0
    records = 0
    n = len(original)
    while i < n:
        # Disc patches are sparse. Comparing a whole aligned block in C avoids
        # hundreds of millions of Python byte lookups in unchanged sectors;
        # changed blocks still use the exact bytewise record rules below.
        if i % COMPARE_BLOCK_SIZE == 0:
            end = min(i + COMPARE_BLOCK_SIZE, n)
            if original_view[i:end] == modified_view[i:end]:
                i = end
                continue
        if original[i] == modified[i]:
            i += 1
            continue
        start = i
        while i < n and original[i] != modified[i] and (i - start) < 255:
            i += 1
        chunk = modified[start:i]
        out += start.to_bytes(8, "little")
        out += bytes([len(chunk)])
        out += chunk
        records += 1

    out_path.write_bytes(out)
    return records


def verify_ppf3(original: Path, patch: Path, expected: Path) -> None:
    """Replay our BIN/blockcheck/no-undo PPF3 output without touching the disc."""
    data = patch.read_bytes()
    if data[:6] != b"PPF30\x02" or data[56:60] != b"\x00\x01\x00\x00":
        raise ValueError("unexpected PPF3 header")
    with original.open("rb") as src, expected.open("rb") as dst, \
            mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_COPY) as image:
        pos = 60 + BLOCKCHECK_SIZE
        if data[60:pos] != image[BLOCKCHECK_OFFSET:BLOCKCHECK_OFFSET + BLOCKCHECK_SIZE]:
            raise ValueError("PPF3 blockcheck mismatch")
        while pos < len(data):
            if pos + 9 > len(data):
                raise ValueError("truncated PPF3 record")
            offset = int.from_bytes(data[pos:pos + 8], "little")
            size = data[pos + 8]
            pos += 9
            if not size or offset + size > len(image) or pos + size > len(data):
                raise ValueError(f"invalid PPF3 record at {pos - 9}")
            image[offset:offset + size] = data[pos:pos + size]
            pos += size
        if len(image) != expected.stat().st_size:
            raise ValueError("patched track length mismatch")
        for start in range(0, len(image), COMPARE_BLOCK_SIZE):
            if image[start:start + COMPARE_BLOCK_SIZE] != dst.read(COMPARE_BLOCK_SIZE):
                raise ValueError(f"patched track differs in block at {start:#x}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a PPF3 patch from two BIN images.")
    parser.add_argument("original", help="Original BIN")
    parser.add_argument("modified", help="Modified BIN")
    parser.add_argument("output", help="Output PPF path")
    parser.add_argument(
        "--description",
        default="Langrisser V patch",
        help="ASCII description (max 50 chars)",
    )
    parser.add_argument(
        "--no-blockcheck",
        action="store_true",
        help="Disable the PPF3.0 image validation block",
    )
    args = parser.parse_args()

    original = Path(args.original).read_bytes()
    modified = Path(args.modified).read_bytes()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    records = write_ppf3(
        original, modified, out_path, args.description,
        blockcheck=not args.no_blockcheck,
    )
    print(f"wrote {out_path} ({records} records)")


if __name__ == "__main__":
    main()
