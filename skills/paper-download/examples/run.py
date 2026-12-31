"""Standalone paper task. The browser stays with the user and AI."""
import argparse
import csv
import json
import os
import re
import runpy
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
issue = runpy.run_path(str(HERE / "issue.py"))
org = runpy.run_path(str(HERE / "organize.py"))
FIELDS = issue["FIELDS"]
POWER = ("converter", "inverter", "rectifier", "switching", "modulation", "pwm", "power electronic",
         "power transfer", "wireless charging", "grid forming", "microgrid", "motor drive", "pmsm",
         "power device", "dc link", "dc dc", "ac dc", "switch mode", "resonant", "hvdc", "mmc")


write = org["write"]


def report(**fields):
    print(json.dumps(fields, ensure_ascii=True, separators=(",", ":")), flush=True)


def issue_id(url):
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    if (parsed.scheme != "https" or parsed.netloc.lower() != "ieeexplore.ieee.org"
            or parsed.path not in ("/xpl/tocresult.jsp", "/xpl/issues")
            or any(len(params.get(k, [])) != 1 or not params[k][0].isdigit()
                   for k in ("punumber", "isnumber"))):
        raise ValueError("Expected an IEEE issue link with punumber and isnumber")
    return params["punumber"][0], params["isnumber"][0]


def read_header(args):
    """Read only visible issue header text supplied by the caller."""
    text = args.header
    for field, pattern in (("volume", r"\bvol(?:ume)?\.?\s*:?\s*(\d+)"),
                           ("issue", r"\b(?:issue|no\.?)\s*:?\s*(\d+)"),
                           ("expected", r"\bshowing\s+[\d– -]+\s+of\s+([\d,]+)")):
        match = re.search(pattern, text, re.I)
        if match and not getattr(args, field):
            setattr(args, field, int(match[1].replace(",", "")) if field == "expected" else match[1])
    date = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[-\s]+(20\d\d)", text, re.I)
    if date and not args.month:
        months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
        args.month = f"{date[2]}-{months.index(date[1].lower()) + 1:02d}"


def prepare(args):
    pub, number = issue_id(args.url)
    read_header(args)
    issn = args.issn or ("0278-0046" if pub == "41" else "")
    if not (issn and args.month and args.volume and args.issue):
        raise ValueError("Read the issue header and supply --month YYYY-MM --volume --issue and journal --issn")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", args.month):
        raise ValueError("Expected YYYY-MM")
    if args.source:
        data = json.loads(args.source.read_text("utf-8-sig"))
        items = data if isinstance(data, list) else data["message"]["items"]
    else:
        items = issue["works"](issn, args.month)
    rows = list(issue["records"](items, args.volume, args.issue, args.month[:4]))
    if not rows:
        raise ValueError("No matches for this volume and issue")
    rows.sort(key=lambda r: int(m[0]) if (m := re.match(r"\d+", r["pages"])) else float("inf"))
    terms = args.term or (POWER if args.power else ())
    for i, row in enumerate(rows, 1):
        row["index"] = str(i)
        title = org["key"](row["title"])
        row["hint"] = next((t for t in terms if org["key"](t) and org["key"](t) in title), "")
    rows.sort(key=lambda r: not r["hint"])
    dest = args.job / "candidates.csv"
    with dest.open("xb") as stream:
        stream.write(org["table"](rows, (*FIELDS, "hint")))
    return dict(issue_id=number, publication=pub, records=len(rows), hits=sum(bool(r["hint"]) for r in rows),
                gap=args.expected - len(rows) if args.expected is not None else None)


def select(rows, spec):
    if not spec:
        return rows
    ids = set()
    for part in spec.split(","):
        if not re.fullmatch(r"\d{1,7}(-\d{1,7})?", part):
            raise ValueError("Use CSV indices such as 1,3-5")
        first, last = int(part.split("-")[0]), int(part.split("-")[-1])
        if first > last or last - first >= len(rows):
            raise ValueError("Invalid index range")
        ids.update(str(i) for i in range(first, last + 1))
    selected = [r for r in rows if r["index"] in ids]
    if len(selected) != len(ids):
        raise ValueError("Some requested indices are missing or duplicated")
    return selected


def selection(args):
    path = args.job / "selected.csv"
    if not args.csv and not args.select:
        return path
    with (args.csv or args.job / "candidates.csv").open(encoding="utf-8-sig", newline="") as fp:
        rows = [{k.lower(): (v or "").strip() for k, v in raw.items() if k} for raw in csv.DictReader(fp)]
    for i, row in enumerate(rows, 1):
        row["index"] = row.get("index") or str(i)
        row["IEEE"] = row.get("ieee", "")
    rows = select(rows, args.select)
    if len({r["index"] for r in rows}) != len(rows):
        raise ValueError("Duplicate indices")
    if args.select:
        rows.sort(key=lambda r: int(r["index"]))
    if not rows:
        raise ValueError("Empty selection")
    if any(not row.get("doi") for row in rows):
        resolve = runpy.run_path(str(HERE / "resolve.py"))["queue"]
        todo = {r["index"]: r for r in rows if not r.get("doi")}
        for hit in resolve([dict(r, IEEE="", ieee="", url="") for r in todo.values() if r.get("title")],
                           cache=args.job / "cache"):
            if hit["status"] == "ready":
                for idx in hit["indices"]:
                    row = todo[idx]
                    if hit.get("article"):
                        link = "https://ieeexplore.ieee.org/document/" + hit["article"]
                        if row["IEEE"] and row["IEEE"].rstrip("/") != link:
                            continue
                        row["IEEE"] = link
                    row["doi"] = hit["doi"]
        if any(not r.get("doi") for r in rows):
            write(args.job / "resolve_review.csv", org["table"](rows, FIELDS))
            raise ValueError("Check unresolved entries in resolve_review.csv and pass the corrected --csv")
    data = org["table"](rows, FIELDS)
    if path.exists() and path.read_bytes() != data:
        raise ValueError("Selection changed. Use a new job directory")
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=args.job) as tmp:
            candidate = Path(tmp) / "selection.csv"
            candidate.write_bytes(data)
            org["load"](candidate)
            candidate.replace(path)
    return path


class Progress:
    def __init__(self, job, size):
        self.job = job
        self.size = size
        self.current = []
        self.tried = set()
        self.start = time.monotonic()
        self.mode = "batch"

    def __call__(self, rows, found, issues, event):
        review = {doi for _, doi, _ in issues}
        # Persist verified identities even while the final manifest is pending.
        write(self.job / "live.json", json.dumps(dict(
            found=found, review=sorted(review - {""}), running=event != "finish"
        )).encode())
        pending = [d for d in rows if d not in found and d not in review]
        if event == "zip":
            self.tried.update(self.current)
            self.mode = org["plan"](len(pending), len(self.current),
                                    sum(d in found for d in self.current), time.monotonic() - self.start)
        elif event == "pdf" and not issues and any(d in pending for d in self.current):
            write(self.job / "status.json", json.dumps(dict(
                verified=len(found), remaining=len(pending), status="running",
                indices=[rows[d]["index"] for d in self.current if d in pending]
            )).encode())
            return
        if issues and pending:
            self.mode = "review"
        if pending and self.mode != "batch":
            pending.sort(key=lambda d: d not in self.tried)
        size = self.size if self.mode == "batch" and len(pending) >= 5 else min(2, self.size)
        self.current = pending[:size]
        self.start = time.monotonic()
        write(self.job / "next.csv", org["table"]([rows[d] for d in self.current], FIELDS))
        write(self.job / "status.json", json.dumps(dict(
            verified=len(found), remaining=len(pending), review=len(review), warnings=len(issues),
            status="review" if issues else "running", indices=[rows[d]["index"] for d in self.current]
        )).encode())
        if pending and event != "finish":
            if issues:
                report(status="review", verified=len(found), warnings=len(issues))
                return
            report(status="queue", verified=len(found), remaining=len(pending),
                   mode="batch" if size > 2 else "single", indices=[rows[d]["index"] for d in self.current])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--header", default="", help="Visible volume, issue, date and count text")
    parser.add_argument("--month")
    parser.add_argument("--volume")
    parser.add_argument("--issue")
    parser.add_argument("--issn")
    parser.add_argument("--expected", type=int)
    parser.add_argument("--source", type=Path, help="Saved Crossref JSON")
    parser.add_argument("--power", action="store_true")
    parser.add_argument("--term", action="append")
    parser.add_argument("--select", help="Confirmed candidate indices, e.g. 1,3-5")
    parser.add_argument("--csv", type=Path, help="Confirmed selection")
    parser.add_argument("--import-files", type=Path, nargs="+", default=[])
    parser.add_argument("--watch", type=Path)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--size", type=int, choices=range(1, 11), default=10)
    args = parser.parse_args()
    start = time.monotonic()
    if args.seconds <= 0 or args.job.is_symlink():
        parser.error("Use a positive timeout and a dedicated job directory")
    args.job.mkdir(parents=True, exist_ok=True)
    if args.url:
        if args.csv or args.select or args.watch or args.import_files or (args.job / "selected.csv").exists():
            parser.error("Prepare a new issue first, then review candidates before collecting")
        report(status="screen", **prepare(args), seconds=round(time.monotonic() - start, 3))
        return
    path = selection(args)
    if not path.is_file():
        parser.error("Supply --select or --csv on the first collection run")
    archive = args.job / "papers.zip"
    callback = Progress(args.job, args.size)
    result = org["organize"](path, args.job, args.import_files, archive=archive,
                             watch=args.watch, seconds=args.seconds, progress=callback)
    summary = dict(status="done" if result["packaged"] else "pending",
                   verified=result["verified"], missing=len(result["missing"]),
                   review=len(result["review"]), warnings=result["warnings"],
                   seconds=round(time.monotonic() - start, 3))
    write(args.job / "status.json", json.dumps({"details": result, **summary}, indent=2).encode())
    report(**summary)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
