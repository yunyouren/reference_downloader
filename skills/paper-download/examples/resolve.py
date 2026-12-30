"""Stream an article queue from UTF-8 CSV. No project or browser dependencies."""
import argparse
import hashlib
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from tempfile import NamedTemporaryFile
import csv
import html
import json
import re
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import urlopen


def norm(s):
    return "".join(c for c in html.unescape(re.sub("<[^>]*>", "", s)).casefold() if c.isalnum())


def article(url):
    match = re.match(r"https?://ieeexplore\.ieee\.org/document/(\d+)(?:[/?#]|$)", url, re.I)
    return match[1] if match else ""


def choose(row, works):
    matches = {}
    for work in works:
        if not work.get("title") or not work.get("DOI"):
            continue
        if not norm(row["title"]) or norm(work["title"][0]) != norm(row["title"]):
            continue
        family = (work.get("author") or [{}])[0].get("family", "")
        if row.get("author") and norm(row["author"]) != norm(family):
            continue
        dates = [work.get(k, {}).get("date-parts", [[]])[0] for k in ("published-print", "issued")]
        if row.get("year") and row["year"] != next((str(d[0]) for d in dates if d), ""):
            continue
        if any(row.get(k) and norm(row[k]) != norm(str(work.get(k, "")))
               for k in ("volume", "page")):
            continue
        matches[work["DOI"].lower()] = work
    return next(iter(matches.values())) if len(matches) == 1 else None


def lookup(row):
    doi = row["doi"]
    query = quote(doi, safe="/") if doi else "?" + urlencode({"query.title": row["title"], "rows": 5})
    try:
        with urlopen("https://api.crossref.org/works" + ("/" if doi else "") + query,
                     timeout=10) as response:
            data = json.load(response)["message"]
    except HTTPError as exc:
        if exc.code == 429:
            return {"status": "limited", "retry_after": exc.headers.get("Retry-After", "")}
        return {"status": "http_" + str(exc.code)}
    work = data if doi else choose(row, data["items"])
    if not work or (doi and doi != work["DOI"].lower()):
        return {"status": "review", "candidates": [w.get("DOI") for w in data.get("items", [])[:3]]}
    url = work.get("resource", {}).get("primary", {}).get("URL", "")
    return {"doi": work["DOI"], "article": article(url), "status": "ready"}


def bounded(row, seconds):
    # A socket timeout alone cannot stop a slow trickle or stalled DNS.
    try:
        child = subprocess.run([sys.executable, "-I", "-S", "-B", __file__, "--one"],
                               input=json.dumps(row), capture_output=True, text=True,
                               timeout=seconds, check=True)
        return json.loads(child.stdout)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except (subprocess.CalledProcessError, ValueError):
        return {"status": "error"}


def cache_file(folder, key):
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return Path(folder) / ("crossref-v1-" + digest + ".json")


def cached(folder, key):
    if not folder:
        return
    try:
        path = cache_file(folder, key)
        if not 0 <= time.time() - path.stat().st_mtime < 30 * 86400:
            return
        doi, number = json.loads(path.read_text("utf8"))
        if (re.fullmatch(r"10\.\d{4,9}/\S+", doi) and re.fullmatch(r"[0-9]*", number)
                and (key[0] != "doi" or doi.lower() == key[1])):
            return dict(doi=doi, article=number, status="ready", cached=True)
    except (OSError, ValueError, TypeError):
        return


def remember(folder, key, result):
    if not folder or result["status"] != "ready":
        return
    try:
        path = cache_file(folder, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
            json.dump([result["doi"], result["article"]], tmp)
        try:
            Path(tmp.name).replace(path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except OSError:
        pass  # A read-only cache must not prevent delivery.


def schedule(jobs, seconds, deadline, spacing=1.0):
    # At most two in flight. Space starts even when responses are immediate.
    limit, next_start, paused = 1, 0, False
    pending = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        while jobs or pending:
            now = time.monotonic()
            if jobs and (paused or max(now, next_start) >= deadline):
                while jobs:
                    yield jobs.popleft(), {"status": "deferred" if paused else "timeout"}
            if jobs and len(pending) < limit and now >= next_start:
                job = jobs.popleft()
                pending[pool.submit(bounded, job[1], min(seconds, deadline - now))] = job, now
                next_start = now + spacing
                continue
            delay = max(0, next_start - now) if jobs and len(pending) < limit else None
            if not pending:
                if jobs:
                    time.sleep(delay)
                continue
            for future in wait(pending, timeout=delay, return_when=FIRST_COMPLETED)[0]:
                job, started = pending.pop(future)
                result = future.result()
                paused |= result["status"] in ("limited", "http_401", "http_403")
                fast = time.monotonic() - started < min(6, seconds * .7)
                limit = 2 if fast and result["status"] == "ready" else 1
                yield job, result


def queue(rows, seconds=15, budget=120, cache=None):
    groups = {}
    for i, raw in enumerate(rows, 1):
        row = {k.lower(): (v or "").strip() for k, v in raw.items() if k}
        row["doi"] = re.sub(r"^https?://(?:dx\.)?doi.org/", "", row.get("doi", "").lower())
        row.setdefault("title", "")
        number = article(row.get("ieee", "")) or article(row.get("url", ""))
        key = ("article", number) if number else ("doi", row["doi"]) if row["doi"] else (
            "title", *(row.get(k, "").casefold() for k in ("title", "author", "year", "volume", "page")))
        groups.setdefault(key, (row, []))[1].append(row.get("index") or str(i))
    jobs = deque()
    for key, (row, indices) in sorted(groups.items(), key=lambda x: x[0][0]):
        if key[0] == "article":
            result = {"article": key[1], "doi": row["doi"], "status": "ready"}
        elif not (row["doi"] or row["title"]):
            result = {"status": "review"}
        else:
            result = cached(cache, key)
            if not result:
                jobs.append((key, row, indices))
                continue
        yield {"indices": indices, "doi": row["doi"], **result}
    for (key, row, indices), result in schedule(jobs, seconds, time.monotonic() + budget):
        remember(cache, key, result)
        yield {"indices": indices, "doi": row["doi"], **result}


if __name__ == "__main__":
    if sys.argv[1:] == ["--one"]:
        print(json.dumps(lookup(json.load(sys.stdin))))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("csv")
        parser.add_argument("--seconds", type=float, default=15)
        parser.add_argument("--budget", type=float, default=120)
        parser.add_argument("--cache", type=Path)
        args = parser.parse_args()
        with open(args.csv, encoding="utf-8-sig", newline="") as stream:
            for item in queue(csv.DictReader(stream), args.seconds, args.budget, args.cache):
                print(json.dumps(item, separators=(",", ":")), flush=True)
