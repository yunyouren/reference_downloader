"""Plan browser batches from a verified manifest and a visible TOC (one article ID per slot)."""
import argparse
import csv
import json
import re
import runpy
import time
from pathlib import Path

org = runpy.run_path(str(Path(__file__).with_name("organize.py")))


def schedule(rows, slots, writing, stalled, page_size=25, denied=False, missed=()):
    if page_size < 1:
        raise ValueError("Invalid page size")
    positions = {}
    for i, article in enumerate(slots):
        if article and article != "-":
            if article in positions:
                raise ValueError("Ambiguous TOC")
            positions[article] = (i // page_size + 1, i % page_size + 1)
    groups, singles, waiting, review = {}, [], [], []
    for row in rows:
        idx = row["index"]
        if row["status"] == "verified":
            continue
        article = row["IEEE"].rstrip("/").split("/")[-1]
        if row["status"] != "missing" or article not in positions:
            review.append(idx)
        elif idx in writing:
            waiting.append(idx)
        elif not denied:
            page, slot = positions[article]
            if idx in missed or idx in stalled:
                singles.append([page, slot])
            else:
                groups.setdefault(page, []).append(slot)
    batches = []
    for page, items in sorted(groups.items()):
        for start in range(0, len(items), 10):
            part = items[start:start + 10]
            if len(part) >= 5:
                batches.append([page, part])
            else:
                singles.extend([page, slot] for slot in part)
    return dict(paused=denied, batches=batches, singles=singles, waiting=waiting, review=review)


def transfers(rows, folder, now, limit=180):
    names = {org["key"](r["title"]): r["index"] for r in rows if r["status"] == "missing"}
    active, stale = set(), set()
    for path in folder.iterdir():
        if path.suffix.lower() not in (".fdmdownload", ".crdownload", ".part") or path.is_symlink():
            continue
        name = re.sub(r"(?i)(?:\s*\(\d+\))?\.pdf$", "", path.stem)
        idx = names.get(org["key"](name))
        if idx:
            try:
                (active if now - path.stat().st_mtime < limit else stale).add(idx)
            except FileNotFoundError:
                continue
    return active, stale - active


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("downloads", type=Path)
    parser.add_argument("--page-size", type=int, default=25)
    parser.add_argument("--denied", action="store_true")
    parser.add_argument("--pending", nargs="*", default=[], help="Submitted indices still awaiting a ZIP")
    parser.add_argument("--missed", nargs="*", default=[])
    args = parser.parse_args()
    source = args.job / "download_manifest.csv"
    if not source.exists():
        source = args.job / "selected.csv"
    with source.open(encoding="utf-8-sig", newline="") as fp:
        rows = list(csv.DictReader(fp))
    for row in rows:
        row.setdefault("status", "missing")
    live = args.job / "live.json"
    if live.exists():
        snapshot = json.loads(live.read_text(encoding="utf8"))
        for row in rows:
            doi = row["doi"]
            name = snapshot["found"].get(doi)
            if name and (args.job / "PDF" / name).is_file():
                row["status"] = "verified"
            elif doi in snapshot["review"]:
                row["status"] = "review"
            else:
                row["status"] = "missing"
    slots = (args.job / "toc.txt").read_text(encoding="utf-8-sig").split()
    active, stale = transfers(rows, args.downloads, time.time())
    print(json.dumps(schedule(rows, slots, active | set(args.pending), stale, args.page_size, args.denied, args.missed)))
