---
name: paper-download
description: 论文下载工具。一个 Skill 覆盖 DOI、标题、URL、PDF/DOCX 参考文献清单、CSV/JSON 批量下载、Cookie 检查、断点续传和 PDF 身份校验。
---

# Paper Download Skill

这个 Skill 文件夹包含下载工作流和跨平台启动脚本。AI 根据用户输入选择单篇、参考文献批量或清单批量模式，由启动脚本准备隔离运行环境并调用项目下载工具。

## 独立安装和统一入口

安装时请保留整个 `paper-download` Skill 文件夹，包括 `scripts/run_skill.py`。在 Codex、Claude Code 或兼容的 Agent Skill 环境中，先用 AI 平台的常规方式安装该文件夹。后续不需要切换到项目仓库目录，也不需要先手动运行 `pip install`。

每个任务都通过随 Skill 附带的启动脚本执行。将 `$SKILL_DIR` 替换为当前 Skill 文件夹的实际路径，并先确认本机 Python 3.10 或更新版本可运行：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" doctor
python "$SKILL_DIR/scripts/run_skill.py" download --doi "10.1109/xxx" --output outputs/paper
python "$SKILL_DIR/scripts/run_skill.py" batch --input papers.csv --output outputs/papers
python "$SKILL_DIR/scripts/run_skill.py" reference --input source.pdf --output outputs/references
python "$SKILL_DIR/scripts/run_skill.py" docx --input source.docx --output outputs/references
python "$SKILL_DIR/scripts/run_skill.py" check-cookie --cookies "$HOME/.reference_downloader/cookies/ieee.json" --doi 10.1109/TPEL.2022.3192052
python "$SKILL_DIR/scripts/run_skill.py" browser-cookies --output "$HOME/.reference_downloader/cookies/ieee.json"
```

首次使用时，启动脚本会在用户目录 `.reference_downloader/skill-runtime` 创建独立 Python 环境，并从项目 GitHub 仓库安装代码。后续复用这个环境。更新 Skill 运行组件时在任务名之前加入 `--update`，例如：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" --update batch --input papers.csv --output outputs/papers
```

如果 Skill 文件夹位于项目仓库中，启动脚本会直接使用仓库 `.venv`。也可以显式指定已有源码目录 `--source "C:\path\to\reference_downloader"`。AI 调用 CLI 时，使用当前操作系统支持的 Shell 转义路径和参数。

启动器通过项目已有的命令行入口提供完整功能：单篇下载、清单批量、PDF/DOCX 参考文献、Cookie 检查和浏览器桥接。无需为 Skill 另外复制一份下载引擎。

| 任务 | 启动器任务名 |
|---|---|
| DOI、标题或 URL 下载单篇论文 | `download` |
| CSV/JSON 清单批量下载 | `batch` |
| 从源论文 PDF 提取参考文献 | `reference` |
| DOCX 参考文献下载 | `docx` |
| Cookie 有效性检查 | `check-cookie` |
| 自动打开浏览器并提取 IEEE Cookie | `browser-cookies` |
| 桌面 GUI | `gui` |

## Cookie 使用提醒

如果用户提供机构 Cookie，必须先提醒用户保持浏览器登录状态、浏览器窗口和机构登录页面不要关闭。下载、重试、Cookie 检查和人工复核完成前都保持打开。浏览器关闭或登录状态失效可能让后续请求返回 401/403，即使 Cookie 文件本身仍然存在也不代表还能访问全文。

如果用户还没有 Cookie，优先使用浏览器桥接入口：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" browser-cookies --output "$HOME/.reference_downloader/cookies/ieee.json"
```

启动器会调用浏览器桥接命令，自动启动或连接一个专用的、可见的 Chrome/Edge 浏览器。提醒用户手动完成 IEEE 或学校机构登录，等待工具检测到登录状态后再继续。登录、下载、重试、Cookie 检查和人工复核结束前，必须提醒用户保持这个浏览器窗口、IEEE 登录页面和登录状态打开。浏览器会保持运行，方便后续下载和重试。不要要求用户把密码或验证码交给 AI。

不要在聊天、终端日志、manifest 或提交中输出 Cookie 内容。Cookie 文件放在 `$HOME/.reference_downloader/cookies/` 或用户指定的安全路径，并且不要放进 Skill 文件夹。

先运行 Cookie 检查，再开始大批量下载：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" check-cookie --cookies "$HOME/.reference_downloader/cookies/ieee.json" `
  --doi 10.1109/TPEL.2022.3192052
```

退出码为 0 才表示测试 DOI 成功取得可解析 PDF。测试失败时保留诊断信息，降低出版社并发，并检查浏览器登录状态。
需要人工阅读时可以加 `--format text`。默认 JSON 输出适合 GUI、脚本和日志汇总。检查结果会区分 Cookie 文件不存在、条目过期、返回登录页、权限拒绝、限流和非 PDF 响应，且不会输出 Cookie 名称或值。

## 单篇下载

```powershell
python "$SKILL_DIR/scripts/run_skill.py" download --doi "10.1109/xxx" --cookies "$HOME/.reference_downloader/cookies/ieee.json" --output outputs/paper
python "$SKILL_DIR/scripts/run_skill.py" download --title "Paper title" --output outputs/paper
python "$SKILL_DIR/scripts/run_skill.py" download --url "https://example.org/paper.pdf" --output outputs/paper
```

下载成功必须同时满足可读 PDF 和身份校验。标题、DOI 或年份证据不足时，文件会进入复核目录或被判定失败。

## CSV/JSON 批量下载

CSV 至少包含 `title`，推荐包含 `index,year,title,doi,author`。JSON 可以是数组，也可以是 `{"papers": [...]}`。
也支持常见中文表头，例如 `序号,年份,英文论文题目,DOI,作者`。缺少序号时按输入行生成，重复序号会自动加后缀，已有 PDF 不会被覆盖。

```powershell
python "$SKILL_DIR/scripts/run_skill.py" batch --input papers.csv --cookies "$HOME/.reference_downloader/cookies/ieee.json" `
  --output outputs/papers --workers 16 --publisher-workers 1 --publisher-delay 0.5
```

批量下载支持断点续传。结果包括 `download_manifest.csv`、`candidate_cache.json` 和 `doi_review.csv`。没有 DOI 的所有条目都会进入人工复核清单，确认候选 DOI 后回填原始 CSV/JSON 再次运行。

配置文件可以包含 `input`，因此可以直接运行：

```powershell
使用自有 JSON 配置时，将可访问的配置文件路径传入 `python "$SKILL_DIR/scripts/run_skill.py" batch --config papers.config.json`。独立安装的 Skill 不假设项目示例配置存在。
```

出版社请求默认单并发并保留间隔。IEEE 等站点遇到 429/403 时不要盲目增加并发，先检查 Cookie，再使用断点续传重试。

## 从参考文献提取批量下载

```powershell
python "$SKILL_DIR/scripts/run_skill.py" reference --input source.pdf --output outputs/references
python "$SKILL_DIR/scripts/run_skill.py" docx --input source.docx --output outputs/references
```

GUI 对 PDF、CSV 和 JSON 使用同一套底层下载逻辑。DOCX 由 `docx` 任务处理。GUI 适合不使用命令行的用户，命令行和 Skill 适合自动化和批量任务。

## 交付前核对

1. 确认输出目录和 `download_manifest.csv` 或 `references.json` 已写入。
2. 统计成功、失败、待复核和未尝试条目。
3. 检查 `doi_review.csv`，不要把候选 DOI 自动当作已确认 DOI。
4. 对付费全文再次确认 Cookie 有效性和浏览器登录状态。
5. 不提交 Cookie、PDF、临时目录和下载结果。


浏览器桥接检测到的登录迹象不代表全文权限已验证，结果 `full_text_access=not_checked`。
导出后先运行 `check_cookie.py`，对你有权限的论文验证。检测不到明确登录标记时不会覆盖已有 Cookie。
GUI 未选择文件时默认保存到用户目录 `.reference_downloader/cookies/ieee.json`，并保持浏览器打开。

### GUI 协作入口

Windows 源码用户可先运行 `Setup.cmd`，再运行 `Start GUI.cmd`。GUI 支持粘贴标题清单、PDF、CSV 和 JSON，DOCX 继续使用命令行入口。粘贴文本也可通过 `core.paper_list.parse_paper_list` 离线转成批量 JSON。请在下载、重试与检查完成前保持登录浏览器打开。

## 运行依赖和限制

Skill 文件夹包含入口和工作流说明。实际下载程序在首次运行时从 GitHub 获取，并安装在用户目录下的隔离环境。需要 AI 工具能在本机执行 Python 命令、Python 3.10 或更新版本以及可访问 GitHub 和 Python 软件包索引（通常为 PyPI）的网络。用户无需克隆整个项目或全局安装 Python 包。若电脑没有 Python，可先使用项目发布的 Windows GUI 安装包，或安装 Python 后重新执行 Skill 命令。

浏览器登录仍由用户手动完成。IEEE/机构授权、网络可达性、付费全文权限不会由安装 Skill 自动提供。浏览器桥接和后续下载时保持登录窗口打开，直到下载、重试和复核结束。Cookie 保存在 `$HOME/.reference_downloader/cookies/`，不要把它复制进 Skill 文件夹或上传到 GitHub。
