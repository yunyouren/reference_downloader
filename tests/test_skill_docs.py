from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SKILL_PATHS = [ROOT / "skills/paper-download/SKILL.md", ROOT / ".claude/skills/paper-download/skill.md"]


def test_skill_copies_match_and_have_valid_frontmatter():
    texts = [path.read_text(encoding="utf-8") for path in SKILL_PATHS]
    assert texts[0] == texts[1]
    for text in texts:
        assert text.startswith("---\nname: paper-download\n")
        assert len(text.splitlines()) < 500


def test_skill_does_not_bundle_or_run_an_installer():
    text = SKILL_PATHS[0].read_text(encoding="utf-8").lower()
    assert "不捆绑下载程序或 python 安装器" in text
    assert "不要为完成单个请求自动下载仓库、安装依赖或创建环境" in text
    assert not (SKILL_PATHS[0].parent / "scripts" / "run_skill.py").exists()
    assert not (SKILL_PATHS[1].parent / "scripts" / "run_skill.py").exists()


def test_skill_names_only_project_entrypoints_that_exist():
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
        assert f"`{command}`" in text
        assert entrypoints[command] == target
        assert target.split(":")[0] in modules
        assert (ROOT / f"{target.split(':')[0]}.py").is_file()


def test_skill_describes_direct_processing_and_cookie_safety():
    text = SKILL_PATHS[0].read_text(encoding="utf-8")
    assert "纯文本列表整理" in text
    assert "直接读取文件并提取内容" in text
    assert "保持登录浏览器窗口打开" in text
    assert "不输出 Cookie 内容" in text
