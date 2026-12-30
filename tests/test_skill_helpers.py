"""Offline tests of the optional, standalone Skill examples."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts.build_exe import build_skill_archive


def helper(name):
    path = Path(__file__).resolve().parents[1] / "skills/paper-download/examples" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_portable_queue(tmp_path):
    with ZipFile(build_skill_archive(tmp_path)) as archive:
        archive.extractall(tmp_path)
    papers = tmp_path / "papers.csv"
    papers.write_text("index,IEEE\n1,https://ieeexplore.ieee.org/document/123/\n"
                      "3,https://ieeexplore.ieee.org/document/123\n", encoding="utf-8-sig")
    out = subprocess.check_output([sys.executable, "-I", "-B", "-S",
                                   "paper-download/examples/resolve.py", papers.name],
                                  cwd=tmp_path, timeout=10)
    assert json.loads(out) == {"indices": ["1", "3"], "article": "123", "doi": "", "status": "ready"}


def test_crossref_conflict_and_identity(monkeypatch):
    r = helper("resolve")
    record = {"title": ["<i>Q</i> axis 2"], "author": [{"family": "Lee"}],
              "issued": {"date-parts": [[2014]]}, "DOI": "10.1109/A",
              "resource": {"primary": {"URL": "https://ieeexplore.ieee.org/document/123/"}}}
    row = dict(title="Q-axis 2", author="Lee", year="2014", doi="")
    older = dict(record, DOI="10.1109/B", issued={"date-parts": [[2009]]})
    assert r.choose(row, [older, record]) == record
    assert not r.choose(row, [dict(record, DOI="10.1109/C"), record])
    assert not r.choose(dict(row, title="Q-axis 3"), [record])
    assert not r.article("https://ieeexplore.ieee.org.example.com/document/123/")
    from io import BytesIO
    monkeypatch.setattr(r, "urlopen", lambda *a, **kw: BytesIO(
        json.dumps({"message": {"items": [older, record]}}).encode()))
    assert r.lookup(row) == {"doi": "10.1109/A", "article": "123", "status": "ready"}


def test_rate_limit_and_deadline(monkeypatch):
    r = helper("resolve")
    rows = [{"title": "one"}, {"title": "two"}]
    monkeypatch.setattr(r, "bounded", lambda *_: {"status": "limited", "retry_after": "5"})
    assert [x["status"] for x in r.queue(rows)] == ["limited", "deferred"]
    assert [x["status"] for x in r.queue(rows, budget=0)] == ["timeout", "timeout"]


def test_timeout_stops_child(monkeypatch):
    r = helper("resolve")
    def stall(*args, **kwargs):
        assert kwargs["timeout"] == 2
        raise subprocess.TimeoutExpired("query", 2)
    monkeypatch.setattr(r.subprocess, "run", stall)
    assert r.bounded({}, 2) == {"status": "timeout"}


@pytest.mark.parametrize("extension", ["fdmdownload", "crdownload", "part"])
def test_fdm_handoff(tmp_path, monkeypatch, extension):
    w = helper("watch")
    data = b"%PDF-1.5\npayload\n%%EOF"
    old = tmp_path / "Paper.pdf"
    old.write_bytes(data)
    final = tmp_path / "Paper_Name (1).pdf"
    part = final.with_suffix(".pdf." + extension)
    events = w.watch(tmp_path, [{"index": "5", "title": "Paper", "alias": "Paper name"}],
                     seconds=1, interval=0.001)
    assert next(events)["status"] == "ready"
    part.write_bytes(data)
    (tmp_path / "unrelated.pdf").write_bytes(data)
    real = w.snapshot
    polls = []
    def sample(*args):
        polls.append(True)
        if len(polls) == 2:
            part.rename(final)
        return real(*args)
    monkeypatch.setattr(w, "snapshot", sample)
    event, = events
    assert event["file"] == final.name and event["indices"] == ["5"]
    assert len(polls) == 3 and old.read_bytes() == data


def test_partial_timeout(tmp_path):
    w = helper("watch")
    events = w.watch(tmp_path, [{"title": "A"}, {"title": "B"}], seconds=.05, interval=.005)
    next(events)
    (tmp_path / "A.pdf.fdmdownload").write_bytes(b"x")
    (tmp_path / "B.pdf").write_bytes(b"%PDF-1.7")
    assert list(events) == [{"status": "timeout", "writing": ["1", "2"], "missing": []}]


def test_success_cache_only_and_expiry(tmp_path, monkeypatch):
    r = helper("resolve")
    rows = [{"doi": "10.1109/abc"}]
    calls = []

    def run(*args):
        calls.append(1)
        if len(calls) == 1:
            return {"status": "timeout"}
        return dict(status="ready", article="123", doi="10.1109/abc")

    monkeypatch.setattr(r, "bounded", run)
    assert list(r.queue(rows, cache=tmp_path))[0]["status"] == "timeout"
    assert not list(tmp_path.iterdir())
    list(r.queue(rows, cache=tmp_path))
    assert list(r.queue(rows, cache=tmp_path))[0]["cached"]
    assert len(calls) == 2
    import os
    os.utime(next(tmp_path.iterdir()), (0, 0))
    list(r.queue(rows, cache=tmp_path))
    assert len(calls) == 3


def test_adaptive_overlap(monkeypatch):
    import threading
    r = helper("resolve")
    barrier = threading.Barrier(2)
    jobs = r.deque((i, i, [i]) for i in range(3))

    def work(i, seconds):
        if i:
            barrier.wait(timeout=3)
        return {"status": "ready"}

    monkeypatch.setattr(r, "bounded", work)
    assert len(list(r.schedule(jobs, 10, r.time.monotonic() + 10, spacing=0))) == 3


def test_pipeline_first_page_and_conflict(tmp_path, monkeypatch):
    w = helper("watch")
    rows = [dict(title=t, author="Lee", doi=f"10.1109/{i}",
                 IEEE=f"https://ieeexplore.ieee.org/document/{i}")
            for i, t in enumerate(["First paper", "Other paper"], 1)]
    page = b"First paper Lee\nDigital Object Identifier 10.1109/1"
    monkeypatch.setattr(w.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, page))
    events = w.pipeline(tmp_path, rows, 2, None, interval=.005)
    assert next(events)["count"] == 2
    for row in rows:
        assert next(events)["article"]
        (tmp_path / (row["title"] + ".pdf")).write_bytes(b"%PDF-1.5\n%%EOF")
    summary, = events
    assert summary["matched"] == ["1"]
    assert summary["review"] == {"2": "conflict"}
    assert not summary["missing"]


def test_missing_text_reader_needs_review(monkeypatch):
    w = helper("watch")

    def missing(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(w.subprocess, "run", missing)
    assert w.inspect_page(Path("absent.pdf"), [{}]) == "review"


def test_issue_filter_and_public_link():
    m = helper("issue")
    work = {"volume": "72", "issue": "10", "DOI": "10.1109/A",
            "title": ["<i>q</i> &amp; voltage"], "author": [{"family": "Li"}],
            "resource": {"primary": {"URL": "https://ieeexplore.ieee.org/document/123/?secret=x"}}}
    row, = m.records([work, work, dict(work, issue="11")], "72", "10", "2025")
    assert row["title"] == "q & voltage" and row["author"] == "Li"
    assert row["IEEE"] == "https://ieeexplore.ieee.org/document/123"


def test_batch_zip_retry_resume_and_title(tmp_path, monkeypatch):
    import csv
    m = helper("organize")
    selection, batch = tmp_path / "all.csv", tmp_path / "group.csv"
    title = "Long " + "a" * 148
    batch.write_text(f"index,title,doi\n7,{title},10.1109/a\n8,B,10.1109/b\n")
    selection.write_text(batch.read_text() + "9,C,10.1109/c\n")
    src, output, archive = tmp_path / "in.zip", tmp_path / "work", tmp_path / "out.zip"
    monkeypatch.setattr(m, "probe", lambda data, rows: ("10.1109/" + data.decode(), "ok"))
    with ZipFile(src, "w") as z:
        z.writestr("../outside.pdf", b"a")
        z.writestr("nested/duplicate.pdf", b"a")
    first = m.organize(selection, output, [src], archive, batch=batch)
    assert first["batch_missing"] == ["8"] and first["missing"] == ["8", "9"]
    assert first["verified"] == 1 and not archive.exists() and not (tmp_path / "outside.pdf").exists()
    assert [r["index"] for r in csv.DictReader((output / "retry.csv").open(encoding="utf-8-sig"))] == ["8"]
    with ZipFile(src, "w") as z:
        z.writestr("b.pdf", b"b")
        z.writestr("c.pdf", b"c")
    final = m.organize(selection, output, [src], archive)
    assert final["reused"] == 1 and final["packaged"]
    with ZipFile(archive) as z:
        assert {s for s in z.namelist() if s.endswith(".pdf")} == {title + ".pdf", "B.pdf", "C.pdf"}
        assert z.testzip() is None
    with pytest.raises(FileExistsError):
        m.organize(selection, output, [], archive)


def test_archive_limits_names_and_planning(tmp_path):
    m = helper("organize")
    used = set()
    assert m.filename("AC/DC", used) == "AC-DC.pdf"
    assert m.filename("ac-dc", used) == "ac-dc (2).pdf"
    assert m.filename("CON", used) == "_CON.pdf"
    assert m.plan(40, 10, 7, 20) == "single"
    assert m.plan(40, 10, 10, 95) == "single"
    assert m.plan(40, 10, 10, 25) == "batch"
    bogus = tmp_path / "bad.zip"
    bogus.write_bytes(b"not a zip")
    import zipfile
    with pytest.raises(zipfile.BadZipFile):
        list(m.payloads(bogus))


def test_pdf_identity_and_ligature(monkeypatch):
    m = helper("organize")
    page = "1234\nA test paper\nLee\nAbstract\nDigital Object Identiﬁer 10.1109/TIE.2025.1\n"
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, (page if cmd[0] == "pdftotext" else "Pages: 10").encode()))
    row = dict(title="A test paper", author="Lee", pages="1234-1243")
    rows = {"10.1109/tie.2025.1": row}
    data = b"%PDF-1.7\n%%EOF"
    assert m.probe(data, rows)[1] == "ok"
    row["pages"] = "1234-1244"
    assert m.probe(data, rows)[1] == "pages"
    assert m.probe(data, {})[1] == "outside"
    assert m.probe(b"<html>", rows)[1] == "invalid"


def test_dispatch_screen_is_offline_and_keeps_unmatched(tmp_path):
    import csv
    m = helper("run")
    url = "https://ieeexplore.ieee.org/xpl/tocresult.jsp?isnumber=123&punumber=41"
    assert m.issue_id(url) == ("41", "123")
    with pytest.raises(ValueError):
        m.issue_id(url.replace("ieeexplore.ieee.org", "ieeexplore.ieee.org.example.org"))
    items = [dict(volume="72", issue="10", title=[title], page=str(i), DOI=f"10.1109/{i}")
             for i, title in enumerate(("Boundary paper", "A Power Converter"), 1)]
    source = tmp_path / "data.json"
    source.write_text(json.dumps(items))
    job = tmp_path / "job"
    cmd = [sys.executable, "-I", "-S", "-B", m.__file__, str(job)]
    screen = subprocess.check_output(cmd + ["--url", url, "--header", "Volume 72 Issue 10 Oct.-2025 Showing 1-3 of 3",
                                            "--source", str(source),
                                            "--power"], timeout=10)
    assert json.loads(screen)["gap"] == 1
    with (job / "candidates.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [r["index"] for r in rows] == ["2", "1"]
    assert rows[0]["hint"] and not rows[1]["hint"]
    assert not (job / "selected.csv").exists()
    assert len(m.select(rows, "1-2")) == 2
    with pytest.raises(ValueError):
        m.select(rows, "3")
    subprocess.check_call(cmd + ["--select", "1-2"], timeout=10)
    with (job / "next.csv").open(encoding="utf-8-sig") as f:
        assert [r["index"] for r in csv.DictReader(f)] == ["1", "2"]


def test_dispatch_continues_after_partial_zip(tmp_path, monkeypatch):
    m = helper("run")
    org = m.org
    job = tmp_path / "job"
    job.mkdir()
    selection = job / "selected.csv"
    selection.write_text("index,title,doi\n" + "".join(f"{i},P{i},10.1109/{i}\n" for i in range(1, 7)))
    batch = tmp_path / "bulk-download.zip"
    with ZipFile(batch, "w") as z:
        for i in (1, 3, 4, 5):
            z.writestr(f"P{i}.pdf", str(i).encode())

    def arrivals(folder, seconds, titles, ready):
        ready()
        assert "P5" in (job / "next.csv").read_text()
        yield batch
        assert "P2" in (job / "next.csv").read_text() and "P1" not in (job / "next.csv").read_text()
        for i in (2, 6):
            path = folder / f"P{i}.pdf"
            path.write_bytes(str(i).encode())
            yield path

    namespace = org["organize"].__globals__
    monkeypatch.setitem(namespace, "observe", arrivals)
    monkeypatch.setitem(namespace, "probe", lambda data, rows: ("10.1109/" + data.decode(), "ok"))
    archive = job / "papers.zip"
    for _ in range(2):
        result = org["organize"](selection, job, [], archive, tmp_path, progress=m.Progress(job, 5))
        assert result["packaged"] and result["verified"] == 6
    assert result["reused"] == 6
    assert len(ZipFile(archive).namelist()) == 8
