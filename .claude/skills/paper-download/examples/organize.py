"""Reconcile IEEE PDFs and ZIPs against a selected CSV. Use a dedicated output directory."""
import argparse
import csv
import html
import io
import json
import os
import re
import subprocess
import tempfile
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

LIMIT = 96 * 1024 * 1024


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        fp.write(data)
    temp = Path(fp.name)
    try:
        for attempt in range(6):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * 2 ** attempt)
    finally:
        temp.unlink(missing_ok=True)


def key(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalnum())


def filename(title, used):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", title).strip().rstrip(". ")
    if not stem:
        raise ValueError("Empty filename")
    if re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", stem):
        stem = "_" + stem
    for i in range(1, 10000):
        suffix = ("" if i == 1 else f" ({i})") + ".pdf"
        short = stem
        while max(len((short + suffix).encode()), len((short + suffix).encode("utf-16-le")) // 2) > 255:
            short = short[:-1]
        name = short.rstrip(". ") + suffix
        if name.casefold() not in used:
            used.add(name.casefold())
            return name
    raise ValueError("Too many filename collisions")


def load(path):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for i, raw in enumerate(csv.DictReader(stream), 1):
            r = {k.lower(): (v or "").strip() for k, v in raw.items() if k}
            doi = re.sub(r"^https?://(?:dx\.)?doi.org/", "", r.get("doi", "").lower())
            if not re.fullmatch(r"10\.\d{4,9}/\S+", doi) or not key(r.get("title", "")):
                raise ValueError(f"Check DOI and title at row {i}")
            if doi in result:
                if key(result[doi]["title"]) != key(r["title"]):
                    raise ValueError(f"Conflicting titles at row {i}")
                continue
            number = re.fullmatch(r"https?://ieeexplore\.ieee\.org/document/(\d+)/?", r.get("ieee", ""))
            result[doi] = dict(index=r.get("index") or str(i), title=r["title"], doi=doi,
                               author=r.get("author", ""), authors=r.get("authors", ""), pages=r.get("pages", ""),
                               IEEE="https://ieeexplore.ieee.org/document/" + number[1] if number else "")
    if not result or len({r["index"] for r in result.values()}) != len(result):
        raise ValueError("Expected a nonempty selection with unique indices")
    return result


def payloads(source):
    if source.is_symlink() or not source.is_file():
        raise ValueError("Expected a regular file")
    if source.suffix.lower() == ".pdf":
        if source.stat().st_size > LIMIT:
            raise ValueError("Oversize PDF")
        yield source.read_bytes()
    elif source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            docs = [m for m in archive.infolist() if m.filename.lower().endswith(".pdf")]
            if len(docs) > 200 or sum(m.file_size for m in docs) > 512 * 1024 * 1024:
                raise ValueError("Oversize archive")
            for member in docs:
                if member.file_size > LIMIT or member.flag_bits & 1:
                    raise ValueError("Oversize or encrypted member")
                # Member names are never used as output paths.
                yield archive.read(member)
    else:
        raise ValueError("Expected PDF or ZIP")


def probe(data, rows):
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        return "", "invalid"
    try:
        def read(command):
            return subprocess.run(command, input=data, capture_output=True, check=True,
                                  timeout=10).stdout.decode("utf8", errors="replace")
        page = unicodedata.normalize("NFKC", read(["pdftotext", "-layout", "-f", "1", "-l", "1", "-", "-"]))
        labels = re.findall(r"(?im)^\s*(?:Digital Object Identifier|Publisher Item Identifier|DOI:?)\s+(10\.\d{4,9}/[\w.-]+)", page)
        unique = {s.lower().rstrip(".") for s in labels}
        if len(unique) != 1:
            return "", "review"
        doi = unique.pop()
        if doi not in rows:
            return "", "outside"
        row = rows[doi]
        heading = re.split(r"(?i)\b(?:abstract|references)\b", page[:1900])[0]
        if key(row["title"]) not in key(heading):
            return doi, "title"
        author = key(row["author"])
        if author and author not in key(heading).split(key(row["title"]), 1)[1]:
            plain = read(["pdftotext", "-f", "1", "-l", "1", "-", "-"])
            byline = key(re.split(r"(?i)\babstract\b", plain[:1500])[0]).partition(key(row["title"]))[2]
            if author not in byline:
                return doi, "author"
        span = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", row["pages"])
        if span:
            count = re.search(r"(?m)^Pages:\s+(\d+)", read(["pdfinfo", "-"]))
            if not count or int(count[1]) != int(span[2]) - int(span[1]) + 1 or span[1] not in page[:450]:
                return doi, "pages"
        return doi, "ok"
    except (OSError, subprocess.SubprocessError):
        return "", "reader"


def table(rows, fields):
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue().encode("utf-8-sig")


def bundle(path, rows, folder, manifest):
    if path.exists():
        raise FileExistsError(path)
    page = ['<!doctype html><meta charset="utf-8"><title>论文目录</title>',
            '<style>body{max-width:940px;margin:3em auto;font:16px/1.6 system-ui;color:#17344d}'
            'article{border-bottom:1px solid #ddd;padding:1em 0}a{color:#08666a}input{padding:10px;width:95%}</style>',
            f'<h1>论文目录 · {len(rows)} 篇</h1><input type="search" placeholder="搜索题名、作者、DOI">']
    for row in rows:
        page.append(f'<article><a href="{quote(row["file"])}">{html.escape(row["title"])}</a><br>'
                    f'<small>{html.escape(row["authors"] or row["author"])} · {html.escape(row["pages"])} · '
                    f'<a href="https://doi.org/{quote(row["doi"])}">{html.escape(row["doi"])}</a></small></article>')
    page.append('<script>document.querySelector("input").oninput=function(){for(const a of '
                'document.querySelectorAll("article"))a.hidden=!a.textContent.toLowerCase().includes('
                'this.value.trim().toLowerCase())}</script>')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        temp = Path(tmp) / "package.zip"
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            archive.writestr("浏览论文.html", "\n".join(page).encode())
            archive.writestr("论文目录.csv", manifest)
            for row in rows:
                archive.write(folder / row["file"], row["file"])
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip() or len(archive.namelist()) != len(rows) + 2:
                raise ValueError("Archive verification failed")
        if os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)


def observe(folder, seconds, titles, ready=None):
    def scan():
        result = {}
        for path in folder.iterdir():
            if path.is_symlink() or path.suffix.lower() not in (".pdf", ".zip"):
                continue
            if path.suffix.lower() == ".zip":
                if not path.name.lower().startswith("bulk-download"):
                    continue
            elif key(re.sub(r"\s*\(\d+\)$", "", path.stem)) not in titles:
                continue
            try:
                stat = path.stat()
                result[path] = stat.st_size, stat.st_mtime_ns
            except FileNotFoundError:
                pass
        return result

    previous = scan()
    ignored = set(previous)
    deadline = time.monotonic() + seconds
    print(json.dumps({"status": "ready", "seconds": seconds}), flush=True)
    if ready:
        ready()
    while time.monotonic() < deadline:
        time.sleep(min(1, max(0, deadline - time.monotonic())))
        current = scan()
        for path, stamp in current.items():
            if path not in ignored and previous.get(path) == stamp and stamp[0]:
                if any(Path(str(path) + ext).exists() for ext in (".fdmdownload", ".crdownload", ".part")):
                    continue
                ignored.add(path)
                yield path
        previous = current


def plan(missing, attempted, delivered, seconds):
    # Switch to individual links when the last batch was incomplete or slow.
    if not missing:
        return "review"
    if missing < 5 or (attempted and (delivered < attempted or seconds > 90)):
        return "single"
    return "batch"


def organize(selection, output, sources, archive=None, watch=None, seconds=240, attempted=0, batch=None, progress=None):
    start = time.monotonic()
    rows = load(selection)
    requested = set(load(batch)) if batch else set()
    if requested - rows.keys():
        raise ValueError("Batch contains DOI outside selection")
    folder = output / "PDF"
    if folder.is_symlink() or output.is_symlink():
        raise ValueError("Unsafe output folder")
    folder.mkdir(exist_ok=True, parents=True)
    used = {p.name.casefold() for p in folder.iterdir()}
    found, issues = {}, []
    fields = [*next(iter(rows.values())), "file", "status"]

    def inputs(paths, existing=False):
        for path in paths:
            try:
                for data in payloads(path):
                    yield path, existing, data
            except (ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as error:
                issues.append([path.name, "", type(error).__name__])

    def save(job):
        path, existing, data, task = job
        doi, state = task.result()
        if state != "ok":
            if state != "outside":
                issues.append([path.name, doi, state])
            return
        if doi in found:
            return
        if existing:
            name = path.name
        else:
            name = filename(rows[doi]["title"], used)
            with (folder / name).open("xb") as stream:
                stream.write(data)
        found[doi] = name

    def consume(paths, existing=False):
        # Bound queued bytes as well as the number of concurrent readers.
        queue = []
        for path, old, data in inputs(paths, existing):
            while queue and (len(queue) >= 4 or sum(len(x[2]) for x in queue) + len(data) > LIMIT):
                save(queue.pop(0))
            queue.append((path, old, data, pool.submit(probe, data, rows)))
        for job in queue:
            save(job)

    def files():
        for source in sources:
            if source.is_dir():
                yield from (p for p in source.iterdir() if p.suffix.lower() in (".zip", ".pdf"))
            else:
                yield source

    with ThreadPoolExecutor(4) as pool:
        consume(folder.glob("*.pdf"), True)
        reused = len(found)
        consume(files())
        started = time.monotonic()
        wanted = requested or set(rows)
        if watch and not wanted.issubset(found):
            titles = {key(rows[doi]["title"]) for doi in wanted - found.keys()}
            def ready():
                if progress:
                    progress(rows, found, issues, "start")

            for path in observe(watch, seconds, titles, ready):
                consume([path])
                if progress:
                    progress(rows, found, issues, path.suffix.lower()[1:])
                else:
                    print(json.dumps({"verified": len(found), "remaining": len(rows) - len(found)}), flush=True)
                if wanted.issubset(found) or (not progress and path.suffix.lower() == ".zip"):
                    break
        if progress:
            progress(rows, found, issues, "finish" if watch else "start")
    finished = time.monotonic()
    review = {doi for _, doi, _ in issues if doi}
    for doi, row in rows.items():
        row["file"] = found.get(doi, "")
        row["status"] = "verified" if doi in found else "review" if doi in review else "missing"
    missing = [r for r in rows.values() if r["status"] == "missing"]
    manifest = table(rows.values(), fields)
    retry = [r for r in missing if not requested or r["doi"] in requested]
    reports = {"download_manifest.csv": manifest, "retry.csv": table(retry, fields),
               "review.json": json.dumps(issues, ensure_ascii=False).encode()}
    for name, data in reports.items():
        write(output / name, data)
    complete = len(found) == len(rows)
    if archive and complete:
        if progress and archive.exists():
            with zipfile.ZipFile(archive) as previous:
                if (previous.read("论文目录.csv") != manifest or previous.testzip()
                        or any(previous.read(name) != (folder / name).read_bytes() for name in found.values())):
                    raise ValueError("Existing papers.zip differs from verified files")
        else:
            bundle(archive, list(rows.values()), folder, manifest)
    elapsed = finished - started
    expected = len(requested) or attempted
    delivered = len(requested.intersection(found)) if requested else len(found) - reused
    mode = "done" if complete else plan(len(missing), expected, delivered, elapsed)
    if issues and not complete:
        mode = "review"
    return dict(batch_missing=[r["index"] for r in retry] if requested else None,
                verified=len(found), reused=reused, missing=[r["index"] for r in missing],
                review=[r["index"] for r in rows.values() if r["status"] == "review"],
                warnings=len(issues), next_mode=mode, packaged=bool(archive and complete),
                scan_s=round(started - start, 3), observe_s=round(elapsed, 3),
                output_s=round(time.monotonic() - finished, 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("selection", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="*", type=Path, help="Task-only ZIP, PDF or directory")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--batch", type=Path, help="CSV of this round only, for targeted retry")
    parser.add_argument("--attempted", type=int, default=0, help="Number of papers requested this round")
    parser.add_argument("--watch", type=Path)
    parser.add_argument("--seconds", type=float, default=240)
    args = parser.parse_args()
    print(json.dumps(organize(**vars(args))))
