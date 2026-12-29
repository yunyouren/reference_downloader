# 独立 GUI

GUI 是项目的独立使用面。安装项目依赖后，在仓库根目录运行：

```powershell
python -m gui
```

也可以直接运行 `reference_tool_gui.py`，或使用 `dist/ReferenceTool.exe`。

GUI 支持源论文 PDF、CSV 和 JSON 清单。DOCX 请使用 AI Skill 或 `reference-docx` 命令。CSV/JSON 会直接调用批量下载入口，输出目录中会生成 `download_manifest.csv`、`candidate_cache.json` 和 `doi_review.csv`。

GUI 的“打开浏览器并提取 Cookie”按钮会自动启动一个专用 Chrome/Edge 窗口。请在窗口中手动完成 IEEE 或学校机构登录，工具检测到登录状态后会自动保存到选定的 Cookie 路径，并把路径填入 Cookie 字段。下载期间保持这个浏览器登录状态和窗口打开，直到批量下载、Cookie 检查和人工复核都完成。浏览器关闭或登录态失效后，新的 Cookie 不能保证继续访问付费全文。


浏览器桥接检测到的登录迹象不代表全文权限已验证，结果 `full_text_access=not_checked`。
导出后先运行 `check_cookie.py`，对你有权限的论文验证。检测不到明确登录标记时不会覆盖已有 Cookie。
GUI 未选择文件时默认保存到用户目录 `.reference_downloader/cookies/ieee.json`，并保持浏览器打开。

Windows 源码用户先运行根目录 `Setup.cmd`，之后双击 `Start GUI.cmd`。界面的“粘贴论文清单”支持每行一个标题及带表头的 Excel 制表符清单，也支持无表头的序号、年份、标题三列。高级配置默认折叠，可点击“高级设置与帮助”展开。
