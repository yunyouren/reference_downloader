from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "paper-download" / "scripts" / "run_skill.py"
spec = importlib.util.spec_from_file_location("paper_download_skill_launcher", SCRIPT)
launcher = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(launcher)


def test_find_repository_from_both_skill_install_paths():
    assert launcher._find_source(ROOT / "skills" / "paper-download") == ROOT
    assert launcher._find_source(ROOT / ".claude" / "skills" / "paper-download") == ROOT


def test_local_command_reuses_project_virtual_environment():
    source = ROOT.resolve()
    command = launcher.build_command(task="batch", task_args=["--help"], source=source,
                                     runtime=ROOT / ".test_artifacts" / "unused", update=False)
    assert Path(command[0]).resolve() == (ROOT / ".venv" / "Scripts" / "python.exe").resolve()
    assert Path(command[1]).resolve() == (ROOT / "batch_download.py").resolve()
    assert command[2:] == ["--help"]


def test_installed_command_uses_public_entrypoint(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    python = runtime / "venv" / "Scripts" / "python.exe"
    monkeypatch.setattr(launcher, "_ensure_runtime", lambda *args, **kwargs: python)
    command = launcher.build_command(task="check-cookie", task_args=["--format", "text"], source=None,
                                     runtime=runtime, update=False)
    assert command[0].endswith("reference-check-cookie.exe")
    assert command[1:] == ["--format", "text"]


def test_skill_copies_are_in_sync():
    other = ROOT / ".claude" / "skills" / "paper-download" / "scripts" / "run_skill.py"
    assert SCRIPT.read_bytes() == other.read_bytes()


def test_tasks_are_stable_and_cover_all_public_workflows():
    assert set(launcher.TASKS) == {
        "download", "batch", "reference", "docx", "check-cookie", "browser-cookies", "gui"
    }


def test_doctor_runs_without_initializing_runtime(capsys):
    assert launcher.main(["doctor"]) == 0
    report = __import__("json").loads(capsys.readouterr().out)
    assert report["skill"] == "paper-download"
    assert report["python_supported"] is True
    assert report["network_install_required"] is False


def test_isolated_runtime_bootstrap_caches_core_and_adds_task_dependencies(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    calls = []
    installed = set()

    class FakeEnvironment:
        def __init__(self, **kwargs):
            pass
        def create(self, path):
            executable = path / ("Scripts/python.exe" if launcher.os.name == "nt" else "bin/python")
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.touch()

    monkeypatch.setattr(launcher.venv, "EnvBuilder", FakeEnvironment)
    def record(command):
        calls.append(command)
        for name in ["tqdm", "pdfplumber", "python-docx", "websocket-client"]:
            if name in command:
                installed.add(name)
    monkeypatch.setattr(launcher, "_run_checked", record)
    monkeypatch.setattr(launcher, "_distribution_installed", lambda python, name: name in installed)
    python = launcher._ensure_runtime(runtime, update=False, task="download")
    assert python.is_file() and len(calls) == 1
    assert launcher.REPOSITORY_URL in calls[0]
    launcher._ensure_runtime(runtime, update=False, task="download")
    assert len(calls) == 1
    launcher._ensure_runtime(runtime, update=False, task="docx")
    assert len(calls) == 2 and "python-docx>=0.8" in calls[1]
    assert calls[1][0] == str(python) and "install" in calls[1]
    launcher._ensure_runtime(runtime, update=False, task="browser-cookies")
    assert len(calls) == 3 and "websocket-client>=1.8" in calls[2]
    launcher._ensure_runtime(runtime, update=True, task="batch")
    assert len(calls) == 4 and "--force-reinstall" in calls[3]


def test_core_tasks_need_no_optional_dependencies():
    assert launcher.TASK_EXTRAS["download"] == []
    assert launcher.TASK_EXTRAS["batch"] == []
    assert launcher.TASK_EXTRAS["check-cookie"] == []
    assert launcher.TASK_EXTRAS["browser-cookies"] == ["websocket-client>=1.8"]
    import tomllib
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["dependencies"] == ["requests>=2.28", "pypdf>=3.0"]
    assert "fonttools" not in str(metadata["project"]["dependencies"]).lower()


def test_project_environment_reused_only_when_feature_dependencies_exist(monkeypatch, tmp_path):
    source = ROOT.resolve()
    runtime = tmp_path / "runtime"
    project_python = source / ".venv" / "Scripts" / "python.exe"
    ensured = []
    monkeypatch.setattr(launcher, "_distribution_installed", lambda python, name: True)
    command = launcher.build_command(task="docx", task_args=["--help"], source=source,
                                     runtime=runtime, update=False)
    assert Path(command[0]).resolve() == project_python.resolve()
    monkeypatch.setattr(launcher, "_distribution_installed", lambda python, name: False)
    def fake_runtime(path, **kwargs):
        ensured.append(kwargs)
        return path / "venv" / "Scripts" / "python.exe"
    monkeypatch.setattr(launcher, "_ensure_runtime", fake_runtime)
    command = launcher.build_command(task="docx", task_args=["--help"], source=source,
                                     runtime=runtime, update=False)
    assert ensured and ensured[0]["task"] == "docx"
    assert Path(command[1]).resolve() == (source / "run_docx_refs.py").resolve()
