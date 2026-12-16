"""Independent accounting of DVD MPEG-2 program-stream packs."""
from collections import Counter
import hashlib

from .evidence import rows

SIZE = 2048
ZERO = bytes(SIZE)
PACK = b"\x00\x00\x01\xba"


def parse(block):
    """Return disjoint byte categories or reject the whole untrusted sector."""
    if len(block) != SIZE:
        return "partial_sector"
    if block == ZERO:
        return "zero_filled"
    if not block.startswith(PACK):
        return "missing_pack"
    if (block[4] & 0xc4 != 0x44 or not block[6] & 4 or not block[8] & 4
            or not block[9] & 1 or block[12] & 3 != 3):
        return "bad_pack_marker"
    pos = 14 + (block[13] & 7)
    if block[14:pos] != b"\xff" * (pos - 14):
        return "bad_stuffing"
    parts = {"headers": pos}
    while pos < SIZE:
        if pos + 6 > SIZE or block[pos:pos+3] != b"\x00\x00\x01":
            return "bad_packet_start"
        code = block[pos+3]
        end = pos + 6 + int.from_bytes(block[pos+4:pos+6], "big")
        if end > SIZE:
            return "bad_packet_length"
        length = end - pos
        if code in (0xbb, 0xbe, 0xbf):
            name = {0xbb: "headers", 0xbe: "padding", 0xbf: "navigation"}[code]
        elif code == 0xbd or 0xc0 <= code <= 0xef:
            if length < 9 or block[pos+6] & 0xc0 != 0x80:
                return "bad_pes_header"
            flags = block[pos+7] >> 6
            if flags == 1 or block[pos+8] < (0, 0, 5, 10)[flags]:
                return "bad_pes_timestamp"
            payload = pos + 9 + block[pos+8]
            if payload > end:
                return "bad_pes_length"
            for j in range(0 if not flags else flags-1):
                stamp = pos+9+5*j
                prefix = flags if not j else 1
                if (block[stamp] >> 4 != prefix or
                        any(not block[stamp+k] & 1 for k in (0,2,4))):
                    return "bad_pes_timestamp"
            name = hex(0x100 | code)
            if code == 0xbd:
                if payload == end:
                    return "bad_private_stream"
                sub = block[payload]
                name = hex(sub)
                if 0x20 <= sub <= 0x3f:
                    payload += 1
                elif 0x80 <= sub <= 0x8f or 0xa0 <= sub <= 0xa7:
                    payload += 4
                else:
                    name = "unknown"
                if payload > end:
                    return "bad_private_stream"
            parts["headers"] += payload - pos
            length = end - payload
        else:
            name = "unknown"
        parts[name] = parts.get(name, 0) + length
        pos = end
    if "navigation" in parts and (block[38:45] != b"\x00\x00\x01\xbf\x03\xd4\x00"
            or block[1024:1031] != b"\x00\x00\x01\xbf\x03\xfa\x01"
            or block[45:49] != block[1035:1039]):
        return "bad_nav"
    return parts


def inspect(path):
    sha = hashlib.sha256()
    totals = Counter()
    ranges = rows()
    current = None
    previous = None
    size = 0
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024**2), b""):
            sha.update(chunk)
            for p in range(0, len(chunk), SIZE):
                block = chunk[p:p+SIZE]
                sector = size // SIZE
                size += len(block)
                result = parse(block)
                if isinstance(result, str):
                    reason = result
                    totals["unparsed"] += len(block)
                else:
                    totals.update(result)
                    reason = "repeated_sector" if block == previous else (
                        "unknown_packet" if "unknown" in result else None)
                previous = block
                if reason:
                    if (current and current["kind"] == reason
                            and current["last_sector"] + 1 == sector):
                        current["last_sector"] = sector
                    else:
                        if current:
                            ranges.append(current)
                        current = dict(kind=reason, first_sector=sector, last_sector=sector)
    if current:
        ranges.append(current)
    return dict(path=str(path), size=size, sha256=sha.hexdigest(),
                bytes=dict(totals), ranges=ranges)


def reconcile(files, demux):
    raw = Counter()
    for file in files:
        raw.update(file["bytes"])
    payload = {k: v for k, v in raw.items() if k.startswith("0x")}
    differences = {k: payload.get(k, 0) - demux.get(k, 0)
                   for k in sorted(payload.keys() | demux.keys()) if payload.get(k, 0) != demux.get(k, 0)}
    return dict(payload_bytes=payload, demux_bytes=dict(demux), raw_minus_demux=differences,
                unparsed_bytes=raw["unparsed"], unknown_bytes=raw["unknown"],
                reconciled=not (differences or raw["unparsed"] or raw["unknown"]))
