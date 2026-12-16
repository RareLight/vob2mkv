"""Keep detailed archive evidence off the Python heap during a CLI run."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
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
