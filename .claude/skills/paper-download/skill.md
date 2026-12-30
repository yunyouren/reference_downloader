---
name: paper-download
description: 指导论文清单整理、论文下载与参考文献复核。用户需要准备或执行单篇/批量下载、处理 PDF/DOCX 参考文献、检查 Cookie 或汇总下载结果时使用。
---

# Paper Download

这个 Skill 提供工作流程，不捆绑下载程序或 Python 安装器。先判断请求能否直接完成。纯文本列表整理、CSV/JSON 草稿、命令示例、下载结果解释和 DOI 复核直接由 AI 处理。用户已附加或已授权访问 PDF/DOCX 时，优先直接读取文件并提取内容。

只有必须访问网络下载论文，或现有能力无法读取用户指定的本地文件时，才使用已安装的下载工具或当前环境明确提供的连接器。不要为完成单个请求自动下载仓库、安装依赖或创建环境。若没有可用下载能力，说明需要单独安装 CLI/GUI，再提供可复制的清单或命令。

## 选择现有下载能力

先查看当前环境实际可用的工具。若本机已安装项目 CLI，可调用对应命令：

| 任务 | 已安装 CLI |
|---|---|
| DOI、标题或 URL 下载单篇 | `paper-download` |
| CSV/JSON 清单批量下载 | `reference-batch` |
| PDF 参考文献批量下载 | `reference-tool` |
| DOCX 参考文献批量下载 | `reference-docx` |
| Cookie 有效性检查 | `reference-check-cookie` |
| 打开专用浏览器并提取 IEEE Cookie | `reference-browser-cookies` |
| 桌面图形界面 | `reference-tool-gui` |

调用前检查 `--help`，确认实际参数。命令示例仅在用户已安装 CLI 时使用：

```powershell
paper-download --doi "10.1109/xxx" --output outputs/paper
reference-batch --input papers.csv --output outputs/papers
```

如果终端提示命令不存在，不要临时拉取代码或执行安装。告知用户可以用项目已发布的 GUI/CLI，也可以先让 AI 整理下载清单。只有用户另行明确要求安装时，再进行安装工作。

## 处理用户提供的列表和文件

纯文本列表由 AI 直接识别题目、年份、序号、DOI 和作者。用户需要文件时生成 CSV/JSON 内容，保留原始信息，不猜测缺失字段。题目中的逗号应使用正确 CSV 引号。清单至少要有标题列，常见中文表头包括“序号、年份、英文论文题目、DOI、作者”。

用户提供 PDF/DOCX 且文件内容在当前会话可读时，直接提取参考文献文本并复核拆分结果。若文件没有附加或工具无法读取，清楚指出需要文件内容后再处理。不要为了提取文本而默认安装额外 Python 包。

## Cookie 与浏览器

涉及 IEEE 或机构 Cookie 时，不索要密码或验证码，不输出 Cookie 内容，不把凭据写入 Skill 文件夹或 Git。只有实际使用已安装的浏览器桥接工具时，才提醒用户手动登录，并在下载、重试、Cookie 检查及复核完成前保持登录浏览器窗口打开。

登录状态被检测到不等于拥有论文全文权限。Cookie 检查成功仅表示测试 DOI 当时取得可解析 PDF。遇到 401/403 检查登录态与授权，遇到 429 避免盲目增加出版社并发。

## 下载结果复核

实际下载完成后查看输出清单，分别统计成功、失败、待复核与未处理条目。没有 DOI 的候选结果需要人工确认，不能把候选 DOI 描述为已经验证。确认输出位置和 PDF 可读性。不要把 Cookie、PDF 或下载结果提交到 Git。

## 依赖边界

安装 Skill 本身不需要 Python 或运行依赖。实际下载需要已有 CLI、GUI 或获准使用的连接器。若用户选择从源码运行项目，再由安装步骤提供 Python 3.10+、`requests`、`pypdf`，以及按功能需要的 `pdfplumber`、`python-docx`、`websocket-client`。这些属于下载工具环境，不属于 Skill 安装要求。
