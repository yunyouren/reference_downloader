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


def test_skill_does_not_require_project_installation_and_supports_task_code():
    text = SKILL_PATHS[0].read_text(encoding="utf-8").lower()
    assert "不要求用户安装本项目、cli、gui、连接器或 python 依赖" in text
    assert "ai 可针对任务编写并运行小段代码" in text
    assert "它们都是可选执行方式" in text
    assert "不要把安装本项目 gui/cli 作为唯一解决办法" in text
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
    assert "对已提供且当前可读的 PDF" in text
    assert "不要关闭窗口" in text
    assert "Cookie 属于敏感凭据" in text


def test_skill_does_not_make_cli_gui_or_connector_a_download_prerequisite():
    text = SKILL_PATHS[0].read_text(encoding="utf-8").lower()
    assert "本会话是否有网络访问及代码执行能力" in text
    assert "优先使用 python 标准库" in text
    assert "它们不是 skill 的依赖" in text
    assert "需要单独安装 cli/gui" not in text
    assert "实际下载需要已有 cli" not in text
