import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SKILL_PATHS = [ROOT / "skills/paper-download/SKILL.md", ROOT / ".claude/skills/paper-download/skill.md"]


def test_skill_copies_match_and_have_valid_frontmatter():
    texts = [path.read_text(encoding="utf-8") for path in SKILL_PATHS]
    assert texts[0] == texts[1]
    for text in texts:
        assert text.startswith("---\nname: paper-download\n")
        assert len(text.splitlines()) < 500


def test_skill_validation_guide_is_linked_and_has_three_scenarios():
    guide = ROOT / "docs/skill_validation.md"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    text = guide.read_text(encoding="utf-8")
    assert guide.is_file()
    assert "docs/skill_validation.md" in readme
    assert "场景一，纯文本清单" in text
    assert "场景二，元数据复核" in text
    assert "场景三，实际文件下载" in text
    assert "%PDF-" in text
    assert "不应启动网络下载" in text


def test_skill_does_not_require_project_installation_and_supports_task_code():
    text = SKILL_PATHS[0].read_text(encoding="utf-8").lower()
    assert "不要求安装本项目、cli、gui、连接器或 python 依赖" in text
    assert "按任务编写并运行代码" in text
    assert "它们属于可选执行方式" in text
    assert "不应仅为使用 skill 自动安装" in text
    assert not (SKILL_PATHS[0].parent / "scripts" / "run_skill.py").exists()
    assert not (SKILL_PATHS[1].parent / "scripts" / "run_skill.py").exists()


def test_optional_project_entrypoints_exist_without_becoming_skill_requirements():
    import tomllib
    text = SKILL_PATHS[0].read_text(encoding="utf-8")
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
    assert "可选的项目工具" in text
    assert "它们不是 Skill 的依赖" in text


def test_skill_describes_direct_processing_and_cookie_safety():
    text = SKILL_PATHS[0].read_text(encoding="utf-8")
    assert "清单整理" in text
    assert "对当前会话已有的 PDF" in text
    assert "不要关闭登录窗口" in text
    assert "Cookie 属于敏感凭据" in text


def test_skill_does_not_make_cli_gui_or_connector_a_download_prerequisite():
    text = SKILL_PATHS[0].read_text(encoding="utf-8").lower()
    assert "检查会话是否能访问网络和运行代码" in text
    assert "优先为当前任务写小段 python 标准库代码" in text
    assert "它们不是 skill 的依赖" in text
    assert "需要单独安装 cli/gui" not in text
    assert "实际下载需要已有 cli" not in text


def test_skill_has_explicit_routing_boundaries_and_proof_based_completion():
    text = SKILL_PATHS[0].read_text(encoding="utf-8")
    assert "什么时候使用" in text
    assert "不启动本 Skill 的下载流程" in text
    assert "常见错误判断" in text
    assert "红线信号" in text
    assert "完成检查" in text
    assert "成功文件通过 PDF 签名和基本可读性检查" in text


def test_skill_description_covers_positive_and_nearby_negative_requests():
    description = SKILL_PATHS[0].read_text(encoding="utf-8").split("---", 2)[1]
    should_trigger = ["论文清单", "参考文献", "DOI", "下载"]
    should_not_trigger = ["普通写作", "与论文文件无关的问答"]
    for phrase in should_trigger + should_not_trigger:
        assert phrase in description


def test_embedded_standard_library_download_example_works_with_local_pdf():
    text = SKILL_PATHS[0].read_text(encoding="utf-8")
    match = re.search(r"```python\n(?P<code>.*?)\n```", text, re.DOTALL)
    assert match, "Skill must contain a copyable Python example"
    code = match.group("code")
    compile(code, "paper-download-skill-example.py", "exec")
    namespace = {}
    exec(code, namespace)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"%PDF-1.7\nminimal test pdf"
            if self.path == "/html":
                body = b"<html>login</html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with TemporaryDirectory() as directory:
            output = Path(directory) / "paper.pdf"
            result = namespace["download_pdf"](
                f"http://127.0.0.1:{server.server_port}/pdf", str(output)
            )
            assert result == output
            assert output.read_bytes().startswith(b"%PDF-")

            rejected = Path(directory) / "login.pdf"
            try:
                namespace["download_pdf"](
                    f"http://127.0.0.1:{server.server_port}/html", str(rejected)
                )
            except ValueError as error:
                assert "PDF" in str(error)
            else:
                raise AssertionError("HTML response must be rejected")
            assert not rejected.exists()
    finally:
        server.shutdown()
        thread.join(timeout=3)
