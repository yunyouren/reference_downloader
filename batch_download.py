#!/usr/bin/env python3
"""Resume-safe batch downloader for papers listed in a CSV or JSON file.

CSV columns: index,year,title,doi
Only ``title`` is required. DOI takes precedence when present.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import chain, islice
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from download_paper import (
    DEFAULT_USER_AGENT, diagnostic_url, download_paper, get_download_diagnostics, http_failure,
    make_session, reset_download_diagnostics, resolve_doi, resolve_title,
)
from core.document import VERIFICATION_VERSION
from core.pdf_files import atomic_write_text, contained_file, file_sha256, is_readable_pdf, move_without_overwrite
from core.runtime import RunCancelled, RunControl
from core.urls import normalize_doi
from core.verify import assess_pdf
from core.version import __version__
from src.lookup import parse_first_author_surname
from src.models import DomainLimiter


BATCH_CONFIG_KEYS = {
    "input", "cookies", "output", "timeout", "max_try", "workers",
    "publisher_workers", "publisher_delay", "cache_ttl_days", "retries", "unpaywall_email",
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
        for match in pattern.findall(unquote(urlsplit(url).path)):
            doi = match.rstrip(".,;").lower()
            while doi.endswith(")") and doi.count(")") > doi.count("("):
                doi = doi[:-1]
            if doi not in found:
                found.append(doi)
    return found


def load_items(path: Path) -> list[dict[str, str]]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("papers")
        if not isinstance(data, list):
            raise ValueError("JSON input must be an array or an object with a 'papers' array")
        rows = data
    else:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames and len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError("CSV contains duplicate columns")
            rows = list(reader)
    if not rows:
        raise ValueError("paper list is empty")
    items: list[dict[str, str]] = []
    for row_number, row in enumerate(rows, 2):
        if not isinstance(row, dict):
            raise ValueError(f"input row {row_number} must be an object")
        if None in row:
            raise ValueError(f"input row {row_number} has extra columns. Quote titles containing commas.")
        item = {str(k): str(v if v is not None else "") for k, v in row.items()}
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
    reserved = {_first_value(row, _INDEX_FIELDS) for row in items}
    used = set()
    counts: dict[str, int] = {}
    normalised: list[dict[str, str]] = []
    for position, row in enumerate(items, 1):
        item = dict(row)
        original = _first_value(item, _INDEX_FIELDS)
        base = original or str(position)
        index = base
        if index in used or (not original and index in reserved):
            ordinal = counts.get(base, 1) + 1
            while f"{base}-{ordinal}" in reserved or f"{base}-{ordinal}" in used:
                ordinal += 1
            counts[base] = ordinal
            index = f"{base}-{ordinal}"
        used.add(index)
        item["index"] = index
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
    for key in ("timeout", "max_try", "workers", "publisher_workers", "retries"):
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
    if not math.isfinite(publisher_delay) or publisher_delay < 0:
        raise ValueError("publisher_delay must be finite and nonnegative")
    if not math.isfinite(cache_ttl_days) or cache_ttl_days < 0:
        raise ValueError("cache_ttl_days must be finite and nonnegative")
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
    fields = ["index", "year", "title", "author", "doi", "candidate_dois", "status", "file",
              "file_sha256", "verification_version", "source", "reason", "review_files", "diagnostics"]
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, "\ufeff" + handle.getvalue())


def _write_review(path: Path, rows: list[dict[str, str]]) -> None:
    fields = ["index", "year", "title", "candidate_dois", "status", "reason", "manual_review"]
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        if not row.get("doi"):
            writer.writerow(dict(row, manual_review="yes"))
    atomic_write_text(path, "\ufeff" + handle.getvalue())


def _identity(row: dict[str, str]) -> tuple[str, ...]:
    # Keep numeric distinctions, author and year, even for near-identical titles.
    def norm(field):
        return " ".join((row.get(field) or "").casefold().split())
    return (normalize_doi(row.get("doi") or "").casefold(), norm("title"), norm("year"), norm("author"))


def _expected(row: dict[str, str]) -> dict:
    return dict(expected_title=row["title"], expected_doi=normalize_doi(row["doi"]),
                expected_year=int(row["year"]) if re.fullmatch(r"\d{4}", row["year"]) else None,
                expected_surname=parse_first_author_surname(row["author"]))


def _resume(row: dict[str, str], old: dict[str, str] | None, output: Path) -> bool:
    if not old or old.get("status") not in {"success", "already_exists"} or _identity(row) != _identity(old):
        return False
    path = contained_file(output, old.get("file", ""))
    if not path or path.suffix.lower() != ".pdf" or not is_readable_pdf(path):
        return False
    try:
        digest = file_sha256(path)
    except OSError:
        return False
    if old.get("file_sha256") and old["file_sha256"] != digest:
        return False
    if not old.get("file_sha256") or old.get("verification_version") != str(VERIFICATION_VERSION):
        expected = _expected(row)
        decision = assess_pdf(
            out_file=path, expected_title=row["title"],
            expected_dois=[expected["expected_doi"]] if expected["expected_doi"] else [],
            ref_year=expected["expected_year"], surname=expected["expected_surname"],
            verify_title_threshold=.65, verify_weights=None, source_url=old.get("source") or "")
        if decision.outcome != "downloaded_pdf":
            return False
    row["source"] = diagnostic_url(old.get("source") or "")
    for key in ("candidate_dois", "review_files"):
        row[key] = old.get(key) or ""
    row.update(status="already_exists", file=path.relative_to(output.resolve()).as_posix(),
               file_sha256=digest, verification_version=str(VERIFICATION_VERSION))
    return True


def _failure_reason(details: list[dict[str, str]]) -> str:
    reason = http_failure(details)
    if reason:
        return {
            "publisher_denied_access": "access_denied: check login and full-text permission",
            "login_page_returned": "login_page: sign in again and check full-text permission",
            "publisher_rate_limited": "rate_limited: wait before retrying",
            "publisher_unavailable": "publisher_unavailable: try later",
            "network_error": "network_error: check connection and retry",
            "not_found": "not_found: check DOI or try another source",
        }[reason]
    if not details:
        return "no download candidates found"
    if any(r.get("outcome") for r in details):
        return "identity_check_failed: no confirmed main text"
    return "invalid_pdf: no readable full PDF received"


def _record_attempts(row: dict[str, str], output: Path) -> None:
    details = get_download_diagnostics()
    if details:
        row["diagnostics"] = json.dumps(details, ensure_ascii=False)
        row["source"] = details[-1].get("final_url") or details[-1].get("url", "")
    retained = [item for item in details if item.get("retained")]
    if retained:
        row["review_files"] = json.dumps([item["retained"] for item in retained], ensure_ascii=False)
    if row["status"] == "success":
        return
    pending = next((item for item in retained if item["outcome"] == "needs_review"), None)
    if pending:
        path = output / pending["retained"]
        row.update(status="needs_review", file=pending["retained"], file_sha256=file_sha256(path),
                   source=pending.get("final_url", ""), reason=pending["reason"])
    elif row["status"] == "failed" and not row.get("reason"):
        row["reason"] = _failure_reason(details)


def _reusable_url(url: str) -> bool:
    # Avoid saving expiring signatures, embedded credentials or session data.
    try:
        parts = urlsplit(url)
        return (parts.scheme in {"http", "https"} and bool(parts.hostname)
                and not parts.username and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        return False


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
    cancel_event: threading.Event | None = None,
    retries: int = 2,
    unpaywall_email: str = "",
) -> int:
    """Run CSV/JSON downloads. Exit 0 when verified, 1 if incomplete, 130 on stop."""
    input_file = validate_batch_options(
        input_path=input_path, timeout=timeout, max_try=max_try, workers=workers,
        publisher_workers=publisher_workers, publisher_delay=publisher_delay,
        cache_ttl_days=cache_ttl_days, cookies_path=cookies_path,
    )
    active = load_items(input_file)
    control = RunControl(cancel_event, progress_callback)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "download_manifest.csv"
    cache_path = output / "candidate_cache.json"
    review_path = output / "doi_review.csv"
    destinations = {p.resolve() for p in (manifest_path, cache_path, review_path)}
    if input_file.resolve() in destinations or (cookies_path and Path(cookies_path).resolve() in destinations):
        raise ValueError("Choose a different output directory to protect the input files")
    if retries < 0 or (manifest_checkpoint is not None and manifest_checkpoint < 1):
        raise ValueError("retries must be nonnegative and manifest_checkpoint must be positive")
    previous = {}
    if manifest_path.exists():
        with manifest_path.open(newline="", encoding="utf-8-sig") as handle:
            for old in csv.DictReader(handle):
                if old.get("status") in {"success", "already_exists"} and old.get("file"):
                    previous.setdefault(_identity(old), {}).setdefault(old["file"], old)
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    candidate_cache = cache if isinstance(cache, dict) else {}
    cache_lock = threading.Lock()
    local = threading.local()
    sessions = []
    publisher_gate = DomainLimiter(publisher_workers, round(publisher_delay * 1000))
    domains = DomainLimiter(publisher_workers, round(publisher_delay * 1000))
    apis = DomainLimiter(min(workers, 3), 100)

    def get_session():
        if not hasattr(local, "session"):
            local.session = make_session(
                DEFAULT_USER_AGENT, Path(cookies_path) if cookies_path else None,
                control=control, domain_limiter=domains, api_limiter=apis)
            sessions.append(local.session)
        return local.session

    def process(row: dict[str, str]) -> dict[str, str]:
        reset_download_diagnostics()
        doi, title, year, author = _identity(row)
        cache_key = f"doi:{doi}" if doi else f"title:{title}"
        if not doi and (year or author):
            cache_key = "citation:" + json.dumps([title, year, author], ensure_ascii=False)
        attempted = []
        with cache_lock:
            cached = _cached_candidates(candidate_cache.get(cache_key), now=time.time(), ttl_days=cache_ttl_days)

        def candidates():
            # A cached URL is a hint. If it fails, continue discovery within the same budget.
            for url in cached or ():
                if _reusable_url(url) and url not in attempted:
                    attempted.append(url)
                    yield url
            control.check()
            session = get_session()
            if doi:
                urls = resolve_doi(session, row["doi"], unpaywall_email, timeout)
            else:
                urls = resolve_title(session, row["title"], unpaywall_email, timeout,
                                     lazy=True, control=control)
            for url in urls:
                control.check()
                if url and url not in attempted:
                    attempted.append(url)
                    yield url

        try:
            control.check()
            choices = islice(candidates(), max_try)
            first = next(choices, None)
            if first is None:
                row["status"] = "failed"
            else:
                stem = f"{clean_filename(row['index'])[:36]}_{clean_filename(row['title'])}"
                with TemporaryDirectory(prefix=".batch-", dir=output) as folder:
                    result = download_paper(
                        get_session(), chain([first], choices), Path(folder), timeout, max_try,
                        **_expected(row), retries=retries, control=control, publisher_gate=publisher_gate,
                        review_root=output, review_stem=stem)
                    if result is None:
                        row["status"] = "failed"
                    else:
                        digest = file_sha256(result)
                        published = move_without_overwrite(result, output / f"{stem}.pdf")
                        row.update(status="success", file=published.relative_to(output).as_posix(),
                                   file_sha256=digest, verification_version=str(VERIFICATION_VERSION))
        except RunCancelled:
            row.update(status="not_attempted", reason="cancelled")
        except Exception as exc:
            # A request exception can contain signed URLs. Retain a safe error class.
            row.update(status="failed", reason=f"{type(exc).__name__}: download or file operation failed")
        if not doi:
            row["candidate_dois"] = ";".join(extract_doi_candidates(attempted))
        _record_attempts(row, output)
        with cache_lock:
            if row["status"] == "success" and attempted and _reusable_url(attempted[-1]):
                if not cached or attempted[-1] not in cached:
                    candidate_cache[cache_key] = {"candidates": [attempted[-1]], "updated_at": time.time()}
            elif row["status"] != "not_attempted":
                candidate_cache.pop(cache_key, None)
        return row

    rows = [dict(index=raw["index"], title=raw["title"], year=raw["year"], author=raw["author"],
                 doi=normalize_doi(raw["doi"]), status="not_attempted", reason="", file="", diagnostics="")
            for raw in active]
    counts = dict(success=0, already_exists=0, failed=0, needs_review=0)
    done = 0

    def progress():
        detail = " ".join(f"{name}={n}" for name, n in counts.items())
        control.emit(f"batch_progress done={done} total={len(rows)} {detail}")

    progress()
    # Verify existing files before the first checkpoint can replace prior results.
    groups = {}
    verified = {}
    for row in rows:
        if control.event.is_set():
            return 130
        key = _identity(row)
        if key not in groups:
            # Changes in input order or numbering do not change a paper's
            # identity. Check each distinct path at most once per identity.
            for old in previous.get(key, {}).values():
                if _resume(row, old, output):
                    verified[key] = row
                    break
        groups.setdefault(key, []).append(row)

    checkpoint_every = manifest_checkpoint or max(1, (len(rows) + 63) // 64)
    last_checkpoint = 0
    last_saved = time.monotonic()

    def finish(group, result, *, resumed=False):
        nonlocal done, last_checkpoint, last_saved
        for pos, item in enumerate(group):
            # Keep each input row and its original identifying fields.
            for name, value in result.items():
                if name not in {"index", "year", "title", "doi", "author"}:
                    item[name] = value
            if pos and item["status"] == "success":
                item["status"] = "already_exists"
            if item["status"] in counts:
                counts[item["status"]] += 1
                done += 1
            control.emit(f"{item['index']}: {item['status']}")
        if resumed:
            last_checkpoint = done
        elif done < len(rows) and (done - last_checkpoint >= checkpoint_every
                                   or time.monotonic() - last_saved >= 5.0):
            write_manifest(manifest_path, rows)
            last_checkpoint = done
            last_saved = time.monotonic()
        progress()

    for key, result in verified.items():
        finish(groups.pop(key), result, resumed=True)
    remaining = iter(groups.values())
    pending = {}
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            try:
                while True:
                    while len(pending) < workers and not control.event.is_set():
                        group = next(remaining, None)
                        if group is None:
                            break
                        pending[pool.submit(process, group[0].copy())] = group
                    if not pending:
                        break
                    ready, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in ready:
                        finish(pending.pop(future), future.result())
            except KeyboardInterrupt:
                # Signal before executor shutdown, so a worker waiting on
                # Retry-After can exit immediately. Keep already published PDFs.
                control.event.set()
                for future, group in pending.items():
                    if not future.cancel():
                        finish(group, future.result())
    finally:
        for session in sessions:
            session.close()
        write_manifest(manifest_path, rows)
        _write_review(review_path, rows)
        with cache_lock:
            stable = {key: value for key, value in candidate_cache.items()
                      if (urls := _cached_candidates(value, now=time.time(), ttl_days=cache_ttl_days))
                      and all(_reusable_url(url) for url in urls)}
        atomic_write_text(cache_path, json.dumps(stable, ensure_ascii=False, indent=2))
    if control.event.is_set():
        return 130
    return 0 if all(row["status"] in {"success", "already_exists"} for row in rows) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Resume-safe batch paper downloader")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="JSON batch configuration")
    parser.add_argument("--input", help="CSV or JSON paper list")
    parser.add_argument("--cookies")
    parser.add_argument("--output", default="batch_papers")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--max-try", type=int, default=3, help="Maximum distinct candidate URLs per paper")
    parser.add_argument("--retries", type=int, default=2, help="Retries per candidate on transient failures")
    parser.add_argument("--unpaywall-email", default="", help="Enable Unpaywall using this contact address")
    parser.add_argument("--workers", type=int, default=16, help="Concurrent papers (default: 16)")
    parser.add_argument("--publisher-workers", type=int, default=1, help="Concurrent publisher PDF downloads")
    parser.add_argument("--publisher-delay", type=float, default=0.5, help="Seconds between publisher PDF downloads")
    parser.add_argument("--cache-ttl-days", type=float, default=30.0,
                        help="Days to reuse successful lookup candidates (0 disables expiry)")
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config")
    config_args, _ = config_parser.parse_known_args()
    if config_args.config and not any(arg in {"-h", "--help", "--version"} for arg in sys.argv[1:]):
        config_path = Path(config_args.config)
        try:
            config = load_batch_config(config_path)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        for key in ("input", "cookies", "output"):
            value = config.get(key)
            if value and not Path(str(value)).is_absolute():
                config[key] = str(config_path.parent / str(value))
        parser.set_defaults(**config)
    args = parser.parse_args()
    try:
        return run_batch_download(args.input, cookies_path=args.cookies, output_dir=args.output,
                                  timeout=args.timeout, max_try=args.max_try, workers=args.workers,
                                  publisher_workers=args.publisher_workers, publisher_delay=args.publisher_delay,
                                  cache_ttl_days=args.cache_ttl_days, retries=args.retries,
                                  unpaywall_email=args.unpaywall_email)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
