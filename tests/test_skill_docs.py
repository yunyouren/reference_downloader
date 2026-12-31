"""Exercise the actual example from the standalone Skill without project imports."""
import ast
import os
import re
import subprocess
import sys
import threading
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.pdf_files import is_readable_pdf
from test_download_reliability import pdf_bytes

ROOT = Path(__file__).resolve().parents[1]
SKILL_PATHS = [ROOT / "skills/paper-download/SKILL.md", ROOT / ".claude/skills/paper-download/skill.md"]
SKILL = SKILL_PATHS[0].read_text(encoding="utf-8")


def example():
    blocks = []
    for name in ("batch_download", "browser_download", "pdf_verify"):
        rel = f"references/{name}.md"
        assert rel in SKILL
        src, mirror = [path.parent / rel for path in SKILL_PATHS]
        assert src.read_bytes() == mirror.read_bytes()
        blocks.extend(re.findall(r"```python\n(.*?)\n```", src.read_text("utf8"), re.DOTALL))
    return "\n".join(blocks)


def test_skill_is_a_single_file_with_matching_mirror():
    assert SKILL_PATHS[0].read_bytes() == SKILL_PATHS[1].read_bytes()
    match = re.match(r"^---\nname: paper-download\ndescription: ([^\n]{20,1024})\n---\n", SKILL)
    assert match and all(word in match[1] for word in ("论文", "下载", "DOI", "参考文献"))
    assert len(SKILL.splitlines()) < 120
    for path in SKILL_PATHS:
        assert {p.relative_to(path.parent).as_posix() for p in path.parent.rglob("*.py")} == {
            "examples/resolve.py", "examples/watch.py",
            "examples/issue.py", "examples/organize.py", "examples/run.py", "examples/scheduler.py"
        }
    for node in ast.walk(ast.parse(example())):
        if isinstance(node, ast.Import):
            assert all(item.name.split(".")[0] in sys.stdlib_module_names for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module.split(".")[0] in sys.stdlib_module_names


def test_skill_scope_and_privacy():
    assert "安装本项目" not in SKILL and "pip install" not in SKILL
    assert "不要关闭" in SKILL and "Cookie" in SKILL
    assert "待复核" in SKILL and "候选 DOI" in SKILL
    assert "仅整理" in SKILL and "不联网" in SKILL
    assert "docs/skill_validation.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert (ROOT / "docs/skill_validation.md").is_file()


def test_packaged_entrypoints_exist():
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib

    expected = {
        "paper-download": "download_paper:main",
        "reference-batch": "batch_download:main",
        "reference-tool": "reference_tool:main",
        "reference-docx": "run_docx_refs:main",
        "reference-check-cookie": "check_cookie:main",
        "reference-browser-cookies": "browser_cookie_bridge:main",
    }
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    entrypoints = metadata["project"]["scripts"]
    modules = set(metadata["tool"]["setuptools"]["py-modules"])
    for command, target in expected.items():
        assert entrypoints[command] == target
        assert target.split(":")[0] in modules
        assert (ROOT / f"{target.split(':')[0]}.py").is_file()


@pytest.fixture(scope="module")
def local_http():
    good = pdf_bytes("Independent example")
    responses = {
        "/ok": good,
        "/header": b"%PDF-",
        "/stub": b"%PDF-1.7\nminimal test pdf",
        "/truncated": good[:len(good)//2],
        "/html": b"<html>Sign in</html>",
        "/interrupted": good,
        "/partial": good,
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = responses[self.path]
            self.send_response(206 if self.path == "/partial" else 200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(payload) + int(self.path == "/interrupted")))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", good
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_skill_download_in_isolated_interpreter(tmp_path, local_http):
    url, good = local_http
    env = dict(os.environ, NO_PROXY="127.0.0.1,localhost")
    command = example() + '\nimport sys\ndownload_pdf(sys.argv[1], "candidate.pdf")'
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", command, url + "/ok"],
                   cwd=tmp_path, env=env, check=True, timeout=20)
    path = tmp_path / "candidate.pdf"
    assert path.read_bytes() == good and is_readable_pdf(path)


@pytest.mark.parametrize("case", ["html", "stub", "header", "truncated", "interrupted", "partial"])
def test_skill_rejects_bad_response_and_cleans_own_temp(case, tmp_path, local_http, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    url, _ = local_http
    namespace = {}
    exec(example(), namespace)
    dest = tmp_path / "paper.pdf"
    with pytest.raises((ValueError, IncompleteRead, OSError)):
        namespace["download_pdf"](url + "/" + case, str(dest))
    assert not list(tmp_path.iterdir())


def test_skill_never_replaces_existing_file_or_shared_part(tmp_path, local_http, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    url, _ = local_http
    namespace = {}
    exec(example(), namespace)
    dest = tmp_path / "paper.pdf"
    original = pdf_bytes("Keep original")
    dest.write_bytes(original)
    other = tmp_path / "paper.pdf.part"
    other.write_bytes(b"other job")
    with pytest.raises(FileExistsError):
        namespace["download_pdf"](url + "/ok", str(dest))
    assert dest.read_bytes() == original and other.read_bytes() == b"other job"
    assert set(tmp_path.iterdir()) == {dest, other}


def test_batch_resume_retry_and_host_pause(monkeypatch):
    ns = {}
    exec(example(), ns)
    monkeypatch.setitem(ns, "sleep", lambda _: None)
    calls = []
    barrier = threading.Barrier(2)

    def run(task):
        calls.append(task)
        if task == "login":
            barrier.wait(timeout=3)
            raise ns["HostPaused"]()
        if task == "slow" and calls.count(task) == 1:
            barrier.wait(timeout=3)
            raise TimeoutError()
        return "ok"

    jobs = [(1, "a", "old"), (2, "A", "login"), (3, "a", "skip"),
            (4, "b", "slow"), (4, "b", "duplicate"), (5, "b", "new")]
    assert dict(ns["batch"](jobs, {1}, run)) == {
        2: "paused", 3: "paused", 4: "ok", 5: "ok"
    }
    assert sorted(calls) == ["login", "new", "slow", "slow"]
    assert not list(ns["batch"](jobs, set(range(1, 6)), run))


def test_delayed_browser_file(tmp_path):
    ns = {}
    exec(example(), ns)
    snapshot, candidates = ns["snapshot"], ns["candidates"]
    (tmp_path / "old.pdf").touch()
    before = snapshot(tmp_path)
    partial = tmp_path / "new.pdf.crdownload"
    partial.write_bytes(b"partial")
    assert snapshot(tmp_path) == before
    path = partial.rename(tmp_path / "new_1.PDF")
    previous = snapshot(tmp_path)
    path.write_bytes(b"completed")
    current = snapshot(tmp_path)
    assert not list(candidates(before, previous, current))
    assert list(candidates(before, current, snapshot(tmp_path))) == [path]


def test_first_page_identity():
    ns = {}
    exec(example(), ns)
    extract = ns["ieee_primary"]
    label = "Digital Object Identifier 10.1109/Test.123"
    assert extract(label + ".\n" + label) == "10.1109/test.123"
    assert extract(label + "\n" + label + "4") == ""
    assert extract("References 10.1109/Test.123") == ""
    check = ns["verify"]
    args = ("<i>q</i>-axis 2", "José Li", "10.1000/A")
    text = "Q axis 2 Jose Li"
    assert check(*args, text, "10.1000/a") == "match"
    assert check(*args, text + " References 10.1000/A", "10.1000/B") == "conflict"
    for heading in ("Q axis 3 Jose Li", "Q axis 2 Other", ""):
        assert check(*args, heading, args[2]) == "review"
    assert check(*args, text, "") == "review"
