"""Smoke-test release executables and record reproducible artifact hashes."""
from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

if __package__:
    from .build_exe import RELEASE_FILES, TARGETS
else:
    from build_exe import RELEASE_FILES, TARGETS

ROOT = Path(__file__).resolve().parents[1]
VERSION = runpy.run_path(str(ROOT / "core/version.py"))["__version__"]


def verify_release(release: Path) -> dict:
    expected = [f"{name}.exe" for name in TARGETS]
    required = set(expected) | set(RELEASE_FILES) | {"使用说明.txt"}
    files = [p for p in release.rglob("*") if p.is_file()]
    names = {path.relative_to(release).as_posix() for path in files}
    if names - required - {"build_manifest.json"} or any(
        path.is_symlink() or not path.resolve().is_relative_to(release.resolve()) for path in files
    ):
        raise RuntimeError("Release contains unexpected files. Use a clean staging directory.")
    missing = required - names
    if missing:
        raise RuntimeError(f"Missing release files: {sorted(missing)}")
    for name, source in RELEASE_FILES.items():
        if (release / name).read_bytes() != (ROOT / source).read_bytes():
            raise RuntimeError(f"Release file differs from source: {name}")
    for name in expected[1:]:
        subprocess.run([str(release / name), "--help"], check=True, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        version = subprocess.check_output([str(release / name), "--version"], timeout=30, text=True)
        if version.strip().split()[-1:] != [VERSION]:
            raise RuntimeError(f"Wrong release version for {name}. Expected {VERSION}")
    # A source archive has no repository. Don't report a parent repo's revision.
    commit = dirty = None
    if (ROOT / ".git").exists():
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())
    hashes = {}
    for path in files:
        if path.name == "build_manifest.json":
            continue
        hashes[path.relative_to(release).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"version": VERSION, "source_commit": commit, "source_dirty": dirty, "sha256": hashes}


def archive_release(release: Path) -> Path:
    result = verify_release(release)
    manifest = "build_manifest.json"
    (release / manifest).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    target = release.with_suffix(".zip")
    names = [*sorted(result["sha256"]), manifest]
    with NamedTemporaryFile(dir=release.parent, suffix=".zip", delete=False) as f:
        staged = Path(f.name)
    try:
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
            for name in names:
                archive.write(release / name, f"{release.name}/{name}")
        with ZipFile(staged) as archive:
            for name, digest in result["sha256"].items():
                if hashlib.sha256(archive.read(f"{release.name}/{name}")).hexdigest() != digest:
                    raise RuntimeError(f"Release archive mismatch: {name}")
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "dist" / "ReferenceTool_Release")
    args = parser.parse_args()
    print(f"Release verified and archived: {archive_release(args.release.resolve())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
