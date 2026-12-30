"""Build a reviewable issue CSV from Crossref or an offline Crossref export."""
import argparse
import calendar
import csv
import html
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


FIELDS = ("index", "title", "author", "authors", "year", "volume", "issue", "pages", "doi", "IEEE")


def works(issn, month):
    if not re.fullmatch(r"\d{4}-\d{3}[\dX]", issn):
        raise ValueError("Expected XXXX-XXXX")
    year, number = map(int, month.split("-"))
    start = f"{year:04d}-{number:02d}"
    end = calendar.monthrange(year, number)[1]
    offset = 0
    while True:
        query = urlencode(dict(filter=f"from-pub-date:{start}-01,until-pub-date:{start}-{end}",
                               rows=500, offset=offset, select="DOI,title,author,page,volume,issue,resource"))
        with urlopen(f"https://api.crossref.org/journals/{issn}/works?{query}", timeout=20) as response:
            msg = json.load(response)["message"]
        yield from msg["items"]
        offset += len(msg["items"])
        if offset >= msg["total-results"]:
            break
        if not msg["items"]:
            raise ValueError("Incomplete Crossref response")
        time.sleep(1)


def records(items, volume, issue, year):
    seen = set()
    for work in items:
        if str(work.get("volume")) != volume or str(work.get("issue")) != issue:
            continue
        doi = work.get("DOI", "").strip().lower()
        title = html.unescape(re.sub("<[^>]+>", "", (work.get("title") or [""])[0]))
        if not title or not doi or doi in seen:
            continue
        seen.add(doi)
        authors = work.get("author") or []
        names = [" ".join(filter(None, (a.get("given"), a.get("family") or a.get("name")))) for a in authors]
        url = work.get("resource", {}).get("primary", {}).get("URL", "")
        match = re.match(r"https?://ieeexplore\.ieee\.org/document/(\d+)(?:[/?#]|$)", url, re.I)
        yield dict(title=title, doi=doi, author=authors[0].get("family", "") if authors else "",
                   authors="; ".join(names), year=year, volume=volume, issue=issue,
                   pages=work.get("page", ""), IEEE="https://ieeexplore.ieee.org/document/" + match[1] if match else "")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--month", required=True)
    parser.add_argument("--volume", required=True)
    parser.add_argument("--issue", required=True)
    parser.add_argument("--issn", default="0278-0046", help="Defaults to IEEE TIE")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--expected", type=int, help="Total entries shown by publisher, including front matter")
    args = parser.parse_args()
    start = time.monotonic()
    if args.source:
        data = json.loads(args.source.read_text("utf-8-sig"))
        items = data if isinstance(data, list) else data["message"]["items"]
    else:
        items = works(args.issn, args.month)
    rows = list(records(items, args.volume, args.issue, args.month[:4]))
    if not rows:
        parser.error("No records matched the volume and issue")
    rows.sort(key=lambda r: int(re.match(r"\d+", r["pages"])[0]) if re.match(r"\d+", r["pages"]) else float("inf"))
    with args.output.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, FIELDS)
        writer.writeheader()
        for i, row in enumerate(rows, 1):
            writer.writerow(dict(row, index=i))
    print(json.dumps(dict(records=len(rows), links=sum(bool(r["IEEE"]) for r in rows),
                          count_gap=args.expected - len(rows) if args.expected else None,
                          seconds=round(time.monotonic() - start, 3))))
