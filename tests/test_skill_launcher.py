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


def test_isolated_runtime_bootstrap_is_cached_and_updates_explicitly(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    calls = []

    class FakeEnvironment:
        def __init__(self, **kwargs):
            pass
        def create(self, path):
            executable = path / ("Scripts/python.exe" if launcher.os.name == "nt" else "bin/python")
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.touch()

    monkeypatch.setattr(launcher.venv, "EnvBuilder", FakeEnvironment)
    monkeypatch.setattr(launcher, "_run_checked", lambda command: calls.append(command))
    python = launcher._ensure_runtime(runtime, update=False)
    assert python.is_file()
    assert len(calls) == 1
    assert calls[0][-1] == launcher.REPOSITORY_URL
    launcher._ensure_runtime(runtime, update=False)
    assert len(calls) == 1
    launcher._ensure_runtime(runtime, update=True)
    assert len(calls) == 2
    assert "--force-reinstall" in calls[1]
