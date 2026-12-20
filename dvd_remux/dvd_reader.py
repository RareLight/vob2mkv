"""Bounded DVD binary readers, independent of placement decisions."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct

SECTOR = 2048
PCI = b"\0\0\1\xbf\x03\xd4\0"
DSI = b"\0\0\1\xbf\x03\xfa\1"


@dataclass(frozen=True)
class Map:
    prefix: Path
    menu: bool
    end: int
    addresses: tuple


def u32(data, offset):
    return struct.unpack_from(">I", data, offset)[0]


def read_vts(path):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("oversized IFO")
    data = path.read_bytes()
    if not data.startswith(b"DVDVIDEO-VTS") or len(data) < SECTOR:
        raise ValueError("bad VTS header")
    return data


def read_maps(path, prefix):
    # DVDVIDEO-VTS, VTSM/VTS_C_ADT and VTSM/VTS_VOBU_ADMAP.
    data = read_vts(path)
    maps = [entry for menu in (True, False)
            if (entry := address_map(data, prefix, menu)) is not None]
    return maps, hashlib.sha256(data).digest()


def address_map(data, prefix, menu):
    # VMGM and VTSM use the same menu cell and navigation table layout.
    offset = 0xd8 if menu else 0xe0
    cells = u32(data, offset) * SECTOR
    table = u32(data, offset + 4) * SECTOR
    if menu and not cells and not table:
        return None
    if not cells or not table or max(cells, table) + 8 > len(data):
        raise ValueError("missing or out-of-range index table")
    stop = cells + u32(data, cells + 4) + 1
    size = u32(data, table) + 1
    if (stop > len(data) or stop < cells + 20 or (stop - cells - 8) % 12 or
            table + size > len(data) or size < 8 or size % 4):
        raise ValueError("invalid index length")
    end = 1 + max(u32(data, pos) for pos in range(cells + 16, stop, 12))
    addresses = struct.unpack_from(f">{size // 4 - 1}I", data, table + 4)
    if (addresses[0] or addresses[-1] >= end or
            any(a >= b for a, b in zip(addresses, addresses[1:]))):
        raise ValueError("inconsistent navigation addresses")
    return Map(prefix, menu, end, addresses)


def navigation(path, minimum=3):
    # A real NAV sector carries the same absolute block number in PCI and DSI.
    # Subtract its local sector number to identify the file's original start.
    sha = hashlib.sha256()
    offset = 0
    blocks = []
    with path.open("rb") as f:
        for data in iter(lambda: f.read(1024**2), b""):
            sha.update(data)
            pos = data.find(PCI)
            while pos >= 0:
                sector = pos - 0x26
                if (sector >= 0 and sector % SECTOR == 0 and sector + SECTOR <= len(data)
                        and data[sector:sector+4] == b"\0\0\1\xba"
                        and data[sector+1024:sector+1031] == DSI):
                    lbn = u32(data, sector + 0x2D)
                    if lbn == u32(data, sector + 0x40B):
                        blocks.append(((offset + sector) // SECTOR, lbn))
                pos = data.find(PCI, pos + 1)
            offset += len(data)
    if offset % SECTOR:
        raise ValueError(f"partial sector ({offset % SECTOR:,} of {SECTOR:,} bytes at the end)")
    if len(blocks) < minimum:
        raise ValueError(f"too few NAV blocks ({len(blocks)} found, {minimum} required)")
    start = blocks[0][1] - blocks[0][0]
    if start < 0 or any(lbn - local != start for local, lbn in blocks):
        raise ValueError("inconsistent block numbers")
    return start, start + offset // SECTOR, tuple(b for _, b in blocks), sha.digest()


def short(data, offset):
    return struct.unpack_from(">H", data, offset)[0]


def require(ok):
    if not ok:
        raise ValueError("inconsistent DVD program tables")


def table(data, offset):
    base = u32(data, offset)*SECTOR
    require(base and base+8 <= len(data))
    end = base + u32(data, base+4) + 1
    count = short(data, base)
    require(0 < count <= 999 and base+8 <= end <= len(data))
    return data[base:end], count
