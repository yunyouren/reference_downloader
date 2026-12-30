"""Observe one download group. Reports candidates only, never moves files."""
import argparse
import csv
import json
import re
import time
from pathlib import Path


def key(text):
    return "".join(c for c in text.casefold() if c.isalnum())


def snapshot(folder, titles):
    files = {}
    for path in folder.iterdir():
        name = re.sub(r"\.(fdmdownload|crdownload|part|tmp)$", "", path.name, flags=re.I)
        if not name.lower().endswith(".pdf") or path.is_symlink():
            continue
        stem = key(re.sub(r"\s*\(\d+\)$", "", name[:-4]))
        if stem not in titles:
            continue
        try:
            if not path.is_file():
                continue
            stat = path.stat()
            files[path] = (stem, stat.st_size, stat.st_mtime_ns)
        except OSError:
            continue
    return files


def complete(path):
    try:
        with path.open("rb") as stream:
            if b"%PDF-" not in stream.read(1024):
                return False
            stream.seek(max(0, path.stat().st_size - 4096))
            return stream.read().rstrip().endswith(b"%%EOF")
    except OSError:
        return False


def watch(folder, rows, seconds=90, interval=1):
    titles = {}
    for i, row in enumerate(rows, 1):
        for name in (row.get("title"), row.get("alias")):
            if name and key(name):
                titles.setdefault(key(name), set()).add(row.get("index") or str(i))
    pending = set().union(*titles.values())
    previous = snapshot(folder, titles)
    ignored = set(previous)
    start = time.monotonic()
    yield {"status": "ready", "count": len(pending)}
    active = set()
    while pending and time.monotonic() - start < seconds:
        time.sleep(min(interval, max(0, start + seconds - time.monotonic())))
        current = snapshot(folder, titles)
        active = {s[0] for p, s in current.items() if p not in ignored and p.suffix.lower() != ".pdf"}
        for path, stamp in current.items():
            stem = stamp[0]
            ids = pending & titles[stem]
            if not ids or path in ignored or stem in active or path.suffix.lower() != ".pdf":
                continue
            if previous.get(path) == stamp and complete(path):
                ignored.add(path)
                pending -= ids
                yield {"status": "candidate", "indices": sorted(ids), "file": path.name,
                       "seconds": round(time.monotonic() - start, 2)}
        previous = current
    if pending:
        active.update(stamp[0] for path, stamp in previous.items() if path not in ignored)
        writing = pending & set().union(*(titles[s] for s in active))
        yield {"status": "timeout", "writing": sorted(writing), "missing": sorted(pending - writing)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seconds", type=float, default=90)
    args = parser.parse_args()
    with open(args.csv, encoding="utf-8-sig", newline="") as stream:
        for event in watch(args.folder, csv.DictReader(stream), args.seconds):
            print(json.dumps(event, separators=(",", ":")), flush=True)
