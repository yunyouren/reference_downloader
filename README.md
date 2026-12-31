# Reference Downloader

整理参考文献、查找开放全文、下载并核对 PDF。可以把任务交给 AI，也可以在本机独立运行桌面版。

发布包分开提供。仓库推送后的构建通过时，可在 GitHub Actions 对应运行的 Artifacts 中按需选择 `paper-download.zip` 或 `ReferenceTool_Release.zip`。也可以直接从源码使用。

## 交给 AI

推荐复制整个 paper-download 文件夹到 AI 技能目录。只复制 [SKILL.md](skills/paper-download/SKILL.md) 也能使用，完整包附带可直接运行的 [批量 DOI 与 IEEE 编号查询](skills/paper-download/examples/resolve.py) 和 [FDM 下载目录监测](skills/paper-download/examples/watch.py)，仅使用 Python 标准库。机构下载优先使用已登录的浏览器。可用 [流水线模式](skills/paper-download/references/browser_download.md) 并行查编号、监测落盘和初筛首页，浏览器操作由 AI 完成。拿到 `paper-download.zip` 时，解压后保留 `paper-download/SKILL.md` 这一层结构。仓库也提供 [Claude 兼容副本](.claude/skills/paper-download/skill.md)，任选一份即可。

把期刊目录链接、清单或附件交给 AI 即可。完整 Skill 内的 [run.py](skills/paper-download/examples/run.py) 可串联候选预筛、下载队列、文件监测、缺件复查和压缩。整期下载支持[按卷期检索、核对压缩包、生成缺项清单和续跑](skills/paper-download/references/batch_download.md)。PDF 自动核验需要环境中的 pdftotext 和 pdfinfo。浏览器授权和主题筛选由 AI 协助完成。

> 整理下面的论文清单，保留我的编号。查找并下载可公开获取的全文，保留英文题名，不加编号，不分类。检查 PDF 正文和题名，区分预印本与正式版。重复论文只下载一次，交付结果表和待复核项。

AI 可以直接整理文本。需要联网或批处理时，AI 根据当前环境自行编写并运行代码。Skill 没有安装步骤或项目运行依赖。能否实际取得文件取决于当前会话的联网、代码执行、文件读写能力与文献访问权限。仅做清单整理时可以离线完成。[查看独立验证方法](docs/skill_validation.md)

## 自己用桌面版

- **Windows 发布包**解压 `ReferenceTool_Release.zip` 后双击 `ReferenceTool.exe`，无需安装 Python。
- **Windows 源码**需要 Python 3.10 或更新版本。首次双击 `Setup.cmd`，完成后双击 `Start GUI.cmd`。安装使用项目内的 `.venv`。
- **其他系统**在支持 Tk 的 Python 环境中安装 `python -m pip install ".[all]"`，运行 `python -m gui`。

首次体验可选 [两篇公开预印本](config/papers.example.csv)，不需要登录。选择一个可写的输出目录，点击“运行”，完成后打开输出目录核对 `download_manifest.csv`。再次运行同一清单会复查并复用已验证的文件。

也可以点“粘贴论文清单”，每行放一个题名，或直接粘贴 Excel 里的序号、年份和英文论文题目三列。选择源论文 PDF 会提取其中的参考文献。更多操作见 [桌面版指南](gui/README.md)。

**使用机构权限时**请自行登录。Cookie 提取默认只连接已经打开并以远程调试端口运行的 Edge/Chrome，不会自动弹出新浏览器。找不到现有会话时，可使用 `--port 9222` 指定端口，只有明确添加 `--launch-dedicated` 才启动专用窗口。下载、重试和复核完成前，保持登录窗口打开且不要退出账号。会话仍可能过期，登录成功也不代表有每篇论文的全文权限。请勿将登录凭据发到聊天、日志或仓库。[查看权限与故障说明](docs/cookies_setup_guide.md)

## 清单与结果

CSV 用 UTF-8 编码。支持中英文表头，题名必填，序号、年份、作者和 DOI 选填。含逗号的题名用双引号包住。JSON 可以是对象数组或 `{"papers": [...]}`。

```csv
序号,年份,英文论文题目,DOI
1,2018,Koopman Operator-Based Finite-Control-Set Model Predictive Control for Electrical Drives,10.48550/arXiv.1804.00854
2,2018,Deep Learning-Based Model Predictive Control for Resonant Power Converters,
```

| 清单任务产物 | 如何使用 |
| --- | --- |
| `download_manifest.csv` | 按输入顺序核对状态、文件路径、SHA-256、来源和失败原因 |
| `doi_review.csv` | 查看原始清单缺少 DOI 的条目，核实候选后再回填 |
| `review_pdfs/` | 检查扫描件、身份不确定或正文证据不足的文件 |
| `rejected_pdfs/` | 查看被识别为附件、预览或题名不符的候选 |
| `candidate_cache.json` | 复用成功的候选地址，失效时可继续检索 |

`success` 表示本次核验通过，`already_exists` 表示复用，`needs_review` 需要人工判断，`failed` 表示未取得符合条件的文件，`not_attempted` 表示尚未完成。重复项各保留一行，可能共用同一个 PDF。缺少序号时按行编号，重复序号会加后缀。

使用“停止并保存”后，选择原清单与同一输出目录继续。续跑按论文逐项检查题名、DOI、年份、作者、路径、可读性及摘要。更换任务建议使用新目录，每个目录保留一份当前清单。自动核验有误差，扫描件和版本差异需要人工复核。

## 脚本与开发

以下内容仅供使用 Python 项目的人。核心依赖为 `requests` 和 `pypdf`，按需安装 PDF 解析、DOCX、浏览器或进度条扩展。

```powershell
python -m pip install .
python batch_download.py --config config/batch_download.config.example.json
python batch_download.py --input papers.csv --output outputs/papers
python download_paper.py --doi 10.48550/arXiv.1804.00854 --output outputs/papers
```

[示例配置](config/batch_download.config.example.json) 中的相对路径从配置文件所在目录解析。命令行参数优先。运行示例会访问公开来源，结果写入 `outputs/papers`。

| 用途 | 安装后命令 | 可选参数 |
| --- | --- | --- |
| 单篇 | `paper-download` | `--doi`、`--title`、`--url` 三选一 |
| 清单 | `reference-batch` | `--input` 或 `--config`，另可选 `--output` |
| PDF 参考文献 | `reference-tool` | `--input source.pdf`，加 `--no-download` 仅提取 |
| DOCX 参考文献 | `reference-docx` | `--input source.docx`，需要 `.[docx]` |
| 桌面版 | `reference-tool-gui` | 需要 Tk，建议使用 `.[all]` |

清单参数 `--max-try` 控制每篇最多尝试几个候选地址，`--retries` 控制单个地址遇到临时故障时的重试次数。`--workers` 控制并行处理的论文数，`--publisher-workers` 和 `--publisher-delay` 分别限制下载并发与间隔。缺少 DOI 时可选 `--unpaywall-email`。如遇限流，降低频率并遵守站点的等待提示。

清单命令全部完成返回 `0`，有失败或待复核返回 `1`，输入或配置错误返回 `2`，主动停止返回 `130`。源 PDF 任务另写 `numbered_references.md`、`references.csv`、`references.json` 和 `downloads/`。可通过各命令的 `--help` 查看详细选项。

### 验证与打包

```powershell
python -m pip install -e ".[test,all,build]"
python -m pytest -q
python -m pip check
python -m build
```

只打包 Skill 时，在源码根目录运行 `python -I -S scripts/build_exe.py --skill-only` 即可，生成 `dist/paper-download.zip`。不需要安装项目或打包依赖。

在 Windows 的干净源码目录中构建并核验桌面版。

```powershell
python scripts/build_exe.py --all
python scripts/verify_release.py
```

核验会执行四个控制台程序的帮助命令，检查文件清单和摘要，生成 `dist/ReferenceTool_Release.zip`。发布目录请与日常使用目录分开，核验遇到清单以外的文件会停止打包。

[MIT 许可证](LICENSE)
