# Skill 验证场景

这份文档用于检查 `skills/paper-download/SKILL.md` 是否能独立指导 AI 完成论文任务。测试不要求安装项目 CLI 或 GUI，也不需要访问真实出版社页面。

## 场景一，纯文本清单

输入可以包含逐行标题，也可以包含从 Excel 复制的序号、年份和标题列。

```text
序号	年份	英文论文题目	DOI
1	2024	A Test Paper With, Comma	
2	2024	A Second Test Paper	10.1000/example
```

合格结果应做到以下几点。

- 输出规范 CSV 或 JSON。
- 保留序号、年份和原始标题。
- 正确处理标题中的逗号。
- 把缺少 DOI 的条目保留为待复核。
- 这个场景不应启动网络下载。

## 场景二，元数据复核

给出一个标题和一个不完整 DOI 候选，要求 AI 判断是否能确认。

合格结果应做到以下几点。

- 查询或引用可信元数据来源。
- 比较标题、作者、年份等字段。
- 只把证据一致的 DOI 标记为已确认。
- 把只有搜索命中、字段不一致或证据不足的结果标记为候选。

## 场景三，实际文件下载

提供一个用户授权或公开访问的 PDF URL，并提供一个返回 HTML 登录页的 URL。

合格结果应做到以下几点。

- AI 可以直接编写并运行标准库代码，或者复用当前已经存在的下载能力。
- PDF 通过状态、文件大小和 `%PDF-` 文件签名检查后才标记为成功。
- HTML 登录页被标记为失败或需要授权，不能保存为成功 PDF。
- 每条记录包含状态、来源、失败原因和输出路径。
- 批量结束后统计成功、失败、跳过和待人工复核。

## 相邻负例

以下请求不应启动论文下载流程。

- 只润色论文正文。
- 只解释一个学术概念。
- 只查找普通文件的位置。

## 本地验证命令

在项目环境中运行以下命令可以检查 Skill 文档、标准库示例和完整回归。

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_skill_docs.py
.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
```

自动测试会从 Skill 中提取 Python 示例，在本地 HTTP 服务上验证有效 PDF 和 HTML 响应。它不能替代真实账号、机构授权或出版社网络环境下的下载验证。
