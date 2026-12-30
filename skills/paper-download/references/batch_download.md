# 批量调度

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
