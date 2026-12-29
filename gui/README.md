# 独立 GUI

GUI 是项目的独立使用面。安装项目依赖后，在仓库根目录运行：

```powershell
python -m gui
```

也可以直接运行 `reference_tool_gui.py`，或使用 `dist/ReferenceTool.exe`。

GUI 支持源论文 PDF、DOCX、CSV 和 JSON 清单。CSV/JSON 会直接调用批量下载入口，输出目录中会生成 `download_manifest.csv`、`candidate_cache.json` 和 `doi_review.csv`。

GUI 的“打开浏览器并提取 Cookie”按钮会自动启动一个专用 Chrome/Edge 窗口。请在窗口中手动完成 IEEE 或学校机构登录，工具检测到登录状态后会自动保存 `cookies/ieee.json`，并把路径填入 Cookie 字段。下载期间保持这个浏览器登录状态和窗口打开，直到批量下载、Cookie 检查和人工复核都完成。浏览器关闭或登录态失效后，新的 Cookie 不能保证继续访问付费全文。
