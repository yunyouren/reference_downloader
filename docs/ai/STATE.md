# 当前状态

本轮已简化首次使用流程，保留 GUI 与 AI Skill 两个入口。

- Windows 源码通过 Setup.cmd 安装到现有或新建的项目 .venv，再通过 Start GUI.cmd 启动。
- GUI 默认折叠高级设置，支持粘贴标题与 Excel 清单，保存为 JSON 后复用批量下载入口。
- DOCX 通过 Skill 或 reference-docx 使用，GUI 当前接受 PDF、CSV、JSON。
- 详细操作见仓库 README 与 gui/README.md。

## 验证与限制

测试覆盖清单解析、批量入口兼容性、GUI 设置展开收起、语言切换与粘贴保存。已有回归测试继续运行。
本轮未进行真实机构登录及付费论文联网下载。登录迹象与全文权限仍分别检查。
