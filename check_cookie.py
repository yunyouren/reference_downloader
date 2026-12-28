#!/usr/bin/env python3
"""Check whether a cookie file can access an IEEE full-text PDF."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from download_paper import DEFAULT_USER_AGENT, _try_fetch_pdf, get_download_diagnostics, make_session


def main() -> int:
    parser = argparse.ArgumentParser(description="Check IEEE cookie access without exposing cookie values")
    parser.add_argument("--cookies", required=True, help="Cookie JSON or Netscape text file")
    parser.add_argument("--doi", action="append", dest="dois",
                        help="DOI used for the access test, repeat for multiple papers")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()

    cookie_path = Path(args.cookies)
    if not cookie_path.exists():
        print(json.dumps({"valid": False, "reason": "cookie_file_not_found"}, ensure_ascii=False))
        return 2
    session = make_session(DEFAULT_USER_AGENT, cookie_path)
    dois = args.dois or ["10.1109/TPEL.2022.3192052"]
    results = []
    for doi in dois:
        url = f"https://doi.org/{doi}"
        content, final_url, content_type = _try_fetch_pdf(session, url, args.timeout)
        results.append({
            "valid": content is not None,
            "doi": doi,
            "final_url": final_url,
            "content_type": content_type,
            "pdf_bytes": len(content) if content else 0,
            "diagnostics": get_download_diagnostics(),
        })
    print(json.dumps({"valid": all(item["valid"] for item in results), "results": results},
                     ensure_ascii=False, indent=2))
    return 0 if all(item["valid"] for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
