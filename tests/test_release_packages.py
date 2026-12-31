"""Distribution checks use fixtures only, never a user's dist or cookies."""
import hashlib
from zipfile import ZipFile

import pytest

from scripts import build_exe, verify_release


def test_skill_archive_is_portable_and_contains_no_runtime(tmp_path):
    archive = build_exe.build_skill_archive(tmp_path)
    expected = ["paper-download/SKILL.md"] + [
        f"paper-download/references/{name}.md"
        for name in ("batch_download", "browser_download", "pdf_verify")
    ]
    expected += ["paper-download/examples/resolve.py", "paper-download/examples/watch.py",
                 "paper-download/examples/issue.py", "paper-download/examples/organize.py",
                 "paper-download/examples/run.py", "paper-download/examples/scheduler.py"]
    with ZipFile(archive) as bundle:
        assert bundle.namelist() == expected
        for member in expected:
            assert bundle.read(member) == (build_exe.ROOT_DIR / "skills" / member).read_bytes()


def test_release_has_public_sample_and_rejects_unlisted_files(tmp_path, monkeypatch):
    monkeypatch.setattr(build_exe, "DIST_DIR", tmp_path)
    for name in build_exe.TARGETS:
        (tmp_path / f"{name}.exe").write_bytes(b"fixture")
    release = build_exe.create_release_package(build_exe.TARGETS)
    assert (release / "config/papers.example.csv").is_file()
    extra = release / "cookies" / "private.json"
    extra.write_text("synthetic")
    with pytest.raises(RuntimeError, match="unexpected files"):
        verify_release.verify_release(release)
    assert extra.exists()
    assert not release.with_suffix(".zip").exists()


def test_zip_contains_only_verified_files(tmp_path, monkeypatch):
    release = tmp_path / "ReferenceTool_Release"
    release.mkdir()
    (release / "sample").write_bytes(b"ok")
    (release / "additional").write_bytes(b"ignore")
    digest = hashlib.sha256(b"ok").hexdigest()
    monkeypatch.setattr(verify_release, "verify_release", lambda _: {"sha256": {"sample": digest}})
    with ZipFile(verify_release.archive_release(release)) as archive:
        assert set(archive.namelist()) == {f"{release.name}/sample", f"{release.name}/build_manifest.json"}
    assert (release / "additional").read_bytes() == b"ignore"


def test_release_rejects_changed_sample_or_old_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(build_exe, "DIST_DIR", tmp_path)
    for name in build_exe.TARGETS:
        (tmp_path / f"{name}.exe").write_bytes(b"fixture")
    release = build_exe.create_release_package(build_exe.TARGETS)
    sample = release / "config/papers.example.csv"
    original = sample.read_bytes()
    sample.write_text("local override", encoding="utf-8")
    with pytest.raises(RuntimeError, match="differs from source"):
        verify_release.verify_release(release)
    sample.write_bytes(original)
    monkeypatch.setattr(verify_release.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(verify_release.subprocess, "check_output", lambda *a, **kw: "tool.exe 0.0.1")
    with pytest.raises(RuntimeError, match="Wrong release version"):
        verify_release.verify_release(release)
    assert not release.with_suffix(".zip").exists()
