"""Bounded title-set metadata. Never run DVD virtual-machine commands."""
import struct
from pathlib import Path

from .analysis import media
from .indexes import SECTOR, u32


def short(data, offset):
    return struct.unpack_from(">H", data, offset)[0]


def require(ok):
    if not ok:
        raise ValueError("inconsistent DVD program tables")


def dvd_seconds(raw):
    rate = raw[3] >> 6
    values = [*raw[:3], raw[3] & 63]
    require(rate in (1, 3) and all(x >> 4 <= 9 and x & 15 <= 9 for x in values))
    h, m, s, frames = [10*(n >> 4) + (n & 15) for n in values]
    fps = 25 if rate == 1 else 30000/1001
    require(m < 60 and s < 60 and frames < fps)
    return 3600*h + 60*m + s + frames/fps


def table(data, offset):
    base = u32(data, offset)*SECTOR
    require(base and base+8 <= len(data))
    end = base + u32(data, base+4) + 1
    count = short(data, base)
    require(0 < count <= 999 and base+8 <= end <= len(data))
    return data[base:end], count


def pgc(data, limit):
    require(len(data) >= 236)
    programs, count = data[2:4]
    pm, cp, ci = struct.unpack_from(">HHH", data, 230)
    require(0 < programs <= count and 236 <= pm and pm+programs <= cp and
            cp+count*24 <= ci and ci+count*4 <= len(data))
    first = list(data[pm:pm+programs])
    require(first[0] == 1 and first[-1] <= count and first == sorted(set(first)))
    cells = []
    for i in range(count):
        pos = cp + 24*i
        code = data[pos]
        start, end = u32(data, pos+8), u32(data, pos+20)
        require(start <= end < limit)
        cells.append(dict(first=start, last=end, mode=code >> 6, block=(code >> 4) & 3,
                          interleaved=bool(code & 4), still=data[pos+2], command=data[pos+3],
                          vob=short(data, ci+4*i), cell=data[ci+4*i+3],
                          duration=dvd_seconds(data[pos+4:pos+8])))
    return dict(programs=first, cells=cells, sequential=data[163] == 0,
                palette_ycrcb=[data[i+1:i+4].hex() for i in range(164, 228, 4)],
                audio_controls=list(data[12:28:2]),
                sub_controls=[list(data[i:i+4]) for i in range(28,156,4)])


def parse(data, limit):
    require(data.startswith(b"DVDVIDEO-VTS") and len(data) >= SECTOR)
    raw, n = table(data, 204)
    offsets = [u32(raw, 12+i*8) for i in range(n)] + [len(raw)]
    require(offsets[0] >= 8+n*8 and offsets == sorted(set(offsets)))
    chains = [pgc(raw[a:b], limit) for a,b in zip(offsets, offsets[1:])]
    parts, n = table(data, 200)
    offsets = [u32(parts, 8+i*4) for i in range(n)] + [len(parts)]
    require(offsets[0] >= 8+n*4 and offsets == sorted(set(offsets)))
    chapters = []
    for a,b in zip(offsets, offsets[1:]):
        require((b-a) % 4 == 0)
        markers = []
        for pos in range(a,b,4):
            chain, program = struct.unpack_from(">HH", parts, pos)
            require(1 <= chain <= len(chains) and 1 <= program <= len(chains[chain-1]["programs"]))
            markers.append((chain, chains[chain-1]["programs"][program-1]))
        chapters.append(markers)
    attrs = {}
    for kind, base, width, maximum in (("audio", 0x202, 8, 8), ("subtitle", 0x254, 6, 32)):
        count = short(data, base)
        require(count <= maximum)
        attrs[kind] = []
        for i in range(count):
            pos = base+2+i*width
            language = data[pos+2:pos+4]
            attrs[kind].append(language.decode("ascii").lower() if language.isalpha() else None)
    return dict(chains=chains, chapters=chapters, languages=attrs)


def load_index(path, limit):
    require(path.stat().st_size <= 32*1024**2)
    try:
        return parse(path.read_bytes(), limit)
    except (IndexError, struct.error) as exc:
        raise ValueError("truncated DVD program tables") from exc


def languages(chain, attrs, tracks):
    result = {}
    for track, stream in enumerate(tracks):
        kind = stream["codec_type"]
        if kind not in attrs or not stream.get("id"):
            continue
        sid = int(stream["id"], 0) & 0xff
        codes = set()
        for i, code in enumerate(attrs[kind]):
            if kind == "audio":
                control = chain["audio_controls"][i]
                matches = control & 128 and (control & 7) == (sid & 7)
            else:
                control = chain["sub_controls"][i]
                matches = control[0] & 128 and sid-32 in [v & 31 for v in control]
            if matches:
                codes.add(code)
        if len(codes) == 1 and None not in codes:
            result[track] = codes.pop()
    return result


def linear_playback(chain, cells):
    return chain["sequential"] and not any(c["command"] or c["still"] for c in cells)


def attach(titles, root, audit, planned, notes):
    if audit.status == "unresolved":
        return
    records = {Path(m["target"]): m for m in audit.matches if "target" in m}
    for title in titles:
        rels = [planned[p].relative_to(root/"organized") if p in planned else p.relative_to(root)
                for p in title.paths]
        entries = [records.get(r) for r in rels]
        if not all(entries):
            continue
        name = entries[0]["set"]
        if not name.endswith(" title") or entries != [m for m in audit.matches if m["set"] == name]:
            continue
        for p,m in zip(title.paths, entries):
            for n in m["missing_nav"]:
                title.events.append(dict(kind="missing_nav", file=str(p), first_sector=n-m["first_sector"],
                                         last_sector=n-m["first_sector"]))
        index = root / (entries[0]["index"] if planned else
                        rels[0].with_name(rels[0].stem[:-1] + "0.IFO"))
        if not index.is_file():
            continue
        limit = entries[-1]["last_sector"]+1
        try:
            meta = load_index(index, limit)
        except ValueError as exc:
            title.authored = dict(unavailable=str(exc))
            continue
        chains = meta["chains"]
        title.authored = dict(index=str(index), program_chains=len(chains),
                              languages=meta["languages"])
        candidates = []
        for number, chain in enumerate(chains, 1):
            cells = chain["cells"]
            if (linear_playback(chain, cells) and not any(c["block"] or c["interleaved"] for c in cells)
                    and cells[0]["first"] == 0 and cells[-1]["last"]+1 == limit
                    and all(a["last"]+1 == b["first"] for a,b in zip(cells, cells[1:]))):
                candidates.append((number, chain))
        if len(candidates) != 1:
            notes.append(f"{title.label}: no unique non-interactive linear program chain, using title boundary")
            continue
        number, chain = candidates[0]
        markers = [x for x in meta["chapters"] if all(n == number for n,_ in x)]
        title.authored.update(pgc=number, palette_ycrcb=chain["palette_ycrcb"],
                              track_languages=languages(chain, meta["languages"], media(title.info)))
        if len(markers) == 1:
            starts = [chain["cells"][i-1]["first"] for _,i in markers[0]]
            if starts and starts[0] == 0 and starts == sorted(set(starts)):
                title.authored["chapter_sectors"] = starts
                print(f"{title.label}: {len(starts)} authored chapter starts")


def markers(titles):
    result = []
    start = 0
    for i,t in enumerate(titles, 1):
        times = t.authored.get("chapter_times", [0])
        for n, seconds in enumerate(times, 1):
            label = f"Title {i}" + (f" Chapter {n}" if len(times) > 1 else "")
            result.append((start + round(seconds*1e6), label))
        start += round(t.duration*1e6)
    return [(pos, result[i+1][0] if i+1 < len(result) else start, label)
            for i,(pos,label) in enumerate(result)]


def common_languages(titles):
    attrs = titles[0].authored.get("track_languages", {})
    return {i: code for i,code in attrs.items()
            if all(t.authored.get("track_languages", {}).get(i) == code for t in titles)}


def palette(titles):
    """Build VobSub private data only for a stable audited DVD palette."""
    tracks = media(titles[0].info)
    if not any(s["codec_name"] == "dvd_subtitle" for s in tracks):
        return None
    colors = titles[0].authored.get("palette_ycrcb")
    if not colors or len(set(colors)) <= 1 or any(
            t.authored.get("palette_ycrcb") != colors for t in titles):
        return None
    ids = [s.get("id") for s in titles[0].info["streams"]]
    if not all(ids) or len(set(ids)) != len(ids):
        return None
    video = next(s for s in tracks if s["codec_type"] == "video")
    rgb = []
    for color in colors:
        y, cr, cb = bytes.fromhex(color)
        base = 1.164*(y-16)
        r = base+1.596*(cr-128)
        g = base-.813*(cr-128)-.392*(cb-128)
        b = base+2.017*(cb-128)
        rgb.append(bytes(max(0,min(255,round(v))) for v in (r,g,b)).hex())
    return (f"size: {video['width']}x{video['height']}\npalette: " + ", ".join(rgb)+"\n").encode()
