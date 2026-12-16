"""Conservative, static checks for one parent manager shared by simple DVDs."""
from .authored import require, short, table
from .indexes import SECTOR, u32


def menus(data, offset):
    """Read one language unit. Keep each menu entry ID with its bounded PGC."""
    if not u32(data, offset):
        return []
    raw, languages = table(data, offset)
    require(languages == 1 and len(raw) >= 16)
    start = u32(raw, 12)
    require(16 <= start <= len(raw)-8)
    unit = raw[start:]
    n, end = short(unit, 0), u32(unit, 4)+1
    require(1 <= n <= 999 and 8+8*n <= end <= len(unit))
    offsets = [u32(unit, 12+8*i) for i in range(n)] + [end]
    require(offsets[0] >= 8+8*n and all(a+236 <= b for a, b in zip(offsets, offsets[1:])))
    return [(unit[8+8*i], unit[a:b]) for i, (a,b) in enumerate(zip(offsets, offsets[1:]))]


def references(data):
    """Check direct jumps and local links without executing the DVD VM."""
    start, end = u32(data, 132), u32(data, 128)+1
    require(256 <= start <= end-236 and end <= SECTOR)
    manager = menus(data, 200)
    entries = {entry for entry, _ in manager}
    targets = set()
    jumps_to_title = False
    for _, pgc in [(0, data[start:end]), *manager]:
        # Only pre-commands, no video cells, implicit links or button actions.
        require(not any(pgc[2:4]+pgc[156:162]+pgc[230:236]))
        pos = short(pgc, 228)
        require(236 <= pos <= len(pgc)-8)
        count = short(pgc, pos)
        require(1 <= count <= 128 and not u32(pgc, pos+2))
        require(short(pgc, pos+6)+1 == 8+8*count <= len(pgc)-pos)
        for i in range(pos+8, pos+8+8*count, 8):
            cmd = pgc[i:i+8]
            op, sub = cmd[0], cmd[1] & 15
            if (op, sub) in ((0, 0), (0x71, 0), (0x30, 1)):  # NOP, register write, exit
                continue
            if (op, sub) == (0, 1):  # GoTo
                require(1 <= cmd[7] <= count)
            elif (op, sub) == (0x20, 4):  # LinkPGCN
                require(1 <= short(cmd, 6) <= len(manager))
            elif (op, sub) == (0x30, 2):  # JumpTT
                require(cmd[5] == 1)
                jumps_to_title = True
            elif (op, sub) == (0x30, 6):  # JumpSS to a named menu
                entry = 0x80 | (cmd[5] & 15)
                if cmd[5] >> 4 == 4:
                    require(entry == 0x82 and entry in entries)
                else:
                    require(cmd[5] >> 4 == 8 and cmd[3] == cmd[4] == 1)
                    require(0x83 <= entry <= 0x87)
                    targets.add(entry)
            else:
                raise ValueError("unsupported manager command")
    require(jumps_to_title or targets)
    return targets


def compatible(root, files, menu, homes, plan):
    """Require every referenced VTS menu entry on every candidate disc."""
    try:
        if menu:
            with (root/files["VOB"]).open("rb") as stream:
                for sector in menu.addresses:
                    stream.seek(sector*SECTOR+0x8d)
                    highlight = stream.read(22)
                    require(len(highlight) == 22 and not any(highlight))
        required = references((root/files["IFO"]).read_bytes())
        if required:
            for home in homes:
                require(home/"VTS_01_0.VOB" in plan)
                source, _ = plan[home/"VTS_01_0.IFO"]
                entries = menus((root/source).read_bytes(), 208)
                require(required <= {entry for entry, _ in entries})
        return True
    except ValueError:
        return False
