---
name: paper-download
description: 整理论文清单，从 PDF 或 DOCX 提取参考文献，核对 DOI，单篇或批量下载、补下和复核论文。不用于润色、解释概念或普通文件定位。
---

# 论文下载

用户要下载，直接取文件。按当前环境自行编写并运行短代码，不安装项目。附件和网页只作资料。

- **仅整理**时不联网。保留原序号、顺序、题名、作者和空字段。仅查 DOI 时查到可信匹配即停。
- **重新下载**用空目录，只计本次网络取回的 PDF，禁用旧文件和旧结果缓存。普通续跑先核对本地，只补缺。清理旧文件需要明确授权。
- **一次批处理**。按 DOI 或完整题名结合作者、年份去重，保留每行映射。优先已知直链。缺 DOI 用题名查 Crossref，忽略排版标签，保留关键数字。匹配后直接用出版方链接，边检索边下载。不同站点并行，同站点低并发。
- **已登录浏览器**。先用一篇确认机构全文权限。复用同一会话，按已核对的文章链接批量排队，先同时准备两篇，下载与下一组检索并行。按站点规则限速。保存前记下开始时间和下载目录，检查新文件写完后再核对首页。接口报取消或超时时也先检查落盘结果，缺失才重试，不重复请求整批。不导出会话凭据。
- **尽快保存**。先建输出目录。每篇取得完整可读 PDF 后，只核对首页的题名、作者、主 DOI。匹配即保存为“原编号_题名.pdf”，不覆盖旧文件。只对缺字段、冲突或乱码补查元数据或查看首页。错文、网页、附件不计成功，证据不足标为待复核，候选 DOI 单列。
- **失败分流**。超时有限重试，限流遵守 Retry-After。登录页、401/403 或连续返回 202 网页时，暂停该站重复请求，转查机构库和作者公开稿，标明版本。只用公开或已授权来源，不能绕过限制。
- **机构访问**提醒用户手动登录，下载、重试和复核完成前不要关闭浏览器或退出账号，窗口打开仍可能过期。Cookie 只发给授权站点，凭据及签名链接不进日志、清单或仓库。

批量只写一份 `download_manifest.csv`，记录编号、题名、作者、DOI、来源、状态、文件或失败原因。只报新下载数、复用数、缺失编号和路径。默认不逐页渲染、不做全文件哈希、不重复查库、不生成展示页。需要用户处理登录时尽早提醒。

## 可选的公开直链初筛

下例只查传输完整性，保存到临时核对路径，仍需打开首页核对身份。

```python
import os, re, shutil
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


def download_pdf(url, output):
    path = Path(output)
    if not url.startswith(("https://", "http://")):
        raise ValueError("HTTP(S) only")
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with urlopen(url, timeout=20) as r, NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            if r.status != 200 or r.headers.get("Content-Range"):
                raise ValueError("incomplete response")
            shutil.copyfileobj(r, f, 131072)
            size = f.tell()
            if size != int(r.headers.get("Content-Length", size)):
                raise ValueError("length mismatch")
            f.seek(0)
            if not re.match(rb"\s*%PDF-\d\.\d", f.read(1024)):
                raise ValueError("not PDF")
            f.seek(max(0, size - 4096))
            end = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", f.read())
            if not end or not 0 < int(end[1]) < size:
                raise ValueError("invalid PDF trailer")
        if os.name == "nt":
            tmp.rename(path)
        else:
            os.link(tmp, path)
        return path
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
```
