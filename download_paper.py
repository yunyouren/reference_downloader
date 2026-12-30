#!/usr/bin/env python3
"""
Download a single paper by DOI, title, or URL — no reference list needed.

Usage:
    python download_paper.py --doi 10.1007/s11071-021-06487-3
    python download_paper.py --title "Neural ODE for power converter modeling"
    python download_paper.py --url https://arxiv.org/pdf/2301.00001.pdf
    python download_paper.py --doi 10.1007/xxx --cookies cookies.txt --output ./pdfs
"""

from __future__ import annotations

import argparse
import re
import sys
import threading
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterable, Iterator
from urllib.parse import urlparse, quote

import requests

# Reuse existing infrastructure where available
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src._doi_templates import build_doi_candidate
from src.lookup import (
    lookup_unpaywall,
    lookup_arxiv_pdf_urls_by_title,
    lookup_semanticscholar_pdf_urls_by_title,
    lookup_openalex_pdf_urls_by_title,
    lookup_unpaywall_by_title,
    lookup_europepmc_pdf_urls_by_title,
    lookup_biorxiv_pdf_urls_by_title,
    lookup_crossref_doi_urls_by_title,
    unique_preserve_order,
)
from src.downloader import load_cookies_txt, make_session as make_download_session, merge_cookie_jars
from core.pdf_files import file_sha256, is_readable_pdf, move_without_overwrite
from core.verify import sanitize_filename_component
from core.verify import assess_pdf
from core.runtime import RunCancelled, RunControl
from core.http import parse_retry_after_seconds
from core.urls import normalize_doi
from core.html import extract_ieee_arnumber, extract_ieee_pdf_url
from core.version import __version__


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
_download_diagnostics = threading.local()


def get_download_diagnostics() -> list[dict[str, str]]:
    """Return diagnostics for the most recent download attempt in this thread."""
    return list(getattr(_download_diagnostics, "rows", []))


def reset_download_diagnostics() -> None:
    _download_diagnostics.rows = []


def diagnostic_url(url: str) -> str:
    """Do not persist signed query strings, fragments or user information."""
    try:
        parts = urlparse(url)
        host = parts.netloc.rsplit("@", 1)[-1]
        return parts._replace(netloc=host, params="", query="", fragment="").geturl()
    except ValueError:
        return ""


def http_failure(rows: list[dict[str, str]]) -> str:
    """Classify publisher replies before treating a body as a login/error page."""
    codes = {str(row.get("status_code", "")) for row in rows}
    if codes & {"401", "403"}:
        return "publisher_denied_access"
    if codes & {"418", "429"}:
        return "publisher_rate_limited"
    if any(code.startswith("5") for code in codes):
        return "publisher_unavailable"
    if codes & {"408", "425"} or any(row.get("error") for row in rows):
        return "network_error"
    if codes & {"404", "410"}:
        return "not_found"
    if any(re.search(r"(?:/|\.)(?:login|log-in|signin|sign-in|authenticate)(?:[./]|$)",
                     row.get("final_url") or "", flags=re.I) for row in rows):
        return "login_page_returned"
    return ""


def _retry_delay(last: dict[str, str], attempt: int) -> float | None:
    code = last.get("status_code", "")
    if not (last.get("error") or code in {"408", "425", "429"} or code.startswith("5")):
        return None
    server = parse_retry_after_seconds(last.get("retry_after", ""))
    return max(float(2 ** attempt), server or 0.0)


def make_session(user_agent: str, cookies_path: Path | None = None, *,
                 control=None, domain_limiter=None, api_limiter=None) -> requests.Session:
    jar = load_cookies_txt(cookies_path) if cookies_path else None
    return make_download_session(pool_size=16, user_agent=user_agent,
                                 cookies_jar=merge_cookie_jars(jar, None), control=control,
                                 domain_limiter=domain_limiter, api_limiter=api_limiter)


def _try_fetch_pdf(
    session: requests.Session,
    url: str,
    timeout: int,
    *, diagnostics: list[dict[str, str]] | None = None,
) -> tuple[bytes | None, str, str]:
    """Accept only structurally readable PDFs, never trust a suffix or MIME type."""
    if diagnostics is None:
        diagnostics = []
    _download_diagnostics.rows = diagnostics

    def fetch(candidate_url: str) -> tuple[bytes | None, str, str, bytes]:
        resp = None
        try:
            headers = {}
            parsed = urlparse(candidate_url)
            if (parsed.hostname or "").lower() == "ieeexplore.ieee.org":
                headers = {
                    "Accept": "application/pdf,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                }
                if candidate_url != url:
                    headers["Referer"] = url
            resp = session.get(candidate_url, timeout=timeout, stream=True,
                               allow_redirects=True, headers=headers)
            ct = (resp.headers.get("content-type") or "").lower()
            final_url = resp.url or candidate_url
            row = {
                "url": diagnostic_url(candidate_url),
                "final_url": diagnostic_url(final_url),
                "status_code": str(resp.status_code),
                "content_type": ct,
                "pdf_header": "false",
            }
            diagnostics.append(row)
            retry_after = resp.headers.get("retry-after")
            if retry_after:
                row["retry_after"] = retry_after
            if not resp.ok or resp.status_code != 200 or resp.headers.get("content-range"):
                return None, final_url, ct, b""
            content = resp.content
            # requests returns decoded content. Content-Length applies to the
            # transfer representation, so compare only uncompressed bodies.
            length = resp.headers.get("content-length")
            encoding = (resp.headers.get("content-encoding") or "identity").lower()
            if length and encoding == "identity" and (not length.isdigit() or len(content) != int(length)):
                row["error"] = "incomplete_response"
                return None, final_url, ct, b""
            if is_readable_pdf(content):
                row["pdf_header"] = "true"
                return content, final_url, ct, content
            return None, final_url, ct, content
        except requests.RequestException as exc:
            diagnostics.append({"url": diagnostic_url(candidate_url), "status_code": "", "error": type(exc).__name__})
            return None, "", "", b""
        finally:
            if resp is not None:
                resp.close()

    content, final_url, content_type, body = fetch(url)
    if content is not None:
        return content, final_url, content_type

    arnumber = extract_ieee_arnumber(final_url or url)
    if arnumber and body:
        direct_pdf_url = extract_ieee_pdf_url(
            body.decode("utf-8", errors="ignore"),
            base_url=final_url or url,
            arnumber=arnumber,
        )
        if direct_pdf_url and direct_pdf_url not in {url, final_url}:
            content, direct_final_url, direct_content_type, _ = fetch(direct_pdf_url)
            if content is not None:
                return content, direct_final_url, direct_content_type

        # IEEE sometimes omits the download URL from the HTML while accepting
        # the browser-style stampPDF endpoint for the same document.
        ieee_host = (urlparse(final_url or url).hostname or "").lower()
        if ieee_host == "ieeexplore.ieee.org" and not http_failure(diagnostics[-1:]):
            stamp_url = f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?arnumber={arnumber}"
            if stamp_url in {url, direct_pdf_url, final_url}:
                return None, "", ""
            content, stamp_final_url, stamp_content_type, _ = fetch(stamp_url)
            if content is not None:
                return content, stamp_final_url, stamp_content_type

    return None, "", ""


def _resolve_filename(url: str, content_type: str | None = None) -> str:
    """Derive a clean filename from URL or Content-Disposition header."""
    path = urlparse(url).path
    name = Path(path).name
    if name and name.lower().endswith(".pdf"):
        return (sanitize_filename_component(name[:-4]) or "paper") + ".pdf"
    if content_type and "application/pdf" in content_type.lower():
        return "paper.pdf"
    return "paper.pdf"


def resolve_doi(session: requests.Session, doi: str, email: str, timeout: int) -> list[str]:
    """Resolve a DOI to candidate PDF URLs."""
    doi = normalize_doi(doi)
    urls: list[str] = []

    # 1. Direct publisher template
    direct = build_doi_candidate(doi)
    if direct:
        urls.append(direct)

    # 2. Unpaywall OA
    oa = lookup_unpaywall(session, doi, email=email, timeout=timeout) if email else None
    if oa:
        urls.append(oa)

    # 3. Generic DOI resolution (doi.org)
    urls.append(f"https://doi.org/{quote(doi, safe='')}")

    return unique_preserve_order(urls)


def _title_candidates(session, title: str, email: str, timeout: int,
                      control: RunControl) -> Iterator[str]:
    """Stop calling metadata services as soon as a verified paper is found."""
    sources = [
        lookup_crossref_doi_urls_by_title,
        lookup_arxiv_pdf_urls_by_title,
        lookup_semanticscholar_pdf_urls_by_title,
        lookup_openalex_pdf_urls_by_title,
    ]
    if email:
        sources.append(lookup_unpaywall_by_title)
    sources.extend([lookup_europepmc_pdf_urls_by_title, lookup_biorxiv_pdf_urls_by_title])
    seen = set()
    alternatives = []
    for lookup in sources:
        kwargs = {"email": email} if lookup is lookup_unpaywall_by_title else {}
        for attempt in range(2):
            control.check()
            try:
                urls = lookup(session, title, timeout=timeout, **kwargs)
            except RunCancelled:
                raise
            except (requests.RequestException, ValueError, OSError):
                if attempt == 0:
                    control.wait(0.4)
                continue
            # Give other sources a chance before spending a small candidate
            # budget on several similar titles from the same search.
            yielded = False
            for url in urls:
                if url and url not in seen:
                    seen.add(url)
                    if yielded:
                        alternatives.append(url)
                    else:
                        yielded = True
                        yield url
            break
    yield from alternatives


def resolve_title(session: requests.Session, title: str, email: str, timeout: int,
                  *, lazy: bool = False, control: RunControl | None = None) -> Iterable[str]:
    urls = _title_candidates(session, title, email, timeout, control or RunControl())
    return urls if lazy else list(urls)


def _retain_for_review(path: Path, folder: Path, stem: str) -> Path:
    digest = file_sha256(path)
    target = folder / f"{stem}_{digest[:12]}.pdf"
    if target.is_file() and file_sha256(target) == digest:
        return target
    return move_without_overwrite(path, target)


def download_paper(
    session: requests.Session,
    candidates: Iterable[str],
    output_dir: Path,
    timeout: int,
    max_try: int = 5,
    *, expected_title: str = "", expected_doi: str = "", expected_year: int | None = None,
    expected_surname: str = "", control: RunControl | None = None, retries: int = 2,
    review_root: Path | None = None, review_stem: str = "", publisher_gate=None,
) -> Path | None:
    """Keep failed attempts and retained candidates separate from verified files."""
    control = control or RunControl()
    root = review_root or output_dir
    diagnostics: list[dict[str, str]] = []
    _download_diagnostics.rows = diagnostics
    selected = islice(candidates, max_try) if max_try > 0 else candidates
    for tried, url in enumerate(selected, 1):
        control.check()
        if tried > 1 and publisher_gate is None:
            control.wait(0.3)
        control.emit(f"  [{tried}] Trying: {diagnostic_url(url)[:100]}")
        for retry in range(retries + 1):
            control.check()
            slot = publisher_gate.acquire("publisher", control.event) if publisher_gate else None
            try:
                content, final_url, content_type = _try_fetch_pdf(
                    session, url, timeout, diagnostics=diagnostics)
            finally:
                if publisher_gate:
                    publisher_gate.release(slot)
            last = diagnostics[-1]
            if content is None:
                delay = _retry_delay(last, retry)
                if retry >= retries or delay is None:
                    break
                control.wait(delay)
                continue
            # The very same bytes passed structural validation in _try_fetch_pdf.
            # Inspect their identity before publishing any file to the user.
            filename = _resolve_filename(final_url, content_type)
            output_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=output_dir, prefix=".paper-") as directory:
                staged = Path(directory) / filename
                staged.write_bytes(content)
                decision = assess_pdf(
                    out_file=staged, expected_title=expected_title,
                    expected_dois=[expected_doi] if expected_doi else [], ref_year=expected_year,
                    surname=expected_surname, verify_title_threshold=.65, verify_weights=None,
                    check_identity=bool(expected_title or expected_doi), source_url=final_url)
                last.update(outcome=decision.outcome, reason=decision.reason)
                if decision.outcome == "downloaded_pdf":
                    published = move_without_overwrite(staged, output_dir / filename)
                    if review_root is None:
                        control.emit(f"  -> Saved: {published}")
                    return published
                folder = "review_pdfs" if decision.outcome == "needs_review" else "rejected_pdfs"
                retained = _retain_for_review(staged, root / folder, review_stem or staged.stem)
                last["retained"] = retained.relative_to(root).as_posix()
                control.emit(f"  -> Not confirmed as main text ({decision.reason}): {retained}")
            break
    return None


def main():
    parser = argparse.ArgumentParser(description="Download a single paper by DOI, title, or URL")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--doi", help="Paper DOI (e.g. 10.1007/s11071-021-06487-3)")
    group.add_argument("--title", help="Paper title for search")
    group.add_argument("--url", help="Direct PDF or landing page URL")
    parser.add_argument("--output", "-o", default="downloaded_paper", help="Output directory (default: downloaded_paper/)")
    parser.add_argument("--cookies", help="Netscape cookies.txt for authenticated access")
    parser.add_argument("--unpaywall-email", default="", help="Email for Unpaywall API (recommended)")
    parser.add_argument("--timeout", type=int, default=20, help="HTTP timeout seconds")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help="HTTP User-Agent")
    parser.add_argument("--max-try", type=int, default=5, help="Max candidate URLs to try")
    args = parser.parse_args()

    cookies_path = Path(args.cookies) if args.cookies and Path(args.cookies).exists() else None
    session = make_session(args.user_agent, cookies_path)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    candidates: Iterable[str] = []

    if args.doi:
        args.doi = normalize_doi(args.doi)
        print(f"Resolving DOI: {args.doi}")
        candidates = resolve_doi(session, args.doi, args.unpaywall_email, args.timeout)
        print(f"  {len(candidates)} candidate(s) found")

    elif args.title:
        print(f"Searching by title: {args.title}")
        candidates = resolve_title(session, args.title, args.unpaywall_email, args.timeout, lazy=True)

    elif args.url:
        candidates = [args.url]

    if not candidates:
        print("No download candidates found.", file=sys.stderr)
        sys.exit(1)

    print("Downloading...")
    result = download_paper(session, candidates, output_dir, args.timeout, args.max_try,
                            expected_title=args.title or "", expected_doi=args.doi or "")

    if result:
        print(f"\nSuccess: {result}")
        sys.exit(0)
    else:
        print("\nFailed: could not download PDF from any candidate.", file=sys.stderr)
        print("Tips: try --unpaywall-email, --cookies, or use a direct --url.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
