---
name: paper-download
description: 论文查找、单篇和批量下载、PDF/DOCX 参考文献处理及 Cookie 检查。用户需要论文下载、整理参考文献、验证登录 Cookie 或配置下载工具时使用。
---

# Paper Download

先判断用户要的是文本处理还是文件操作。只需整理题目、年份、DOI、作者、CSV/JSON 表格、命令示例或说明时，直接用 AI 完成，不启动 Python、不安装依赖、不联网。用户提供论文题目时，可以把它们整理成 CSV/JSON 草稿供用户保存。

只有用户需要真正访问网络下载论文、从本地 PDF/DOCX 提取参考文献、检测 Cookie 或启动 GUI 时才调用 `scripts/run_skill.py`。保留整个 Skill 文件夹。

## 统一命令入口

把 `$SKILL_DIR` 替换为已安装 Skill 文件夹的绝对路径。先运行 `doctor` 仅检查环境，不会安装依赖：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" doctor
```

| 需要执行的操作 | 命令 |
|---|---|
| 通过 DOI、标题或 URL 下载单篇 | `download --doi DOI --output outputs/paper` |
| 批量下载 CSV/JSON | `batch --input papers.csv --output outputs/papers` |
| 从 PDF 提取参考文献并下载 | `reference --input source.pdf --output outputs/references` |
| 从 DOCX 提取参考文献并下载 | `docx --input source.docx --output outputs/references` |
| 检查 Cookie | `check-cookie --cookies COOKIE_PATH --doi DOI` |
| 打开浏览器、手动登录并提取 Cookie | `browser-cookies --output COOKIE_PATH` |
| 启动 GUI | `gui` |

例如，真正需要下载时再调用启动器：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" download --doi "10.1109/xxx" --output outputs/paper
```

首次执行某类操作时，启动器在用户目录 `.reference_downloader/skill-runtime` 中创建隔离 Python 环境，获取下载工具代码及该操作需要的最小依赖。之后复用。更新工具可在任务名之前加入 `--update`。项目目录内使用时会复用项目 `.venv`，缺少当前操作需要的扩展才会安装到 Skill 隔离环境。

核心下载只需 `requests` 和 `pypdf`。PDF 解析、DOCX、浏览器桥接和 GUI 依次按任务增加 `pdfplumber`、`python-docx`、`websocket-client` 和完整 GUI 依赖。`tqdm` 只是可选进度条，不影响下载或进度回调。

## 处理论文列表文本

用户贴出纯文本列表时，直接在对话里识别论文题目、年份、序号和 DOI。用户要求可保存的表格时，给 CSV 或 JSON 内容即可。没有明确表头时保留原始字段，无法确定的值留空并标注待确认。不要因为列表很长就先创建临时脚本或启动下载器。

要实际下载已保存的 CSV 时才调用 `batch`。清单必须至少包含标题列，接受 `title`、`英文论文题目` 等常见列名。支持断点续传，输出包括 `download_manifest.csv`、`candidate_cache.json` 和 `doi_review.csv`。

## Cookie 与浏览器

需要 IEEE 或机构登录时，优先调用：

```powershell
python "$SKILL_DIR/scripts/run_skill.py" browser-cookies --output "$HOME/.reference_downloader/cookies/ieee.json"
```

提醒用户手动登录，不索取密码或验证码。登录、下载、重试、Cookie 检查和人工复核完成前，保持专用浏览器窗口与登录页面打开。登录检测到成功不代表已有每篇论文的全文权限。

下载时把 Cookie 路径传给对应命令。Cookie 文件保存在用户目录或用户指定的安全路径，不放进 Skill 文件夹，不显示内容，不纳入 Git。

```powershell
python "$SKILL_DIR/scripts/run_skill.py" check-cookie --cookies "$HOME/.reference_downloader/cookies/ieee.json" --doi 10.1109/TPEL.2022.3192052
```

只有测试 DOI 成功取得可解析 PDF，Cookie 检查才算通过。遇到 401/403 或 429 时检查登录状态与权限，避免盲目提高出版社并发。

## 安装需求与限制

普通文本处理不需要安装任何 Python 依赖。只有实际下载工具执行时才需要本机 Python 3.10 或更新版本和首次安装网络。运行时隔离安装，不要求用户克隆仓库或全局安装包。

下载需要可用网络，付费全文需要用户本身有权限。浏览器登录必须由用户手动完成。PDF/DOCX 处理只会读取用户明确提供或选择的文件。

## 交付核对

实际下载后报告成功、失败与人工复核数量，确认输出清单存在。不要把候选 DOI 描述成已验证结果。Cookie、PDF、临时文件和下载产物不加入 Git。
