"""Stream an article queue from UTF-8 CSV. No project or browser dependencies."""
import argparse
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


def queue(rows, seconds=15, budget=120):
    deadline = time.monotonic() + budget
    groups = {}
    for i, raw in enumerate(rows, 1):
        row = {k.lower(): (v or "").strip() for k, v in raw.items() if k}
        row["doi"] = re.sub(r"^https?://(?:dx\.)?doi.org/", "", row.get("doi", "").lower())
        row.setdefault("title", "")
        number = article(row.get("ieee", "")) or article(row.get("url", ""))
        key = ("article", number) if number else ("doi", row["doi"]) if row["doi"] else (
            "title", *(row.get(k, "").casefold() for k in ("title", "author", "year", "volume", "page")))
        groups.setdefault(key, (row, []))[1].append(row.get("index") or str(i))
    paused = False
    next_time = 0
    for key, (row, indices) in sorted(groups.items(), key=lambda x: x[0][0]):
        if key[0] == "article":
            result = {"article": key[1], "doi": row["doi"], "status": "ready"}
        elif not (row["doi"] or row["title"]):
            result = {"status": "review"}
        elif paused:
            result = {"status": "deferred"}
        elif max(time.monotonic(), next_time) >= deadline:
            result = {"status": "timeout"}
        else:
            time.sleep(max(0, next_time - time.monotonic()))
            remaining = deadline - time.monotonic()
            result = bounded(row, min(seconds, remaining)) if remaining > 0 else {"status": "timeout"}
            paused = result["status"] == "limited"
            next_time = time.monotonic() + 1
        yield {"indices": indices, "doi": row["doi"], **result}


if __name__ == "__main__":
    if sys.argv[1:] == ["--one"]:
        print(json.dumps(lookup(json.load(sys.stdin))))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("csv")
        parser.add_argument("--seconds", type=float, default=15)
        parser.add_argument("--budget", type=float, default=120)
        args = parser.parse_args()
        with open(args.csv, encoding="utf-8-sig", newline="") as stream:
            for item in queue(csv.DictReader(stream), args.seconds, args.budget):
                print(json.dumps(item, separators=(",", ":")), flush=True)
