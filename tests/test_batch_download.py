from __future__ import annotations

import csv
import json
from types import SimpleNamespace
from pathlib import Path

import batch_download


def test_load_items_supports_csv_and_json(tmp_path: Path):
    csv_path = tmp_path / "papers.csv"
    csv_path.write_text("index,year,title,doi\n1,2024,Test Paper,10.1234/test\n", encoding="utf-8")
    assert batch_download.load_items(csv_path)[0]["title"] == "Test Paper"

    json_path = tmp_path / "papers.json"
    json_path.write_text(json.dumps({"papers": [{"index": 2, "title": "Second"}]}), encoding="utf-8")
    assert batch_download.load_items(json_path)[0]["index"] == "2"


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
        path.write_bytes(b"%PDF-1.4 offline test")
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
    instance.log_queue = SimpleNamespace(put=messages.append)
    instance._pipeline_runner({"input": str(paper_list), "output": str(tmp_path / "out"), "cookies": ""})
    assert called["path"] == paper_list
    assert "__EXIT__:0" in messages


def test_gui_renders_structured_batch_progress():
    import reference_tool_gui

    class Holder:
        value = ""

        def set(self, value):
            self.value = value

    instance = reference_tool_gui.ReferenceToolGUI.__new__(reference_tool_gui.ReferenceToolGUI)
    instance.batch_detail_var = Holder()
    instance._tr = lambda key: "Batch progress"
    instance._handle_batch_progress(
        "[batch] batch_progress done=3 total=10 success=2 already_exists=1 failed=0"
    )
    assert "3/10" in instance.batch_detail_var.value
    assert "success=2" in instance.batch_detail_var.value
