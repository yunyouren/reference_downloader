#!/usr/bin/env python3
"""Resume-safe batch downloader for papers listed in a CSV or JSON file.

CSV columns: index,year,title,doi
Only ``title`` is required. DOI takes precedence when present.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from download_paper import (DEFAULT_USER_AGENT, download_paper, get_download_diagnostics,
                            make_session, resolve_doi, resolve_title)
from core.pdf_files import atomic_write_text
from core.version import __version__
from src.lookup import parse_first_author_surname


BATCH_CONFIG_KEYS = {
    "input", "cookies", "output", "timeout", "max_try", "workers",
    "publisher_workers", "publisher_delay", "cache_ttl_days",
}

_INDEX_FIELDS = ("index", "number", "编号", "序号", "id")
_TITLE_FIELDS = ("title", "英文论文题目", "论文题目", "name")
_YEAR_FIELDS = ("year", "年份", "出版年")
_DOI_FIELDS = ("doi", "DOI", "doi号", "DOI号")
_AUTHOR_FIELDS = ("author", "authors", "作者", "第一作者", "surname")


def clean_filename(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*]', "", value)
    return re.sub(r"\s+", " ", value).strip()[:180]


def extract_doi_candidates(urls: list[str]) -> list[str]:
    found = []
    pattern = re.compile(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)
    for url in urls:
        for match in pattern.findall(url):
            doi = match.rstrip(".,;)").lower()
            if doi not in found:
                found.append(doi)
    return found


def load_items(path: Path) -> list[dict[str, str]]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("papers", [])
        if not isinstance(data, list):
            raise ValueError("JSON input must be an array or an object with a 'papers' array")
        rows = data
    else:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
    items: list[dict[str, str]] = []
    for row_number, row in enumerate(rows, 2):
        if not isinstance(row, dict):
            raise ValueError(f"input row {row_number} must be an object")
        item = {str(k): str(v or "") for k, v in row.items()}
        if not any(item.get(field, "").strip() for field in _TITLE_FIELDS):
            raise ValueError(f"input row {row_number} is missing a title")
        items.append(item)
    return _normalise_item_indices(items)


def _first_value(row: dict[str, str], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = row.get(field, "").strip()
        if value:
            return value
    return ""


def _normalise_item_indices(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Ensure every input row has a stable, unique manifest/output index."""
    counts: dict[str, int] = {}
    normalised: list[dict[str, str]] = []
    for position, row in enumerate(items, 1):
        item = dict(row)
        base = _first_value(item, _INDEX_FIELDS) or str(position)
        counts[base] = counts.get(base, 0) + 1
        item["index"] = base if counts[base] == 1 else f"{base}-{counts[base]}"
        item["title"] = _first_value(item, _TITLE_FIELDS)
        item["year"] = _first_value(item, _YEAR_FIELDS)
        item["doi"] = _first_value(item, _DOI_FIELDS)
        item["author"] = _first_value(item, _AUTHOR_FIELDS)
        normalised.append(item)
    return normalised


def load_batch_config(path: Path) -> dict[str, object]:
    """Load and validate the JSON configuration used by the batch CLI."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ValueError(f"config file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON config {path}: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError("batch config must be a JSON object")
    unknown = sorted(set(data) - BATCH_CONFIG_KEYS)
    if unknown:
        raise ValueError(f"unsupported batch config field(s): {', '.join(unknown)}")
    for key in ("timeout", "max_try", "workers", "publisher_workers"):
        if key in data:
            try:
                data[key] = int(data[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"config field {key} must be an integer") from exc
    for key in ("publisher_delay", "cache_ttl_days"):
        if key in data:
            try:
                data[key] = float(data[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"config field {key} must be a number") from exc
    return data


def validate_batch_options(
    *,
    input_path: Path | str | None,
    timeout: int,
    max_try: int,
    workers: int,
    publisher_workers: int,
    publisher_delay: float,
    cache_ttl_days: float,
    cookies_path: Path | str | None = None,
) -> Path:
    """Validate user-facing batch settings before any network work starts."""
    if not input_path:
        raise ValueError("--input is required, either on the command line or in --config")
    path = Path(input_path)
    if not path.exists():
        raise ValueError(f"input file not found: {path}")
    if not path.is_file():
        raise ValueError(f"input path is not a file: {path}")
    if path.suffix.lower() not in {".csv", ".json"}:
        raise ValueError("input file must be .csv or .json")
    if cookies_path:
        cookie_file = Path(cookies_path)
        if not cookie_file.exists():
            raise ValueError(f"cookie file not found: {cookie_file}")
        if not cookie_file.is_file():
            raise ValueError(f"cookie path is not a file: {cookie_file}")
    if timeout <= 0:
        raise ValueError("timeout must be greater than 0")
    if max_try <= 0:
        raise ValueError("max_try must be greater than 0")
    if workers <= 0 or publisher_workers <= 0:
        raise ValueError("workers and publisher_workers must be greater than 0")
    if publisher_delay < 0:
        raise ValueError("publisher_delay cannot be negative")
    if cache_ttl_days < 0:
        raise ValueError("cache_ttl_days cannot be negative")
    return path


def _cached_candidates(value: object, *, now: float, ttl_days: float) -> list[str] | None:
    """Read both the current cache format and the previous list-only format."""
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if not isinstance(value, dict):
        return None
    raw = value.get("candidates")
    updated_at = value.get("updated_at")
    if not isinstance(raw, list):
        return None
    try:
        age_days = max(0.0, now - float(updated_at)) / 86400.0
    except (TypeError, ValueError):
        return None
    if ttl_days and age_days > ttl_days:
        return None
    return [str(item) for item in raw if str(item).strip()]


def write_manifest(path: Path, rows: list[dict[str, str]]) -> None:
    fields = ["index", "year", "title", "doi", "candidate_dois", "status", "file", "reason", "diagnostics"]
    import io
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, "\ufeff" + handle.getvalue())


def run_batch_download(
    input_path: Path | str,
    *,
    cookies_path: Path | str | None = None,
    output_dir: Path | str = "batch_papers",
    timeout: int = 30,
    max_try: int = 3,
    workers: int = 8,
    publisher_workers: int = 1,
    publisher_delay: float = 1.5,
    cache_ttl_days: float = 30.0,
    progress_callback=None,
    manifest_checkpoint: int | None = None,
) -> int:
    """Run the batch workflow directly and return its process-style status."""
    from types import SimpleNamespace
    input_file = validate_batch_options(
        input_path=input_path,
        timeout=timeout,
        max_try=max_try,
        workers=workers,
        publisher_workers=publisher_workers,
        publisher_delay=publisher_delay,
        cache_ttl_days=cache_ttl_days,
        cookies_path=cookies_path,
    )
    args = SimpleNamespace(
        input=str(input_file), cookies=str(cookies_path) if cookies_path else "",
        output=str(output_dir), timeout=timeout, max_try=max_try, workers=workers,
        publisher_workers=publisher_workers, publisher_delay=publisher_delay,
        cache_ttl_days=cache_ttl_days,
    )

    def emit(message: str) -> None:
        if progress_callback is None:
            print(message)
        else:
            progress_callback(message)

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "download_manifest.csv"
    previous = {}
    if manifest_path.exists():
        with manifest_path.open(newline="", encoding="utf-8-sig") as handle:
            previous = {row.get("index", ""): row for row in csv.DictReader(handle)}
    review_path = output / "doi_review.csv"

    cookie_path = Path(args.cookies) if args.cookies and Path(args.cookies).exists() else None
    cache_path = output / "candidate_cache.json"
    try:
        candidate_cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except (OSError, json.JSONDecodeError):
        candidate_cache = {}
    cache_lock = threading.Lock()
    thread_local = threading.local()
    publisher_gate = threading.Semaphore(max(1, args.publisher_workers))
    publisher_timing = threading.Lock()
    next_publisher_request = [0.0]
    progress_lock = threading.Lock()
    progress_state = {"done": 0, "success": 0, "already_exists": 0, "failed": 0}

    def get_session():
        if not hasattr(thread_local, "session"):
            thread_local.session = make_session(DEFAULT_USER_AGENT, cookie_path)
        return thread_local.session

    def process(raw: dict[str, str]) -> dict[str, str]:
        index = raw.get("index") or raw.get("number") or ""
        title = raw.get("title") or raw.get("英文论文题目") or raw.get("name") or ""
        doi = raw.get("doi", "").strip()
        author = raw.get("surname") or raw.get("author") or raw.get("authors") or raw.get("作者") or ""
        surname = parse_first_author_surname(author)
        try:
            expected_year = int(raw.get("year", "")) if raw.get("year", "").strip() else None
        except ValueError:
            expected_year = None
        row = {"index": index, "year": raw.get("year", ""), "title": title,
               "doi": doi, "candidate_dois": "", "status": "", "file": "", "reason": "", "diagnostics": ""}
        old = previous.get(index)
        old_file = Path(old["file"]) if old and old.get("file") else None
        if old_file and not old_file.is_absolute():
            old_file = output / old_file
        if old and old.get("status") in {"success", "already_exists"} and old_file and old_file.exists():
            row.update(old)
            row["status"] = "already_exists"
            return row
        temp_dir = None
        try:
            cache_key = f"doi:{doi}" if doi else f"title:{title.strip().lower()}"
            with cache_lock:
                candidates = _cached_candidates(
                    candidate_cache.get(cache_key), now=time.time(), ttl_days=args.cache_ttl_days
                )
            if candidates is None:
                session = get_session()
                candidates = resolve_doi(session, doi, "", args.timeout) if doi else resolve_title(session, title, "", args.timeout)
                # Do not cache transient empty results. A failed API request
                # must be retried on the next run.
                if candidates:
                    with cache_lock:
                        candidate_cache[cache_key] = {
                            "candidates": candidates,
                            "updated_at": time.time(),
                            "query": doi or title,
                        }
            if not candidates:
                raise RuntimeError("no download candidates found")
            if not doi:
                row["candidate_dois"] = ";".join(extract_doi_candidates(candidates))
            temp_dir = output / ".tmp" / (
                f"{clean_filename(index or 'item')}_{threading.get_ident()}_{time.time_ns()}"
            )
            temp_dir.mkdir(parents=True, exist_ok=True)
            # DOI and title lookups can run concurrently. Publisher PDF requests
            # are gated separately because IEEE throttles parallel downloads.
            with publisher_gate:
                with publisher_timing:
                    wait = next_publisher_request[0] - time.monotonic()
                    if wait > 0:
                        time.sleep(wait)
                    next_publisher_request[0] = time.monotonic() + max(0.0, args.publisher_delay)
                result = download_paper(get_session(), candidates, temp_dir, args.timeout, args.max_try,
                                        expected_title=title, expected_doi=doi, expected_year=expected_year,
                                        expected_surname=surname)
            if result is None:
                raise RuntimeError("all candidates failed or PDF identity check failed")
            final = output / f"{index}_{clean_filename(title)}.pdf"
            final.parent.mkdir(parents=True, exist_ok=True)
            from core.pdf_files import move_without_overwrite
            published = move_without_overwrite(result, final)
            try:
                manifest_file = str(published.relative_to(output))
            except ValueError:
                manifest_file = str(published)
            row.update(status="success", file=manifest_file)
        except Exception as exc:
            details = get_download_diagnostics()
            codes = {item.get("status_code") for item in details}
            if codes & {"401", "403"}:
                reason = "access_denied: publisher rejected authenticated request"
            elif codes & {"418", "429"}:
                reason = "rate_limited: publisher rejected or throttled request"
            elif details and all(item.get("pdf_header") == "false" for item in details):
                reason = "invalid_pdf: responses were not readable PDFs"
            else:
                reason = f"{type(exc).__name__}: {exc}"
            row.update(status="failed", reason=reason,
                       diagnostics=json.dumps(details, ensure_ascii=False))
        finally:
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)
        return row

    active = load_items(Path(args.input))
    emit(f"batch_progress done=0 total={len(active)} success=0 already_exists=0 failed=0")
    checkpoint_every = manifest_checkpoint or max(1, (len(active) + 255) // 256)
    rows = []
    completed_count = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(process, raw) for raw in active]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            completed_count += 1
            if completed_count % checkpoint_every == 0 or completed_count == len(active):
                write_manifest(manifest_path, rows)
            emit(f"{row['index']}: {row['status']}")
            with progress_lock:
                progress_state["done"] += 1
                if row["status"] in {"success", "already_exists"}:
                    progress_state[row["status"]] += 1
                else:
                    progress_state["failed"] += 1
                progress = dict(progress_state)
            emit(
                "batch_progress "
                f"done={progress['done']} total={len(active)} "
                f"success={progress['success']} "
                f"already_exists={progress['already_exists']} failed={progress['failed']}"
            )
    atomic_write_text(cache_path, json.dumps(candidate_cache, ensure_ascii=False, indent=2))
    write_manifest(manifest_path, rows)
    review_rows = [row for row in rows if not row.get("doi")]
    with review_path.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["index", "year", "title", "candidate_dois", "status", "reason", "manual_review"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in review_rows:
            review = dict(row)
            review["manual_review"] = "yes"
            writer.writerow(review)
    shutil.rmtree(output / ".tmp", ignore_errors=True)
    return 0 if all(r["status"] in {"success", "already_exists"} for r in rows) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Resume-safe batch paper downloader")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="JSON batch configuration")
    parser.add_argument("--input", help="CSV or JSON paper list")
    parser.add_argument("--cookies")
    parser.add_argument("--output", default="batch_papers")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--max-try", type=int, default=3)
    parser.add_argument("--workers", type=int, default=16, help="Concurrent papers (default: 16)")
    parser.add_argument("--publisher-workers", type=int, default=1, help="Concurrent publisher PDF downloads")
    parser.add_argument("--publisher-delay", type=float, default=0.5, help="Seconds between publisher PDF downloads")
    parser.add_argument("--cache-ttl-days", type=float, default=30.0,
                        help="Days to reuse successful lookup candidates (0 disables expiry)")
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config")
    config_args, _ = config_parser.parse_known_args()
    if config_args.config:
        config_path = Path(config_args.config)
        config = load_batch_config(config_path)
        for key in ("input", "cookies", "output"):
            value = config.get(key)
            if value and not Path(str(value)).is_absolute():
                config[key] = str(config_path.parent / str(value))
        parser.set_defaults(**config)
    args = parser.parse_args()
    try:
        validate_batch_options(
            input_path=args.input,
            timeout=args.timeout,
            max_try=args.max_try,
            workers=args.workers,
            publisher_workers=args.publisher_workers,
            publisher_delay=args.publisher_delay,
            cache_ttl_days=args.cache_ttl_days,
            cookies_path=args.cookies,
        )
    except ValueError as exc:
        parser.error(str(exc))
    try:
        return run_batch_download(args.input, cookies_path=args.cookies, output_dir=args.output,
                                  timeout=args.timeout, max_try=args.max_try, workers=args.workers,
                                  publisher_workers=args.publisher_workers, publisher_delay=args.publisher_delay,
                                  cache_ttl_days=args.cache_ttl_days)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
