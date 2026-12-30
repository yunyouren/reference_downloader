#!/usr/bin/env python3
"""Self-contained launcher for the paper-download skill.

The skill folder can live inside this repository or be copied elsewhere. In a
standalone copy, the first invocation creates a private virtual environment
under the user's profile and installs the project from GitHub. Credentials and
cookie values are never read or printed by this launcher.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import venv
from pathlib import Path

REPOSITORY_URL = "https://github.com/yunyouren/reference_downloader/archive/refs/heads/main.zip"
REPOSITORY_SOURCE_URL = "git+https://github.com/yunyouren/reference_downloader.git"
DEFAULT_RUNTIME = Path.home() / ".reference_downloader" / "skill-runtime"
TASKS = {
    "download": ("download_paper.py",),
    "batch": ("batch_download.py",),
    "reference": ("reference_tool.py",),
    "docx": ("run_docx_refs.py",),
    "check-cookie": ("check_cookie.py",),
    "browser-cookies": ("browser_cookie_bridge.py",),
    "gui": ("-m", "gui"),
}
TASK_EXTRAS = {
    "download": [],
    "batch": [],
    "reference": ["pdfplumber>=0.7"],
    "docx": ["python-docx>=0.8"],
    "check-cookie": [],
    "browser-cookies": ["websocket-client>=1.8"],
    "gui": ["pdfplumber>=0.7", "python-docx>=0.8", "websocket-client>=1.8"],
}
INSTALLED_TASKS = {
    "download": "paper-download",
    "batch": "reference-batch",
    "reference": "reference-tool",
    "docx": "reference-docx",
    "check-cookie": "reference-check-cookie",
    "browser-cookies": "reference-browser-cookies",
    "gui": "reference-tool-gui",
}


def _find_source(start: Path) -> Path | None:
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "batch_download.py").is_file():
            return candidate
    configured = os.environ.get("REFERENCE_DOWNLOADER_SOURCE", "").strip()
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


def _venv_python(runtime: Path) -> Path:
    relative = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
    return runtime / "venv" / relative


def _project_python(source: Path) -> Path | None:
    folder = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    candidates = [source / ".venv" / folder, source / "venv" / folder]
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def _run_checked(command: list[str]) -> None:
    result = subprocess.run(command, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def _ensure_runtime(runtime: Path, *, update: bool, source: Path | None = None, task: str = "batch") -> Path:
    python = _venv_python(runtime)
    if not python.is_file():
        runtime.mkdir(parents=True, exist_ok=True)
        venv.EnvBuilder(with_pip=True, clear=False).create(runtime / "venv")
    marker = runtime / "installed.json"
    extras = TASK_EXTRAS[task]
    try:
        installed = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
    except (OSError, json.JSONDecodeError):
        installed = None
    source_key = str(source) if source else None
    core_ready = isinstance(installed, dict) and installed.get("source") == source_key and installed.get("repository") == REPOSITORY_URL
    if update or not core_ready:
        package = str(source) if source else REPOSITORY_URL
        command = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade"]
        if update:
            command.append("--force-reinstall")
        command.append(package)
        _run_checked(command)
    missing = [name for name in extras if not _distribution_installed(python, name.split(">=", 1)[0])]
    if update and extras:
        missing = list(extras)
    if missing:
        dependency_command = [str(python), "-m", "pip", "install", "--disable-pip-version-check"]
        if update:
            dependency_command.append("--force-reinstall")
        _run_checked([*dependency_command, *missing])
    marker_value = {"source": source_key, "repository": REPOSITORY_URL,
                    "installed_extras": sorted(set(extras) | (set(installed.get("installed_extras", [])) if isinstance(installed, dict) else set()))}
    marker.write_text(json.dumps(marker_value, indent=2) + "\n", encoding="utf-8")
    return python

def _distribution_installed(python: Path, package: str) -> bool:
    probe = subprocess.run([str(python), "-c", "import importlib.metadata as m,sys\ntry: m.version(sys.argv[1])\nexcept m.PackageNotFoundError: raise SystemExit(1)", package],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return probe.returncode == 0


def _installed_executable(runtime: Path, task: str) -> Path:
    folder = "Scripts" if os.name == "nt" else "bin"
    executable = runtime / "venv" / folder / INSTALLED_TASKS[task]
    return executable.with_suffix(".exe") if os.name == "nt" else executable


def _local_command(source: Path, task: str, args: list[str]) -> list[str]:
    target = TASKS[task]
    return [str(source / target[0]), *target[1:], *args] if target[0] != "-m" else ["-m", "gui", *args]


def build_command(*, task: str, task_args: list[str], source: Path | None,
                  runtime: Path, update: bool) -> list[str]:
    if task not in TASKS:
        raise ValueError(f"unknown task: {task}")
    if source is not None:
        if not (source / "pyproject.toml").is_file():
            raise ValueError(f"source directory has no pyproject.toml: {source}")
        project_python = _project_python(source)
        missing = [name for name in TASK_EXTRAS[task]
                   if project_python and not _distribution_installed(project_python, name.split(">=", 1)[0])]
        if project_python and not missing:
            executable = project_python
        else:
            executable = _ensure_runtime(runtime, update=update, source=source, task=task)
        target = _local_command(source, task, task_args)
        return [str(executable), *target]
    _ensure_runtime(runtime, update=update, task=task)
    executable = _installed_executable(runtime, task)
    if not executable.is_file():
        _ensure_runtime(runtime, update=True, task=task)
    return [str(_installed_executable(runtime, task)), *task_args]


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run the paper-download skill with an isolated runtime")
    result.add_argument("--source", help="Existing reference_downloader checkout")
    result.add_argument("--runtime", type=Path, default=DEFAULT_RUNTIME, help="Private runtime directory")
    result.add_argument("--update", action="store_true", help="Update the isolated runtime before running")
    result.add_argument("task", choices=[*TASKS, "doctor"])
    result.add_argument("task_args", nargs=argparse.REMAINDER)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    skill_dir = Path(__file__).resolve().parents[1]
    runtime = args.runtime.expanduser().resolve()
    source = Path(args.source).expanduser().resolve() if args.source else _find_source(skill_dir)
    if args.task == "doctor":
        print(json.dumps({"skill": "paper-download", "source": str(source) if source else None,
                          "runtime": str(runtime), "python": sys.version.split()[0],
                          "python_supported": sys.version_info >= (3, 10),
                          "network_install_required": source is None,
                          "runtime_ready": bool(_project_python(source)) if source else _installed_executable(runtime, "batch").is_file(),
                          "tasks": sorted(TASKS)}, ensure_ascii=False))
        return 0
    try:
        command = build_command(task=args.task, task_args=args.task_args,
                                source=source, runtime=runtime, update=args.update)
    except (OSError, ValueError) as exc:
        print(f"Skill setup failed: {exc}", file=sys.stderr)
        return 2
    return subprocess.run(command, cwd=str(source) if source else None, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
