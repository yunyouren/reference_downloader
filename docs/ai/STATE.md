# 项目状态

版本 0.3.0 有两个独立入口。

- AI 使用 `skills/paper-download/SKILL.md`。保持 Claude 镜像内容一致。说明文件不需要项目运行时，AI 按任务使用当前环境自行编写和执行代码。
- 桌面版接受 PDF、CSV、JSON 或粘贴的清单。清单与批量脚本共用 `run_batch_download`，DOCX 另有源码入口。

## 交付与验证

- 清单任务按论文身份核查已有结果，保留文件摘要、候选和待复核记录。重复项各有一行。主动停止后继续使用原输出目录。
- `python scripts/build_exe.py --skill-only` 创建单文件 Skill 包。Windows 使用 `--all` 构建，再运行 `python scripts/verify_release.py` 核验分发文件及生成 ZIP。
- [首页](../../README.md) 提供操作与测试命令。[独立验证](../skill_validation.md) 区分 AI 会话、离线回归和公开样例下载。
- 已验证公开预印本与本地模拟响应。机构访问需要用户本人完成登录，真实机构授权及付费全文未纳入验证。不要将凭据、下载结果或本机配置提交到仓库。
