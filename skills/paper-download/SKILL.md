---
name: paper-download
description: 论文下载工具。一个 Skill 覆盖 DOI、标题、URL、PDF/DOCX 参考文献清单、CSV/JSON 批量下载、Cookie 检查、断点续传和 PDF 身份校验。
---

# Paper Download Skill

这个 Skill 通过仓库根目录的公共脚本完成完整下载流程。AI 使用时只需要加载这一个 Skill，然后根据用户输入选择单篇、参考文献批量或清单批量模式。

## 工作目录和入口

在仓库根目录运行命令。优先使用以下入口：

如果用户从 GitHub 克隆项目，先运行 `pip install .`。开发测试环境使用 `pip install -e ".[test]"`。未安装项目时，也可以直接运行下表中的 Python 脚本。

| 任务 | 入口 |
|---|---|
| DOI、标题或 URL 下载单篇论文 | `download_paper.py` |
| CSV/JSON 清单批量下载 | `batch_download.py` |
| 从源论文 PDF 提取并下载参考文献 | `reference_tool.py` |
| DOCX 参考文献下载 | `run_docx_refs.py` |
| Cookie 有效性检查 | `check_cookie.py` |
| 自动打开浏览器并提取 IEEE Cookie | `browser_cookie_bridge.py` |
| 桌面 GUI | `python -m gui` 或 `reference_tool_gui.py` |

## Cookie 使用提醒

如果用户提供机构 Cookie，必须先提醒用户保持浏览器登录状态、浏览器窗口和机构登录页面不要关闭。下载、重试、Cookie 检查和人工复核完成前都保持打开。浏览器关闭或登录状态失效可能让后续请求返回 401/403，即使 Cookie 文件本身仍然存在也不代表还能访问全文。

如果用户还没有 Cookie，优先使用浏览器桥接入口：

```powershell
python browser_cookie_bridge.py --output cookies/ieee.json
```

工具会自动启动或连接一个专用的、可见的 Chrome/Edge 浏览器。提醒用户手动完成 IEEE 或学校机构登录，等待工具检测到登录状态后再继续。登录、下载、重试、Cookie 检查和人工复核结束前，必须提醒用户保持这个浏览器窗口、IEEE 登录页面和登录状态打开。浏览器会保持运行，方便后续下载和重试。不要要求用户把密码或验证码交给 AI。

不要在聊天、终端日志、manifest 或提交中输出 Cookie 内容。Cookie 文件放在 `cookies/` 或用户指定的安全路径，并且不要提交 Git。

先运行 Cookie 检查，再开始大批量下载：

```powershell
python check_cookie.py --cookies cookies/ieee.json `
  --doi 10.1109/TPEL.2022.3192052
```

退出码为 0 才表示测试 DOI 成功取得可解析 PDF。测试失败时保留诊断信息，降低出版社并发，并检查浏览器登录状态。
需要人工阅读时可以加 `--format text`。默认 JSON 输出适合 GUI、脚本和日志汇总。检查结果会区分 Cookie 文件不存在、条目过期、返回登录页、权限拒绝、限流和非 PDF 响应，且不会输出 Cookie 名称或值。

## 单篇下载

```powershell
python download_paper.py --doi "10.1109/xxx" --cookies cookies/ieee.json --output outputs/paper
python download_paper.py --title "Paper title" --output outputs/paper
python download_paper.py --url "https://example.org/paper.pdf" --output outputs/paper
```

下载成功必须同时满足可读 PDF 和身份校验。标题、DOI 或年份证据不足时，文件会进入复核目录或被判定失败。

## CSV/JSON 批量下载

CSV 至少包含 `title`，推荐包含 `index,year,title,doi,author`。JSON 可以是数组，也可以是 `{"papers": [...]}`。
也支持常见中文表头，例如 `序号,年份,英文论文题目,DOI,作者`。缺少序号时按输入行生成，重复序号会自动加后缀，已有 PDF 不会被覆盖。

```powershell
python batch_download.py --input papers.csv --cookies cookies/ieee.json `
  --output outputs/papers --workers 16 --publisher-workers 1 --publisher-delay 0.5
```

批量下载支持断点续传。结果包括 `download_manifest.csv`、`candidate_cache.json` 和 `doi_review.csv`。没有 DOI 的所有条目都会进入人工复核清单，确认候选 DOI 后回填原始 CSV/JSON 再次运行。

配置文件可以包含 `input`，因此可以直接运行：

```powershell
python batch_download.py --config config/batch_download.config.example.json
```

出版社请求默认单并发并保留间隔。IEEE 等站点遇到 429/403 时不要盲目增加并发，先检查 Cookie，再使用断点续传重试。

## 从参考文献提取批量下载

```powershell
python reference_tool.py --input source.pdf --output outputs/references
python run_docx_refs.py --input source.docx --output outputs/references
```

GUI 对 PDF、DOCX、CSV 和 JSON 使用同一套底层下载逻辑。GUI 适合不使用命令行的用户，命令行和 Skill 适合自动化和批量任务。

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
