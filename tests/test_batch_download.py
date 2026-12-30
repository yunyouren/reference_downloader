from __future__ import annotations

import csv
import json
import threading
from types import SimpleNamespace
from pathlib import Path

import batch_download
from test_download_reliability import pdf_bytes


def test_load_items_supports_csv_and_json(tmp_path: Path):
    csv_path = tmp_path / "papers.csv"
    csv_path.write_text("index,year,title,doi\n1,2024,Test Paper,10.1234/test\n", encoding="utf-8")
    assert batch_download.load_items(csv_path)[0]["title"] == "Test Paper"

    json_path = tmp_path / "papers.json"
    json_path.write_text(json.dumps({"papers": [{"index": 2, "title": "Second"}]}), encoding="utf-8")
    assert batch_download.load_items(json_path)[0]["index"] == "2"


def test_load_items_supports_chinese_headers_and_unique_fallback_indices(tmp_path: Path):
    path = tmp_path / "papers.csv"
    path.write_text(
        "序号,年份,英文论文题目,DOI,作者\n,2024,First,10.1000/first,Smith\n,2025,Second,10.1000/second,Jones\n",
        encoding="utf-8",
    )
    rows = batch_download.load_items(path)
    assert [row["index"] for row in rows] == ["1", "2"]
    assert [row["title"] for row in rows] == ["First", "Second"]
    assert rows[0]["year"] == "2024"
    assert rows[0]["doi"] == "10.1000/first"
    assert rows[0]["author"] == "Smith"


def test_load_items_rejects_rows_without_title(tmp_path: Path):
    path = tmp_path / "papers.json"
    path.write_text(json.dumps([{"index": 1}]), encoding="utf-8")
    try:
        batch_download.load_items(path)
    except ValueError as exc:
        assert "missing a title" in str(exc)
    else:
        raise AssertionError("missing title was accepted")


def test_batch_download_writes_manifest_and_resumes(tmp_path: Path, monkeypatch):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,year,title\n1,2024,Test Paper\n", encoding="utf-8")
    calls = {"lookup": 0, "download": 0}

    def fake_lookup(*args, **kwargs):
        calls["lookup"] += 1
        return ["https://example.test/paper.pdf"]

    def fake_download(session, candidates, output_dir, timeout, max_try, **kwargs):
        calls["download"] += 1
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "paper.pdf"
        path.write_bytes(pdf_bytes("Test Paper"))
        return path

    monkeypatch.setattr(batch_download, "resolve_title", fake_lookup)
    monkeypatch.setattr(batch_download, "download_paper", fake_download)

    output = tmp_path / "output"
    code = batch_download.run_batch_download(input_path, output_dir=output, workers=1)
    rows = list(csv.DictReader((output / "download_manifest.csv").open(encoding="utf-8-sig")))
    assert code == 0
    assert rows[0]["status"] == "success"
    assert (output / "1_Test Paper.pdf").exists()
    assert (output / "download_manifest.csv").exists()

    code = batch_download.run_batch_download(input_path, output_dir=output, workers=1)
    rows = list(csv.DictReader((output / "download_manifest.csv").open(encoding="utf-8-sig")))
    assert code == 0
    assert rows[0]["status"] == "already_exists"
    assert calls["lookup"] == 1
    assert calls["download"] == 1


def test_empty_lookup_is_not_cached(tmp_path: Path, monkeypatch):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,year,title\n1,2024,Transient\n", encoding="utf-8")
    monkeypatch.setattr(batch_download, "resolve_title", lambda *args, **kwargs: [])
    code = batch_download.run_batch_download(input_path, output_dir=tmp_path / "output", workers=1)
    assert code == 1
    cache = json.loads((tmp_path / "output" / "candidate_cache.json").read_text(encoding="utf-8"))
    assert cache == {}
    assert (tmp_path / "output" / "doi_review.csv").exists()


def test_batch_config_is_validated_and_can_supply_input(tmp_path: Path):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,title\n1,Test\n", encoding="utf-8")
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"input": str(input_path), "workers": 2, "cache_ttl_days": 7}),
        encoding="utf-8",
    )
    config = batch_download.load_batch_config(config_path)
    assert config["input"] == str(input_path)
    assert batch_download.validate_batch_options(
        input_path=config["input"], timeout=30, max_try=3, workers=2,
        publisher_workers=1, publisher_delay=0, cache_ttl_days=7,
    ) == input_path


def test_batch_config_relative_paths_are_based_on_config_directory(tmp_path: Path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    input_path = config_dir / "papers.csv"
    input_path.write_text("title\nConfigured\n", encoding="utf-8")
    cookie_path = config_dir / "cookies.json"
    cookie_path.write_text("[]", encoding="utf-8")
    config_path = config_dir / "batch.json"
    config_path.write_text(
        json.dumps({"input": "papers.csv", "cookies": "cookies.json", "output": "out"}),
        encoding="utf-8",
    )
    config = batch_download.load_batch_config(config_path)
    for key in ("input", "cookies", "output"):
        value = config.get(key)
        if value and not Path(str(value)).is_absolute():
            config[key] = str(config_path.parent / str(value))
    assert Path(config["input"]) == input_path
    assert Path(config["cookies"]) == cookie_path
    assert Path(config["output"]) == config_dir / "out"


def test_batch_progress_and_temp_directory_cleanup(tmp_path: Path, monkeypatch):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,title\n1,Test\n", encoding="utf-8")
    monkeypatch.setattr(batch_download, "resolve_title", lambda *args, **kwargs: ["https://example.test/paper.pdf"])

    def fake_download(session, candidates, output_dir, timeout, max_try, **kwargs):
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "paper.pdf"
        path.write_bytes(b"%PDF-1.4 offline test")
        return path

    monkeypatch.setattr(batch_download, "download_paper", fake_download)
    messages = []
    output = tmp_path / "output"
    assert batch_download.run_batch_download(
        input_path, output_dir=output, workers=1, progress_callback=messages.append
    ) == 0
    assert any(message.startswith("batch_progress done=1 total=1") for message in messages)
    assert not (output / ".tmp").exists()


def test_batch_does_not_overwrite_existing_pdf_and_writes_relative_manifest_path(tmp_path: Path, monkeypatch):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,title\n1,Same title\n", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    existing = output / "1_Same title.pdf"
    existing.write_bytes(b"old")

    monkeypatch.setattr(batch_download, "resolve_title", lambda *args, **kwargs: ["https://example.test/paper.pdf"])

    def fake_download(session, candidates, output_dir, timeout, max_try, **kwargs):
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "paper.pdf"
        path.write_bytes(b"new")
        return path

    monkeypatch.setattr(batch_download, "download_paper", fake_download)
    assert batch_download.run_batch_download(input_path, output_dir=output, workers=1) == 0
    rows = list(csv.DictReader((output / "download_manifest.csv").open(encoding="utf-8-sig")))
    assert existing.read_bytes() == b"old"
    assert rows[0]["file"] == "1_Same title_2.pdf"
    assert (output / rows[0]["file"]).read_bytes() == b"new"


def test_gui_routes_csv_to_batch_entry(monkeypatch, tmp_path: Path):
    import reference_tool_gui

    paper_list = tmp_path / "papers.csv"
    paper_list.write_text("index,year,title\n1,2024,Test\n", encoding="utf-8")
    messages = []
    called = {}

    def fake_batch(path, **kwargs):
        called["path"] = path
        called.update(kwargs)
        return 0

    monkeypatch.setattr(reference_tool_gui, "run_batch_download", fake_batch)
    instance = reference_tool_gui.ReferenceToolGUI.__new__(reference_tool_gui.ReferenceToolGUI)
    instance._stop_requested = threading.Event()
    instance.log_queue = SimpleNamespace(put=messages.append)
    instance._pipeline_runner({"input": str(paper_list), "output": str(tmp_path / "out"), "cookies": ""})
    assert called["path"] == paper_list
    assert called["workers"] == 16
    assert called["publisher_delay"] == 0.5
    assert called["cancel_event"] is instance._stop_requested
    assert called["max_try"] == 3 and called["retries"] == 1
    assert "__EXIT__:0" in messages


def test_gui_renders_structured_batch_progress():
    import reference_tool_gui

    class Holder:
        value = ""

        def set(self, value):
            self.value = value

    instance = reference_tool_gui.ReferenceToolGUI.__new__(reference_tool_gui.ReferenceToolGUI)
    instance.batch_detail_var = Holder()
    instance.lang_var = SimpleNamespace(get=lambda: "en")
    instance._tr = lambda key: "Batch progress"
    instance._handle_batch_progress(
        "[batch] batch_progress done=3 total=10 success=2 already_exists=1 failed=0"
    )
    assert "3/10" in instance.batch_detail_var.value
    assert "success=2" in instance.batch_detail_var.value


def test_manifest_checkpoint_batches_writes_and_keeps_resume_data(tmp_path, monkeypatch):
    input_path = tmp_path / "papers.csv"
    input_path.write_text("index,title\n" + "".join(f"{i},Paper {i}\n" for i in range(1, 11)), encoding="utf-8")
    monkeypatch.setattr(batch_download, "resolve_title", lambda *args, **kwargs: ["https://example.test/paper.pdf"])
    calls = {"writes": 0}
    original = batch_download.write_manifest
    def tracked(path, rows):
        calls["writes"] += 1
        return original(path, rows)
    def fake_download(session, candidates, directory, timeout, max_try, **kwargs):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "paper.pdf"
        path.write_bytes(b"%PDF-1.4 local benchmark")
        return path
    monkeypatch.setattr(batch_download, "write_manifest", tracked)
    monkeypatch.setattr(batch_download, "download_paper", fake_download)
    output = tmp_path / "out"
    assert batch_download.run_batch_download(input_path, output_dir=output, workers=4, manifest_checkpoint=4) == 0
    assert calls["writes"] == 3  # 4, 8 and 10 rows complete, no duplicate final write.
    assert len(list(csv.DictReader((output / "download_manifest.csv").open(encoding="utf-8-sig")))) == 10
    assert not list(output.glob("*.tmp"))
