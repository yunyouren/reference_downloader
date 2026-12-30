"""CSV/JSON acceptance tests use real PDFs and local, controlled responses."""
import csv
import io
import json
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from pypdf import PdfWriter

import batch_download as batch
import download_paper as single
import reference_tool_gui as gui
from check_cookie import run_cookie_check
from core.paper_list import parse_paper_list
from core.pdf_files import file_sha256
from core.runtime import RunControl
from test_download_reliability import pdf_bytes, response

TITLE = "A New Topology for Multilevel Voltage Conversion"
OTHER = "Simplified Energy Transfer in Wind Turbines"
URL = "https://example.test/paper.pdf"
A = {"index": "72", "title": TITLE, "doi": "10.1000/a"}
B = {"index": "72", "title": OTHER, "doi": "10.1000/b"}


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def blank_pdf():
    stream = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    writer.write(stream)
    return stream.getvalue()


@pytest.fixture
def offline(tmp_path, monkeypatch):
    session = Mock()
    session.get.side_effect = lambda *a, **k: response(pdf_bytes(TITLE))
    monkeypatch.setattr(batch, "make_session", lambda *a, **k: session)
    monkeypatch.setattr(batch, "resolve_doi", lambda *a, **k: [URL])
    monkeypatch.setattr(batch, "resolve_title", lambda *a, **k: [URL])
    return session


def run(folder, papers, **kwargs):
    source = folder / "papers.json"
    source.write_text(json.dumps(papers), encoding="utf-8")
    out = folder / "out"
    code = batch.run_batch_download(source, output_dir=out, workers=1, publisher_delay=0, **kwargs)
    return code, read_rows(out / "download_manifest.csv")


@pytest.mark.parametrize("change", ["doi", "year", "damaged", "substituted", "wrong_path"])
def test_resume_checks_document_and_input_identity(tmp_path, offline, change):
    first = A if change != "year" else dict(index="72", title=TITLE, year="2024")
    code, rows = run(tmp_path, [first])
    assert code == 0
    out = tmp_path / "out"
    path = out / rows[0]["file"]
    assert rows[0]["file_sha256"] == file_sha256(path)
    assert run(tmp_path, [first])[1][0]["status"] == "already_exists"
    assert offline.get.call_count == 1
    entry = first.copy()
    if change == "doi":
        entry = B
        offline.get.side_effect = lambda *a, **kw: response(pdf_bytes(OTHER))
    elif change == "year":
        entry["year"] = "2025"
    elif change == "wrong_path":
        outside = tmp_path / "elsewhere.pdf"
        outside.write_bytes(path.read_bytes())
        rows[0]["file"] = str(outside)
        batch.write_manifest(out / "download_manifest.csv", rows)
    else:
        path.write_bytes(b"broken" if change == "damaged" else pdf_bytes(OTHER))
    original = path.read_bytes()
    code, rows = run(tmp_path, [entry])
    assert offline.get.call_count == 2
    assert code == 0 and rows[0]["status"] == "success"
    assert rows[0]["title"] == entry["title"]
    assert rows[0]["doi"] == entry.get("doi", "")
    assert path.read_bytes() == original


def test_resume_rechecks_legacy_entry_without_hash(tmp_path, offline):
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.pdf").write_bytes(pdf_bytes(OTHER))
    batch.write_manifest(out / "download_manifest.csv", [dict(A, status="success", file="old.pdf")])
    assert run(tmp_path, [A])[1][0]["status"] == "success"
    assert offline.get.call_count == 1


def test_pending_review_survives_cleanup_and_rerun(tmp_path, offline):
    body = blank_pdf()
    offline.get.side_effect = lambda *a, **k: response(body)
    out = tmp_path / "out"
    unrelated = out / ".tmp" / "another-task.txt"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep")
    for _ in range(2):
        code, rows = run(tmp_path, [A])
        assert code != 0
        row = rows[0]
        assert row["status"] == "needs_review"
        assert row["reason"]
        p = out / row["file"]
        assert p.parent == out / "review_pdfs"
        assert p.read_bytes() == body
        assert unrelated.read_text() == "keep"
        assert len(list((out / "review_pdfs").glob("*.pdf"))) == 1
    (out / "references.json").write_text("[]", encoding="utf-8")
    assert gui.load_summary_from_output(out, batch=True)["needs_review"] == 1


def test_review_kept_even_if_later_candidate_succeeds(tmp_path, offline, monkeypatch):
    monkeypatch.setattr(batch, "resolve_doi", lambda *a, **k: [URL, URL + "?version=2"])
    offline.get.side_effect = [response(blank_pdf()), response(pdf_bytes(TITLE))]
    code, rows = run(tmp_path, [A])
    assert code == 0 and rows[0]["status"] == "success"
    retained = list((tmp_path / "out" / "review_pdfs").glob("*.pdf"))
    assert len(retained) == 1
    assert retained[0].name in rows[0]["review_files"]


def test_gui_stop_after_first_paper_saves_progress_and_can_resume(tmp_path, offline, monkeypatch):
    papers = [dict(A, index=str(i), doi=f"10.1000/{i}") for i in range(3)]
    source = tmp_path / "papers.json"
    source.write_text(json.dumps(papers), encoding="utf-8")
    app = gui.ReferenceToolGUI.__new__(gui.ReferenceToolGUI)
    app._stop_requested = threading.Event()
    app._pipeline_thread = threading.current_thread()
    app.stop_btn = app._set_status = app.log_queue = Mock()
    def download(*args, **kwargs):
        path = single.download_paper(*args, **kwargs)
        app._stop()
        return path
    monkeypatch.setattr(batch, "download_paper", download)
    app._pipeline_runner({"input": str(source), "output": str(tmp_path / "out"), "workers": 1})
    assert offline.get.call_count == 1
    app.log_queue.put.assert_called_with("__EXIT__:130")
    rows = read_rows(tmp_path / "out" / "download_manifest.csv")
    assert [r["status"] for r in rows] == ["success", "not_attempted", "not_attempted"]
    monkeypatch.setattr(batch, "download_paper", single.download_paper)
    code, rows = run(tmp_path, papers)
    assert code == 0 and offline.get.call_count == 3
    assert [r["status"] for r in rows] == ["already_exists", "success", "success"]


@pytest.mark.parametrize("status,category", [
    (401, "publisher_denied_access"), (403, "publisher_denied_access"),
    (404, "not_found"), (429, "publisher_rate_limited"), (503, "publisher_unavailable"),
])
def test_cookie_check_uses_real_fetch_status(tmp_path, status, category):
    cookies = tmp_path / "synthetic.json"
    cookies.write_text(json.dumps([dict(name="fake", value="unused", domain=".ieee.org", session=True)]))
    session = Mock()
    r = response(b"error", content_type="text/html")
    r.ok, r.status_code = False, status
    session.get.return_value = r
    result = run_cookie_check(cookies, ["10.1000/a"], session_factory=lambda *a: session)
    assert result["reason"] == category
    assert result["results"][0]["diagnostics"][0]["status_code"] == str(status)
    assert session.get.call_count == 1
    r.close.assert_called_once()


def test_403_never_retried_and_diagnostics_never_leak_to_next_item(tmp_path, offline, monkeypatch):
    def resolve(session, doi, *_args, **_kwargs):
        return [URL] if doi == A["doi"] else []
    monkeypatch.setattr(batch, "resolve_doi", resolve)
    r = response(b"", content_type="text/html")
    r.ok, r.status_code = False, 403
    offline.get.side_effect = [r] * 3
    code, rows = run(tmp_path, [A, dict(B, index="73")])
    assert code == 1 and offline.get.call_count == 1
    assert rows[0]["reason"].startswith("access_denied")
    assert "no download candidates" in rows[1]["reason"]
    assert not json.loads(rows[1]["diagnostics"] or "[]")


@pytest.mark.parametrize("urls", [
    ["https://doi.org/10.1000%2FExample.2019"],
    ["https://doi.org/10.1000%2FExample.2019", "https://doi.org/10.1000/example.2019"],
])
def test_title_candidate_decoded_and_kept_separate_from_confirmed_doi(tmp_path, offline, monkeypatch, urls):
    monkeypatch.setattr(batch, "resolve_title", lambda *a, **k: urls)
    _, rows = run(tmp_path, [{"title": TITLE}])
    assert rows[0]["doi"] == ""
    assert rows[0]["candidate_dois"] == "10.1000/example.2019"
    assert read_rows(tmp_path / "out" / "doi_review.csv")[0]["candidate_dois"] == rows[0]["candidate_dois"]


def test_original_indices_cannot_collide_with_generated_suffixes():
    rows = batch._normalise_item_indices([{"index": i, "title": TITLE} for i in ["1", "1", "1-2"]])
    assert len(set(r["index"] for r in rows)) == 3
    assert rows[2]["index"] == "1-2"


def test_documented_tabular_example_keeps_empty_trailing_doi():
    doc = (Path(__file__).parents[1] / "docs/skill_validation.md").read_text(encoding="utf-8")
    sample = doc.split("```text\n")[1].split("```")[0]
    parsed = parse_paper_list(sample)
    assert parsed[0]["doi"] == "" and "," in parsed[0]["title"]
    assert parsed[1]["doi"] == "10.1000/example"


def test_early_success_stops_metadata_search_and_avoids_second_pdf_parse(tmp_path, offline, monkeypatch):
    monkeypatch.setattr(batch, "resolve_title", single.resolve_title)
    first = Mock(return_value=[URL])
    later = Mock(side_effect=AssertionError("should not query the next service"))
    reader = Mock(wraps=single.is_readable_pdf)
    monkeypatch.setattr(single, "lookup_crossref_doi_urls_by_title", first)
    monkeypatch.setattr(single, "lookup_arxiv_pdf_urls_by_title", later)
    monkeypatch.setattr(single, "is_readable_pdf", reader)
    assert run(tmp_path, [{"title": TITLE}])[0] == 0
    assert first.call_count == reader.call_count == offline.get.call_count == 1
    later.assert_not_called()


def test_retry_and_following_candidate_preserve_all_statuses(tmp_path, offline, monkeypatch):
    delays = []
    monkeypatch.setattr(RunControl, "wait", lambda self, seconds: delays.append(seconds))
    r = response(b"busy", content_type="text/html")
    r.status_code, r.ok, r.headers["retry-after"] = 429, False, "7"
    denied = response(b"", content_type="text/html")
    denied.status_code, denied.ok = 403, False
    offline.get.side_effect = [r, denied, response(pdf_bytes(TITLE))]
    monkeypatch.setattr(batch, "resolve_doi", lambda *a, **k: [URL, "https://example.test/open.pdf"])
    code, rows = run(tmp_path, [A])
    assert code == 0 and delays == [7]
    assert [x["status_code"] for x in json.loads(rows[0]["diagnostics"])] == ["429", "403", "200"]


def test_cancel_interrupts_retry_after_and_preserves_manifest(tmp_path, offline, monkeypatch):
    entered = threading.Event()
    cancel = threading.Event()
    original = RunControl.wait
    def wait(self, seconds):
        entered.set()
        return original(self, seconds)
    monkeypatch.setattr(RunControl, "wait", wait)
    r = response(b"", content_type="text/plain")
    r.status_code, r.ok, r.headers["retry-after"] = 429, False, "120"
    offline.get.side_effect = [r]
    results = []
    t = threading.Thread(target=lambda: results.append(run(tmp_path, [A, B], cancel_event=cancel)))
    t.start()
    try:
        assert entered.wait(3)
    finally:
        cancel.set()
        t.join(3)
    assert not t.is_alive() and results[0][0] == 130
    assert offline.get.call_count == 1
    assert [r["status"] for r in results[0][1]] == ["not_attempted", "not_attempted"]
    assert not list((tmp_path / "out").glob(".batch-*"))


def test_cached_candidate_can_fail_and_fall_back_without_duplicate_requests(tmp_path, offline, monkeypatch):
    assert run(tmp_path, [A])[0] == 0
    (tmp_path / "out" / f"72_{TITLE}.pdf").unlink()
    offline.get.reset_mock()
    missing = response(b"no", content_type="text/plain")
    missing.ok, missing.status_code = False, 404
    other = "https://example.test/updated.pdf"
    offline.get.side_effect = [missing, response(pdf_bytes(TITLE), url=other)]
    monkeypatch.setattr(batch, "resolve_doi", lambda *a, **k: [URL, other])
    code, rows = run(tmp_path, [A])
    assert code == 0 and rows[0]["source"] == other
    assert [call.args[0] for call in offline.get.call_args_list] == [URL, other]
    cache = json.loads((tmp_path / "out" / "candidate_cache.json").read_text(encoding="utf-8"))
    assert cache["doi:10.1000/a"]["candidates"] == [other]


def test_signed_url_is_used_once_and_not_saved(tmp_path, offline, monkeypatch):
    address = URL + "?access_token=test-signed-link#source"
    offline.get.side_effect = lambda *a, **kw: response(pdf_bytes(TITLE), url=address)
    monkeypatch.setattr(batch, "resolve_doi", lambda *a, **k: [address])
    events = []
    code, rows = run(tmp_path, [A], progress_callback=events.append)
    assert code == 0 and rows[0]["source"] == URL
    assert offline.get.call_args.args[0] == address
    for path in (tmp_path / "out").glob("*"):
        if path.suffix != ".pdf":
            assert "test-signed-link" not in path.read_text(encoding="utf-8-sig")
    assert "test-signed-link" not in "".join(events)


def test_batch_preserves_input_order_and_reuses_verified_duplicates(tmp_path, offline, monkeypatch):
    rows = [dict(A, index=str(i), doi="https://doi.org/10.1000%2FA" if i % 2 else A["doi"])
            for i in range(1000)]
    code, results = run(tmp_path, rows)
    assert code == 0 and offline.get.call_count == 1
    assert [row["index"] for row in results] == [row["index"] for row in rows]
    assert len({r["file"] for r in results}) == 1
    assert sum(row["status"] == "already_exists" for row in results) == len(rows) - 1
    writes = Mock(wraps=batch.write_manifest)
    monkeypatch.setattr(batch, "write_manifest", writes)
    assert run(tmp_path, rows)[0] == 0
    assert offline.get.call_count == 1 and writes.call_count == 1


def test_batch_does_not_reuse_conflicting_dois_or_collide_on_cleaned_filenames(tmp_path, offline):
    source = tmp_path / "papers.json"
    entries = [dict(A, index=f"a{char}b", doi=f"10.1000/test{n}") for n, char in enumerate(":?*|")]
    source.write_text(json.dumps(entries))
    out = tmp_path / "out"
    code = batch.run_batch_download(source, output_dir=out, workers=4, publisher_workers=4, publisher_delay=0)
    rows = read_rows(out / "download_manifest.csv")
    assert code == 0 and offline.get.call_count == 4
    assert [row["index"] for row in rows] == [row["index"] for row in entries]
    assert len({row["file"] for row in rows}) == 4
    assert all((out / row["file"]).parent == out for row in rows)


@pytest.mark.parametrize("payload", ["[]", '{"input":"other.csv"}', "{}"])
def test_invalid_paper_input_never_erases_current_manifest(tmp_path, offline, payload):
    out = tmp_path / "out"
    out.mkdir()
    manifest = out / "download_manifest.csv"
    manifest.write_text("previous")
    source = tmp_path / "papers.json"
    source.write_text(payload)
    with pytest.raises(ValueError):
        batch.run_batch_download(source, output_dir=out)
    assert manifest.read_text() == "previous"
    offline.get.assert_not_called()


def test_actual_gui_stop_resume_retry_and_change_list(tmp_path, offline):
    import time
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk requires a display")
    root.withdraw()
    started = threading.Event()
    release = threading.Event()
    source = tmp_path / "papers.json"
    source.write_text(json.dumps([A, dict(B, index="73")]), encoding="utf-8")
    out = tmp_path / "out"
    app = gui.ReferenceToolGUI(root)

    def settle():
        deadline = time.monotonic() + 5
        while app._pipeline_thread is not None and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert app._pipeline_thread is None

    def blocking(*a, **kw):
        started.set()
        assert release.wait(3)
        return response(pdf_bytes(TITLE))

    try:
        app.input_var.set(str(source))
        app.output_var.set(str(out))
        app.workers_var.set("1")
        offline.get.side_effect = blocking
        app.run_btn.invoke()
        assert started.wait(3)
        app.stop_btn.invoke()
        release.set()
        settle()
        assert app.run_btn.cget("text") == "继续未完成项"
        assert offline.get.call_count == 1
        denied = response(b"", content_type="text/html")
        denied.ok, denied.status_code = False, 403
        offline.get.side_effect = [denied]
        app.run_btn.invoke()
        settle()
        assert app.run_btn.cget("text") == "重试未完成项"
        assert "失败 1" in app.batch_detail_var.get()
        app.input_var.set(str(tmp_path / "other.csv"))
        assert app.run_btn.cget("text") == "运行"
        app.input_var.set(str(source))
        offline.get.side_effect = [response(pdf_bytes(OTHER))]
        app.run_btn.invoke()
        settle()
        assert app.status_var.get() == "已完成"
        assert "复用 1" in app.batch_detail_var.get()
        assert offline.get.call_count == 3
        assert [row["status"] for row in read_rows(out / "download_manifest.csv")] == [
            "already_exists", "success"]
    finally:
        release.set()
        if app._pipeline_thread:
            app._stop_requested.set()
            app._pipeline_thread.join(timeout=5)
        root.destroy()


def test_reordering_auto_numbered_rows_never_redownloads_or_swaps_papers(tmp_path, offline):
    entries = [{"title": TITLE}, {"title": OTHER}]
    offline.get.side_effect = [response(pdf_bytes(TITLE)), response(pdf_bytes(OTHER))]
    code, first = run(tmp_path, entries)
    assert code == 0
    code, second = run(tmp_path, entries[::-1])
    assert code == 0 and offline.get.call_count == 2
    assert [r["file"] for r in second] == [r["file"] for r in reversed(first)]
    assert all(r["status"] == "already_exists" for r in second)


def test_resume_legacy_title_only_does_not_assume_an_empty_doi(tmp_path, offline):
    out = tmp_path / "out"
    out.mkdir()
    title = TITLE + " DOI: 10.1000/abc"
    (out / "old.pdf").write_bytes(pdf_bytes(title))
    batch.write_manifest(out / "download_manifest.csv", [
        dict(index="1", title=title, status="success", file="old.pdf", source=URL + "?private=omitted"),
    ])
    code, rows = run(tmp_path, [{"title": title}])
    assert code == 0 and rows[0]["status"] == "already_exists"
    assert rows[0]["source"] == URL
    offline.get.assert_not_called()


def test_title_lookup_prioritizes_open_alternative_over_secondary_doi(tmp_path, offline, monkeypatch):
    monkeypatch.setattr(batch, "resolve_title", single.resolve_title)
    first = "https://doi.org/10.1000%2Fmain"
    extra = "https://doi.org/10.1000%2Fanother"
    monkeypatch.setattr(single, "lookup_crossref_doi_urls_by_title", lambda *a, **k: [first, extra])
    monkeypatch.setattr(single, "lookup_arxiv_pdf_urls_by_title", lambda *a, **k: [URL])
    metadata = Mock(side_effect=AssertionError("stop after verified PDF"))
    monkeypatch.setattr(single, "lookup_openalex_pdf_urls_by_title", metadata)
    offline.get.side_effect = [response(b"<html></html>", content_type="text/html"), response(pdf_bytes(TITLE))]
    code, rows = run(tmp_path, [{"title": TITLE}], max_try=2)
    assert code == 0
    assert [c.args[0] for c in offline.get.call_args_list] == [first, URL]
    assert rows[0]["candidate_dois"] == "10.1000/main"
    metadata.assert_not_called()


def test_crossref_prefers_matching_title_even_if_returned_last():
    session = Mock()
    session.get.return_value.json.return_value = {"message": {"items": [
        {"title": [TITLE + " Applications"], "DOI": "10.1000/related"},
        {"title": [TITLE], "DOI": "10.1000/correct"},
    ]}}
    urls = single.lookup_crossref_doi_urls_by_title(session, TITLE, timeout=5)
    assert urls[0].endswith("%2Fcorrect")


@pytest.mark.parametrize("problem", ["truncated_eof", "length", "partial"])
def test_recoverable_but_incomplete_pdfs_are_not_delivered(tmp_path, offline, problem):
    payload = pdf_bytes(TITLE)
    reply = response(payload[:-3] if problem == "truncated_eof" else payload)
    if problem == "length":
        reply.headers["content-length"] = str(len(payload) + 123)
    elif problem == "partial":
        reply.headers["content-range"] = f"bytes 0-{len(payload)-1}/{len(payload)+50}"
    offline.get.side_effect = [reply]
    code, rows = run(tmp_path, [A], retries=0)
    assert code == 1 and rows[0]["status"] == "failed"
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_batch_reports_login_redirect_without_storing_query(tmp_path, offline):
    offline.get.side_effect = [response(b"<html>Login</html>", url="https://example.test/signin?token=omit",
                                        content_type="text/html")]
    code, rows = run(tmp_path, [A])
    assert code == 1 and rows[0]["reason"].startswith("login_page")
    assert "token=" not in rows[0]["diagnostics"]
    assert offline.get.call_count == 1


def test_mixed_concurrent_batch_verifies_unique_files_and_offline_resume(tmp_path, offline, monkeypatch):
    source = tmp_path / "papers.json"
    out = tmp_path / "out"
    titles = [f"Experimental Results for Multilevel Converter Number {i}" for i in range(90)]
    papers = [{"index": str(i + 1), "title": titles[i % len(titles)]} for i in range(100)]
    payloads = {f"{URL}/{i}": pdf_bytes(title) for i, title in enumerate(titles)}
    source.write_text(json.dumps(papers), encoding="utf-8")
    monkeypatch.setattr(batch, "resolve_title",
                        lambda session, title, *a, **k: [f"{URL}/{title.split()[-1]}"])
    offline.get.side_effect = lambda url, **k: response(payloads[url], url=url)
    for attempt in range(2):
        code = batch.run_batch_download(source, output_dir=out, workers=8, publisher_workers=4,
                                        publisher_delay=0, progress_callback=lambda _: None)
        assert code == 0 and offline.get.call_count == len(titles)
        records = read_rows(out / "download_manifest.csv")
        assert len(records) == len(papers) and len(list(out.glob("*.pdf"))) == len(titles)
        for row, item in zip(records, papers):
            assert row["index"] == item["index"] and row["title"] == item["title"]
            path = out / row["file"]
            assert file_sha256(path) == row["file_sha256"]
            assert path.read_bytes() == payloads[f"{URL}/{item['title'].split()[-1]}"]
            if attempt:
                assert row["status"] == "already_exists"


def test_interrupted_wait_collects_completed_file_and_does_not_start_more(tmp_path, offline, monkeypatch):
    def interrupt_after_first(futures, **kwargs):
        future = next(iter(futures))
        assert future.result(timeout=3)["status"] == "success"
        raise KeyboardInterrupt

    monkeypatch.setattr(batch, "wait", interrupt_after_first)
    try:
        result = run(tmp_path, [A, dict(B, index="73")])
    except KeyboardInterrupt:
        pytest.fail("Keyboard interruption should stop the batch cooperatively")
    code, rows = result
    assert code == 130 and offline.get.call_count == 1
    assert [r["status"] for r in rows] == ["success", "not_attempted"]
    assert (tmp_path / "out" / rows[0]["file"]).is_file()


def test_doi_in_private_query_is_not_a_metadata_candidate():
    assert batch.extract_doi_candidates([URL + "?signature=10.1000/hidden"]) == []


def test_malformed_csv_is_rejected_before_a_previous_manifest_is_replaced(tmp_path, offline):
    source = tmp_path / "papers.csv"
    source.write_text("index,title,year\n1,A title, with comma,2024\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    manifest = out / "download_manifest.csv"
    manifest.write_text("keep")
    with pytest.raises(ValueError, match="columns"):
        batch.run_batch_download(source, output_dir=out)
    offline.get.assert_not_called()
    assert manifest.read_text() == "keep"


def test_tsv_with_missing_index_and_last_doi_keeps_columns():
    parsed = parse_paper_list("序号\t年份\t英文论文题目\tDOI\n\t2024\tA Title, With Comma\t\n")
    assert parsed == [dict(index="", year="2024", title="A Title, With Comma", doi="")]
