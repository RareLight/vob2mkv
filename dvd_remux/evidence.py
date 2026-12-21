"""Keep detailed archive evidence off the Python heap during a CLI run."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import math
import sqlite3
import tempfile
from pathlib import Path

_store = ContextVar("evidence", default=None)


@contextmanager
def spool():
    # Some SQLite builds keep an unnamed database in memory. A private
    # directory also puts the spool on the volume used for preflight.
    with tempfile.TemporaryDirectory(prefix="vob-evidence-") as tmp:
        db = sqlite3.connect(str(Path(tmp) / "events.sqlite"))
        with session(db):
            yield db


@contextmanager
def session(db):
    token = _store.set(db)
    try:
        # No data survives the run. Keep each write transaction small even
        # on builds that defer dirty page eviction until commit.
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA mmap_size=0")
        db.execute("PRAGMA cache_size=-1024")
        db.execute("PRAGMA cache_spill=256")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("CREATE TABLE evidence (bucket INTEGER, rank INTEGER, stamp REAL, data TEXT)")
        db.execute("CREATE INDEX ordering ON evidence(bucket, rank, stamp)")
        yield db
    finally:
        _store.reset(token)
        db.close()


def rows(timeline=False):
    db = _store.get()
    return Rows(db, timeline) if db is not None else []


class Rows:
    """Append-only. Equal sort keys keep insertion order through SQLite rowid."""

    def __init__(self, db, timeline):
        self.db = db
        self.timeline = timeline
        self.bucket = db.execute("SELECT coalesce(max(bucket),0) + 1 FROM evidence").fetchone()[0]
        # Reserve even empty buckets. The sentinel never appears in queries.
        db.execute("INSERT INTO evidence VALUES (?,NULL,NULL,NULL)", (self.bucket,))
        self.count = 0

    def __len__(self):
        return self.count

    def append(self, item):
        if self.timeline:
            stamp = item.get("seconds")
            rank = int(stamp is None)
        else:
            stamp = item.get("packet")
            rank = item["stream"] if stamp is not None else -1
        self.db.execute("INSERT INTO evidence VALUES (?,?,?,?)",
                        (self.bucket, rank, stamp, json.dumps(item, default=str)))
        self.count += 1
        if self.count % 1024 == 0:
            self.db.commit()

    def extend(self, items):
        for item in items:
            self.append(item)

    def raw(self, stream=None):
        query = "SELECT data FROM evidence WHERE bucket=? AND rank"
        clause, params = (" IS NOT NULL", (self.bucket,)) if stream is None else ("=?", (self.bucket,stream))
        for data, in self.db.execute(query + clause + " ORDER BY rank,stamp,rowid", params):
            yield data

    def track(self, stream):
        return map(json.loads, self.raw(stream))

    def __iter__(self):
        return self.track(None)


def write_json(fp, value):
    """Stream nested report arrays, reusing already serialized evidence."""
    if isinstance(value, dict):
        fp.write("{")
        for i, (key, item) in enumerate(value.items()):
            fp.write((",\n" if i else "") + json.dumps(str(key)) + ": ")
            write_json(fp, item)
        fp.write("}")
    elif isinstance(value, Rows):
        fp.write("[")
        for i, data in enumerate(value.raw()):
            fp.write((",\n" if i else "") + data)
        fp.write("]")
    elif isinstance(value, (list, tuple)):
        fp.write("[")
        for i, item in enumerate(value):
            if i:
                fp.write(",\n")
            write_json(fp, item)
        fp.write("]")
    else:
        fp.write(json.dumps(value, default=str))


class HashingReader:
    """Compare the exact bytes parsed with an ancestor manifest entry."""
    def __init__(self, fp):
        self.fp = fp
        self.sha = hashlib.sha256()

    def read(self, size=-1):
        data = self.fp.read(size)
        self.sha.update(data)
        return data


def timeline_item(parser, builder):
    builder.event("start_map", None)
    depth = 1
    for _, event, value in parser:
        builder.event(event, value)
        if event == "start_map":
            depth += 1
        elif event == "end_map":
            depth -= 1
            if depth == 0:
                item = builder.value
                stamp = item.get("seconds")
                if stamp is not None and (type(stamp) not in (int, float) or not math.isfinite(stamp)):
                    raise ValueError("invalid timeline timestamp")
                return item
    raise ValueError("truncated timeline event")


def report_outputs(stream, ijson):
    """Read just identity fields and provisional events, in either field order."""
    parser = ijson.parse(stream, use_float=True)
    if next(parser, None) != ("", "start_map", None):
        raise ValueError("invalid report root")
    root = {}
    current = root
    prefix = ""
    collection = False
    for path, event, value in parser:
        if event == "map_key":
            if path in ("", "outputs.item") and "." in value:
                raise ValueError("ambiguous report field")
            continue
        if path == "outputs":
            if event == "start_array" and not collection:
                collection = True
            elif event != "end_array":
                raise ValueError("invalid report outputs")
        elif path == "outputs.item":
            if event == "start_map" and collection:
                current, prefix = {}, "outputs.item."
            elif event == "end_map" and prefix:
                yield current
                current, prefix = root, ""
            else:
                raise ValueError("invalid report output")
        elif path == prefix + "timeline":
            if event == "start_array" and "timeline" not in current:
                current["timeline"] = rows(timeline=True)
            elif event != "end_array":
                raise ValueError("invalid timeline")
        elif path == prefix + "timeline.item":
            if event != "start_map" or "timeline" not in current:
                raise ValueError("invalid timeline item")
            current["timeline"].append(timeline_item(parser, ijson.common.ObjectBuilder()))
        elif path in (prefix+"sha256", prefix+"path", prefix+"relative_path", prefix+"file"):
            key = path[len(prefix):]
            if event != "string" or key in current:
                raise ValueError("invalid output identity")
            current[key] = value
    if not collection:
        yield root


def read_history(report, expected, src, sha):
    try:
        import ijson
    except ImportError as exc:
        from .analysis import RecoveryError
        raise RecoveryError("Playback report inheritance requires ijson. "
                            "Install with python3 -m pip install -r requirements.txt") from exc
    selected = exact = None
    matches = identified = 0
    sibling = report == src.with_suffix(".report.json")
    relative = str(src.relative_to(report.parent))
    try:
        with report.open("rb") as fp:
            reader = HashingReader(fp)
            for output in report_outputs(reader, ijson):
                if output.get("sha256") != sha:
                    continue
                matches += 1
                selected = output
                same_path = output.get("path") == str(src)
                if not sibling and "relative_path" in output:
                    # A contradiction rules out this entry. Only a manifest
                    # binding both files can positively identify a moved copy.
                    if output["relative_path"] != relative:
                        if same_path:
                            raise ValueError("conflicting split identity")
                        selected = None
                        continue
                    same_path = same_path or bool(expected)
                if same_path:
                    exact = output
                    identified += 1
            if expected and reader.sha.hexdigest() != expected:
                raise ValueError(f"report checksum mismatch: {report.name}")
    except ijson.JSONError as exc:
        raise ValueError("invalid JSON in prior report") from exc
    if not matches:
        return None
    if matches > 1 or selected is None:
        if identified != 1:
            raise ValueError("ambiguous output identity")
        selected = exact
    if (not sibling and selected.get("file") != src.name
            and selected.get("path") != str(src)):
        raise ValueError("unconfirmed split identity")
    return selected["timeline"] if "timeline" in selected else rows(timeline=True)
