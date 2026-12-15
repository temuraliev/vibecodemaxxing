"""Read local PNGs, compare actual RGBA pixels and manage project-approved references."""

import argparse
import ctypes as c
import ctypes.util
import hashlib
import io
import json
import re
import struct
import zlib
from pathlib import Path

BASE = Path("docs/ui-baselines")


class PngImage(c.Structure):
    """libpng 1.6 simplified read API (png_image)."""

    _fields_ = [
        ("opaque", c.c_void_p),
        ("version", c.c_uint32),
        ("width", c.c_uint32),
        ("height", c.c_uint32),
        ("format", c.c_uint32),
        ("flags", c.c_uint32),
        ("colormap_entries", c.c_uint32),
        ("warning_or_error", c.c_uint32),
        ("message", c.c_char * 64),
    ]


def decode(raw, size):
    library = ctypes.util.find_library("png16")
    if not library:
        try:
            from PIL import Image
        except ImportError as exc:
            raise ValueError("Install libpng16 or Pillow for visual comparisons") from exc
        with Image.open(io.BytesIO(raw)) as image:
            return image.convert("RGBA").tobytes()
    png = c.CDLL(library)
    image = PngImage(version=1)
    ptr = c.byref(image)
    try:
        if not png.png_image_begin_read_from_memory(ptr, raw, c.c_size_t(len(raw))):
            raise ValueError("Invalid PNG header")
        if (image.width, image.height) != size:
            raise ValueError("Inconsistent PNG dimensions")
        image.format = 3  # PNG_FORMAT_RGBA, eight bits per channel
        out = c.create_string_buffer(image.width * image.height * 4)
        if not png.png_image_finish_read(ptr, None, out, 0, None):
            raise ValueError("Invalid PNG data")
        return out.raw
    finally:
        png.png_image_free(ptr)


def check_chunks(raw):
    """Some decoders stop after the pixels, before reading IEND and its checksum."""
    data = memoryview(raw)
    offset = 8
    while offset + 12 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        if end + 4 > len(data):
            raise ValueError("Truncated PNG chunk")
        if zlib.crc32(data[offset + 4 : end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("Invalid PNG checksum")
        offset = end + 4
        if tag == b"IEND":
            if length or offset != len(data):
                raise ValueError("Invalid PNG ending")
            return
    raise ValueError("Missing PNG ending")


def read_png(path):
    if not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError(f"Missing or oversized PNG: {path}")
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xd8\xff"):
        raise ValueError(f"{path} contains JPEG. Capture a lossless PNG at the same viewport.")
    if not raw.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") or len(raw) < 33:
        raise ValueError(f"Expected a PNG: {path}")
    size = struct.unpack_from(">II", raw, 16)
    if not all(size) or size[0] * size[1] > 24_000_000:
        raise ValueError("Invalid or oversized viewport")
    check_chunks(raw)
    return raw, size, decode(raw, size)


def compare(expected, actual):
    _, size, before = expected
    _, new_size, after = actual
    result = {"expected": size, "actual": new_size, "match": False}
    if size != new_size:
        return {**result, "reason": "size mismatch"}
    width, height = size
    left, top, right, bottom = width, height, 0, 0
    count = 0
    if before != after:
        pixels = zip(memoryview(before).cast("I"), memoryview(after).cast("I"))
        for index, (old, new) in enumerate(pixels):
            if old != new:
                row, col = divmod(index, width)
                left, top = min(left, col), min(top, row)
                right, bottom = max(right, col), max(bottom, row)
                count += 1
    return {
        **result,
        "match": not count,
        "changed_pixels": count,
        "bounds": [left, top, right, bottom] if count else None,
    }


def directory(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", name):
        raise ValueError("Use a screen, state and viewport slug")
    path = BASE / name
    if path.resolve() != Path.cwd() / path:
        raise ValueError("Baseline directory must be local")
    return path


def reference(name):
    path = directory(name)
    metadata = path / "reference.json"
    screen = path / "screen.png"
    if metadata.is_symlink() or screen.is_symlink():
        raise ValueError("Expected regular files")
    meta = json.loads(metadata.read_text(encoding="utf-8"))
    data = read_png(screen)
    if not isinstance(meta, dict) or meta.get("sha256") != hashlib.sha256(data[0]).hexdigest():
        raise ValueError(f"Reference changed since approval: {name}")
    return meta, data


def run(args):
    if args.action == "inspect":
        raw, size, _ = read_png(args.screen)
        return {"sha256": hashlib.sha256(raw).hexdigest(), "size": size}
    if args.action in {"list", "suite"}:
        names = [p.name for p in sorted(BASE.iterdir()) if p.is_dir()] if BASE.exists() else []
        if args.action == "list":
            return {name: reference(name)[0] for name in names}
        missing = set(args.require) - set(names)
        if missing:
            raise ValueError("Missing required UI baselines: " + ", ".join(sorted(missing)))
        if not names:
            raise ValueError("No approved references")
        results = {
            name: compare(reference(name)[1], read_png(args.folder / f"{name}.png"))
            for name in names
        }
        return {"match": all(item["match"] for item in results.values()), "screens": results}
    if args.action == "approve":
        if not args.owner_approved or not args.keep.strip() or not args.avoid.strip():
            raise ValueError("Record an explicit owner decision and design preferences first")
        path = directory(args.name)
        raw, size, _ = read_png(args.screen)
        meta = {
            "keep": args.keep,
            "avoid": args.avoid,
            "size": size,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        path.mkdir(parents=True, exist_ok=False)
        (path / "screen.png").write_bytes(raw)
        (path / "reference.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return meta
    expected = reference(args.name)[1] if args.action == "compare" else read_png(args.old)
    return compare(expected, read_png(args.screen))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("screen", type=Path)
    suite = commands.add_parser("suite")
    suite.add_argument("folder", type=Path)
    suite.add_argument(
        "--require",
        action="append",
        default=[],
        help="Baseline present before other verification commands ran",
    )
    approve = commands.add_parser("approve")
    approve.add_argument("name")
    approve.add_argument("screen", type=Path)
    approve.add_argument("--keep", required=True)
    approve.add_argument("--avoid", required=True)
    approve.add_argument("--owner-approved", action="store_true")
    check = commands.add_parser("compare")
    check.add_argument("name")
    check.add_argument("screen", type=Path)
    diff = commands.add_parser("diff")
    diff.add_argument("old", type=Path)
    diff.add_argument("screen", type=Path)
    args = parser.parse_args()
    try:
        output = run(args)
    except (OSError, ValueError, AttributeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(output, ensure_ascii=False))
    return int(output.get("match") is False)


if __name__ == "__main__":
    raise SystemExit(main())
