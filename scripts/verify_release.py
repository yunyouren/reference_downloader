"""Smoke-test release executables and record reproducible artifact hashes."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify_release(release: Path) -> dict:
    expected = ["ReferenceTool.exe", "reference_tool.exe", "batch_download.exe",
                "check_cookie.exe", "browser_cookie_bridge.exe"]
    files = [p for p in release.rglob("*") if p.is_file()]
    for path in files:
        relative = path.relative_to(release)
        if ("cookies" in relative.parts or path.suffix.lower() == ".pdf"
                or path.name == "domain_cookies.json"):
            raise RuntimeError("Release contains private or generated data")
    for name in expected:
        if not (release / name).is_file():
            raise RuntimeError(f"Missing release executable {name}")
    for name in expected[1:]:
        subprocess.run([str(release / name), "--help"], check=True, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())
    hashes = {}
    for path in files:
        if path.name == "build_manifest.json":
            continue
        hashes[path.relative_to(release).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"source_commit": commit, "source_dirty": dirty, "sha256": hashes}


def main() -> int:
    release = ROOT / "dist" / "ReferenceTool_Release"
    result = verify_release(release)
    (release / "build_manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Release checks passed, {len(result['sha256'])} file hashes recorded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
