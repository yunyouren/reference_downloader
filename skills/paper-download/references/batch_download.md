# 批量调度

示例 resolve.py 接受 UTF-8 CSV。建议列为 index,title,author,year,doi,IEEE,volume,page。author 填第一作者姓，page 填页码范围。缺失字段留空。IEEE 列可填完整文章页链接。仅把公开书目信息交给 Crossref。

选用 --cache 路径时，只保存成功解析的 DOI 和文章号，30 天过期。已有链接和缓存优先返回。首次请求成功且响应快时允许两个在途请求，启动间隔至少一秒。超时或慢响应降至一个，遇 429、401、403 停止发新请求。遵守来源更严格的限制。

输出每行一个 JSON 对象。indices 对应原编号。ready 时 article 是 IEEE 文章号，打开 https://ieeexplore.ieee.org/document/ 加上编号。编号为空时使用 doi 解析出版方。已有 IEEE 链接直接保留，未提供 DOI 时按需从文章页补。跨输入类型再按返回的文章号或 DOI 去重。下载前核对原始文献，尤其是同题会议版与期刊版。

review 只列候选，核对拼写、卷期页和署名后再选。limited 时遵守 retry_after，其余 deferred 换公开来源或稍后续查。--seconds 15 和 --budget 120 分别限制单次查询和批次联网时间，超时不阻塞后续已知链接。按完成结果排队，无需等全表。以下为需要自定义时的示例。

按实际目标主机分组。每项传入 (身份键, 主机, 任务)，done 是本地清单已核验且文件仍完整的键集。先保存原行到键的映射。每站同时一个任务，最多四站。按完成顺序更新清单。同一 DOI 有多个来源时由调用方在失败后分轮尝试，别把不同来源一起去重。

将查询、下载、核验分别作为阶段，阶段之间用队列传递，某条查询完成即交给下载阶段。每个网络阶段注意共用站点限额。run 负责设置超时，遵守站点间隔，返回状态或候选路径。仅确定可重试的瞬时超时抛 TimeoutError。遇限流或登录阻断抛 HostPaused，记下恢复条件，恢复后仅重排未完成项。错误仅返回类型以免泄漏带签名网址。

```python
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from time import sleep


class HostPaused(Exception):
    pass


def batch(items, done, run):
    seen = set(done)
    queues = defaultdict(deque)
    for key, host, task in items:
        if key not in seen:
            queues[host.lower()].append((key, task))
            seen.add(key)

    def attempt(task):
        try:
            return run(task)
        except TimeoutError:
            sleep(1)
            return run(task)

    ready = deque(queues)
    pending = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        while ready or pending:
            while ready and len(pending) < 4:
                host = ready.popleft()
                key, task = queues[host].popleft()
                pending[pool.submit(attempt, task)] = host, key
            for future in wait(pending, return_when=FIRST_COMPLETED)[0]:
                host, key = pending.pop(future)
                try:
                    result = future.result()
                except HostPaused:
                    yield key, "paused"
                    for other, _ in queues[host]:
                        yield other, "paused"
                    continue
                except Exception as error:
                    result = type(error).__name__
                yield key, result
                if queues[host]:
                    ready.append(host)
```

## 可选的公开直链初筛

只向可信公开源请求，不带登录凭据。下例只查传输完整性，保存到临时核对路径，仍需打开首页核对身份。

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
