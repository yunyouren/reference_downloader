#!/usr/bin/env python3
"""Build the standalone Skill archive or Windows desktop distribution."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT_DIR = Path(__file__).resolve().parents[1]
DIST_DIR = ROOT_DIR / "dist"
BUILD_DIR = ROOT_DIR / "build"

# Only public samples are bundled. Python modules are collected as imports,
# never by recursively copying source folders, caches or local state.
DATA_FILES = [
    ("LICENSE", "."),
    ("config/reference_tool.config.example.json", "."),
    ("config/batch_download.config.example.json", "config"),
    ("config/papers.example.csv", "config"),
    ("config/domain_cookies.example.json", "config"),
]
RELEASE_FILES = {
    "README.md": "gui/README.md",
    "LICENSE": "LICENSE",
    **{path: path for path in (
        "config/reference_tool.config.example.json", "config/batch_download.config.example.json",
        "config/papers.example.csv", "config/domain_cookies.example.json",
        "docs/cookies_setup_guide.md", "scripts/run_batch_download.ps1",
        "scripts/run_check_cookie.ps1", "scripts/run_reference_tool.ps1",
        "scripts/run_browser_cookie_bridge.ps1",
    )},
}
HTTP_IMPORTS = ["pypdf", "requests", "requests.adapters", "requests.cookies", "requests.sessions", "urllib3"]
BROWSER_IMPORTS = ["websocket", "websocket._core"]
PIPELINE_IMPORTS = HTTP_IMPORTS + BROWSER_IMPORTS + ["tqdm", "xml.etree.ElementTree"]
TARGETS = {
    "ReferenceTool": ("reference_tool_gui.py", PIPELINE_IMPORTS + [
        "tkinter", "tkinter.filedialog", "tkinter.messagebox", "tkinter.scrolledtext", "tkinter.ttk",
    ]),
    "reference_tool": ("reference_tool.py", PIPELINE_IMPORTS),
    "batch_download": ("batch_download.py", HTTP_IMPORTS),
    "check_cookie": ("check_cookie.py", HTTP_IMPORTS),
    "browser_cookie_bridge": ("browser_cookie_bridge.py", BROWSER_IMPORTS),
}

EXCLUDE_MODULES = [
    "torch", "torchvision", "torchaudio",
    "tensorflow", "keras",
    "scipy", "numpy", "pandas",
    "matplotlib", "seaborn",
    "cv2", "opencv",
    "sklearn", "scikit-learn",
    "jupyter", "ipython", "notebook",
    "pytest", "sphinx",
    "sympy",
    "sqlalchemy",
    "lxml",
    "win32com", "pythoncom", "pywintypes",
    "pygments",
    "openpyxl",
    "fsspec",
]


def build_skill_archive(dist: Path) -> Path:
    """Package only public instructions and their optional examples."""
    members = {}
    for name in ("SKILL.md", "references/batch_download.md",
                 "references/browser_download.md", "references/pdf_verify.md",
                 "examples/resolve.py", "examples/watch.py",
                 "examples/issue.py", "examples/organize.py", "examples/run.py", "examples/scheduler.py"):
        data = (ROOT_DIR / "skills/paper-download" / name).read_bytes()
        mirror = ROOT_DIR / ".claude/skills/paper-download" / (name.lower())
        if data != mirror.read_bytes():
            raise ValueError(f"Skill copies differ for {name}")
        members[f"paper-download/{name}"] = data
    dist.mkdir(parents=True, exist_ok=True)
    target = dist / "paper-download.zip"
    with NamedTemporaryFile(dir=dist, suffix=".zip", delete=False) as fp:
        temp = Path(fp.name)
    try:
        with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        with ZipFile(temp) as archive:
            if archive.namelist() != list(members) or any(
                archive.read(name) != data for name, data in members.items()
            ):
                raise RuntimeError("Skill archive verification failed")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def build_target(name: str, *, clean: bool) -> None:
    script, imports = TARGETS[name]
    cmd = [
        sys.executable, "-m", "PyInstaller", f"--name={name}",
        "--windowed" if name == "ReferenceTool" else "--console", "--onefile", "--noconfirm",
        "--distpath", str(DIST_DIR), "--workpath", str(BUILD_DIR), "--specpath", str(BUILD_DIR),
    ]
    if clean:
        cmd.append("--clean")
    for mod in EXCLUDE_MODULES:
        cmd.extend(["--exclude-module", mod])
    if name not in {"ReferenceTool", "reference_tool"}:
        cmd.extend(["--exclude-module", "pdfplumber", "--exclude-module", "PIL"])
    for mod in imports:
        cmd.extend(["--hidden-import", mod])
    for path, dest in DATA_FILES:
        cmd.extend(["--add-data", f"{ROOT_DIR / path}{os.pathsep}{dest}"])
    cmd.append(str(ROOT_DIR / script))
    subprocess.run(cmd, cwd=ROOT_DIR, check=True)
    exe = DIST_DIR / f"{name}.exe"
    if not exe.is_file():
        raise FileNotFoundError(exe)
    print(f"[OK] {exe.name} ({exe.stat().st_size / 1024 / 1024:.1f} MiB)")


def create_release_package(names) -> Path:
    release = DIST_DIR / "ReferenceTool_Release"
    release.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy2(DIST_DIR / f"{name}.exe", release)
    for dest, source in RELEASE_FILES.items():
        target = release / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT_DIR / source, target)
    (release / "cookies").mkdir(exist_ok=True)
    (release / "使用说明.txt").write_text(
        "双击 ReferenceTool.exe 启动。\n"
        "首次试用可选择 config/papers.example.csv，指定输出目录后点击运行。\n"
        "两篇公开论文无需登录。使用机构权限时请登录并保持浏览器打开。\n"
        "清单任务的结果见 download_manifest.csv，待复核文件见 review_pdfs。\n"
        "停止后保持输入和输出位置不变，点击继续未完成项。\n"
        "详细操作和权限说明见 README.md。\n", encoding="utf-8-sig")
    return release


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-only", action="store_true", help="Build only paper-download.zip using the standard library")
    parser.add_argument("--cli", action="store_true", help="Also build the reference CLI")
    parser.add_argument("--batch", action="store_true", help="Also build the batch downloader")
    parser.add_argument("--cookie-check", action="store_true", help="Also build the cookie checker")
    parser.add_argument("--all", action="store_true", help="Build all executables and the separate Skill ZIP")
    parser.add_argument("--no-clean", action="store_true", help="Reuse the PyInstaller cache")
    args = parser.parse_args()
    if args.skill_only or args.all:
        print(f"[OK] {build_skill_archive(DIST_DIR)}")
    if args.skill_only:
        return 0
    names = ["ReferenceTool"]
    for flag, name in [(args.cli, "reference_tool"), (args.batch, "batch_download"),
                       (args.cookie_check, "check_cookie"), (False, "browser_cookie_bridge")]:
        if args.all or flag:
            names.append(name)
    # Leave earlier distributions and user-created files alone.
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    for name in names:
        build_target(name, clean=not args.no_clean)
    print(f"[OK] {create_release_package(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
