"""Observe one download group. Reports candidates only, never moves files."""
import argparse
import runpy
import subprocess
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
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


def watch(folder, rows, seconds=90, interval=1, skipped=None):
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
        if skipped is not None:
            pending.difference_update(skipped.copy())
            if not pending:
                break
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


def inspect_page(path, rows):
    """Check the heading only. Never treat missing evidence as success."""
    try:
        page = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "1", "-layout", "-enc", "UTF-8", str(path.resolve()), "-"],
            capture_output=True, timeout=5, check=True).stdout.decode("utf8")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "review"
    labels = set(re.findall(
        r"(?im)^[ \t]*(?:Digital Object Identifier|Publisher Item Identifier|DOI:?)\s+(10\.1109/[\w.-]+)",
        page))
    primary = {s.rstrip(".").lower() for s in labels}
    heading = re.split(r"(?i)\b(?:abstract|references|index terms)\b", page[:1300])[0]
    if len(primary) != 1 or re.search(r"(?i)\b(erratum|correction|supplementary)\b", heading):
        return "review"
    for row in rows:
        doi = re.sub(r"^https?://(?:dx\.)?doi.org/", "", row.get("doi", "").strip().lower())
        if doi and doi not in primary:
            return "conflict"
        title, author = key(row.get("title", "")), key(row.get("author", ""))
        if not (doi and title and author and title in key(heading)):
            return "review"
        if author not in key(heading).split(title, 1)[1][:180]:
            return "review"
    return "match"


def pipeline(folder, rows, seconds, cache, interval=.5):
    resolve = runpy.run_path(str(Path(__file__).with_name("resolve.py")))["queue"]
    records = {}
    for i, raw in enumerate(rows, 1):
        row = {k.lower(): (v or "").strip() for k, v in raw.items() if k}
        index = row.get("index") or str(i)
        if index in records or not key(row.get("title", "")):
            raise ValueError("Pipeline requires unique indices and nonempty titles")
        row["index"] = index
        records[index] = row
    skipped = set()
    observer = watch(folder, records.values(), seconds, interval, skipped)
    yield next(observer)  # Snapshot before exposing any links.
    verified, review, missing, writing = [], {}, [], []
    events = Queue()
    files = {}
    unresolved = []
    seen = {}

    def produce(kind, source):
        try:
            for event in source:
                events.put((kind, event))
        finally:
            events.put(("end", kind))

    with ThreadPoolExecutor(max_workers=2) as workers, ThreadPoolExecutor(max_workers=2) as checks:
        producers = [workers.submit(produce, "file", observer),
                     workers.submit(produce, "lookup", resolve(records.values(), cache=cache,
                                                               budget=min(seconds, 120)))]
        active = 2
        checking = 0
        while active or checking:
            kind, event = events.get()
            if kind == "end":
                active -= 1
            elif kind == "lookup":
                indices = event["indices"]
                if event["status"] != "ready":
                    skipped.update(indices)
                    unresolved.extend(indices)
                    yield event
                    continue
                for index in indices:
                    if event.get("doi") and not records[index].get("doi"):
                        records[index]["doi"] = event["doi"]
                identity = event.get("article") or event["doi"].lower()
                if identity not in seen:
                    seen[identity] = indices[0]
                    yield event
                else:
                    skipped.update(indices)
                    yield dict(status="duplicate", indices=indices, original=seen[identity])
            elif kind == "file":
                if event["status"] == "timeout":
                    missing, writing = event["missing"], event["writing"]
                    continue
                ids = event["indices"]
                files.update(dict.fromkeys(ids, event["file"]))
                task = checks.submit(inspect_page, folder / event["file"],
                                     [records[i].copy() for i in ids])
                task.add_done_callback(lambda f, ids=ids: events.put(("check", (ids, f))))
                checking += 1
            else:
                ids, future = event
                status = future.result()
                checking -= 1
                if status == "match":
                    verified.extend(ids)
                else:
                    review.update(dict.fromkeys(ids, status))
        for producer in producers:
            producer.result()
    yield dict(status="summary", matched=verified, files=files, review=review,
               unresolved=unresolved, missing=missing, writing=writing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seconds", type=float, default=90)
    parser.add_argument("--pipeline", action="store_true")
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    with open(args.csv, encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
        source = (pipeline(args.folder, rows, args.seconds, args.cache) if args.pipeline
                  else watch(args.folder, rows, args.seconds))
        for event in source:
            print(json.dumps(event, separators=(",", ":")), flush=True)
