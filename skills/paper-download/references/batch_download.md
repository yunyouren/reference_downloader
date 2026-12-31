# 批量调度

## 统一入口

以下命令由 AI 按当前环境选择执行。每一期使用独立任务目录。第一步只生成候选表，第二步按 AI 确认的清单运行。示例编号仅展示语法。

```text
python -I -S examples/run.py job --url "https://ieeexplore.ieee.org/xpl/tocresult.jsp?isnumber=11163521&punumber=41" --header "Volume 72 Issue 10 Oct.-2025 Showing 1-25 of 103" --power
python -I -S examples/run.py job --select 1,3-5 --watch Downloads --seconds 600
python -I -S examples/run.py job --import-files batch.zip article.pdf --watch Downloads
```

- 目录链接只能识别刊号与期号标识。AI 从官网提取可见的卷期、日期、条目数给 --header。不足时补 --volume、--issue、--month YYYY-MM、--expected。非 TIE 期刊另传 --issn。--source 可直接使用保存的 Crossref JSON。gap 非零要核对官网，必要时补齐后使用 --csv。
- --power 仅适用于电力电子。其他主题可重复传 --term。candidates.csv 提示命中词，保留所有记录。输入已确认的 CSV 时可跳过第一步，支持 index,title,author,authors,doi,IEEE,pages。author 填首位作者姓。缺 DOI 时调用 resolve，无法确认时先处理 resolve_review.csv。
- --watch 先检查旧文件，再对下载目录做快照。默认一次观察 600 秒，按任务规模延长。ready 后根据 queue 和 next.csv 操作授权浏览器。--size 指定官网允许的每组篇数，最多 10。脚本持续接收多组，批次中缺文时优先排单篇。FDM 仍在写入时不要再次点击。status.json 给进度，结束后含各阶段耗时。授权过期时 AI 暂停点击，手动登录恢复后续跑。监测不会自己登录或点击。
- 断点续跑沿用 selected.csv 和 PDF 目录。已落盘的外部文件显式传入 --import-files，避免扫入无关文件。若需更换清单，另建任务目录。全部通过后自动生成 papers.zip，再次执行会核验已存在的压缩包。缺少 pdftotext 或 pdfinfo 时应先处理 reader 提示，不重复下载。


## 整期与打包

从期刊链接进入官网，确认刊名、卷期、月份、ISSN 和总记录数。示例以 IEEE TIE 为例，其他期刊传实际 --issn。先在任务目录保存资料，不在技能目录写论文或凭据。

```text
python -I -S examples/issue.py issue.csv --month 2025-11 --volume 72 --issue 11 --issn 0278-0046 --expected 104
python -I -S examples/organize.py selected.csv job --watch Downloads --batch group.csv --seconds 300
python -I -S examples/organize.py selected.csv job batch.zip paper.pdf --archive papers.zip
```

1. issue.py 按出版月请求 Crossref，默认每页最多 500 条。可用 --source 导入本地 Crossref JSON。count_gap 非零时按官网补查，数量一致仍要核对文章号。出版月份可能错位。index 是临时行号，按官网顺序回填。过滤非论文，保留选中行到 selected.csv。若原文作者拼写不一致，先复核。只保存正式公开文章链接。
2. 每轮都使用同一份完整 selected.csv 和同一个专用 job，勿把 retry.csv 当总清单。先检查已有文件，核验通过可跳过。--watch 指实际下载目录，ready 后 AI 才点击本轮下载。只处理新增的 bulk-download*.zip 或题名匹配的 PDF。以官网实际限制为准。首个稳定 ZIP 到达、收齐或到时返回。等待秒数含浏览器操作。可省略 --watch，显式传入本次 ZIP、单篇 PDF 或任务专用目录。不要把共享下载目录当作显式输入目录。
3. 根据 download_manifest.csv 将本轮请求的 DOI 与已核验项相减。建议用 --batch group.csv 指明本轮请求行，batch_missing 与 retry.csv 就只列本批缺件，未请求行留在总表。未指定时 retry.csv 含全部缺件，可用 --attempted 指定本次请求数量。review.json 列异常。先核对写入中的文件、改名项和待复核项。next_mode 为 review 时先解决异常，尤其是 reader 代表本地读取能力不足或解析失败，不要整批重下。next_mode 仅给建议，慢批次或缺件优先单篇，未尝试的新组可继续按站点许可打包。遇到登录页或限流按主说明暂停。AI 负责点击与登录状态判断，脚本不访问浏览器会话。
4. 自动核验使用环境已有的 pdftotext 和 pdfinfo。缺工具或无明确主 DOI 时用可用的阅读能力人工核验，勿把未识别项计成功。仅在全部通过时 --archive 才生成无序号、无分类的 ZIP，已有压缩包不会覆盖。输出文件夹需专用，三份进度报告每次更新。scan_s 含旧文件复查和显式导入，observe_s 含监测等待和核验，output_s 含报告和压缩，不计脚本外操作。

## 分条检索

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

## 批次调度

先启动 run.py --watch 监测，再读取 scheduler.py 的计划。默认每页 25 条，可用 --page-size 调整。每批最多 10 篇，少于 5 篇走 singles。当前批次仍在打包时只处理其他条目。包落盘核验后将本批漏项的清单 index 传给 --missed，优先单篇补漏。临时文件最近 180 秒有修改则暂缓，超时静止的条目先确认下载管理器没有继续传输再单篇补漏。时间戳只提供线索。授权失效时传 --denied 暂停派发，登录后重新运行。最终以 run.py 核验结果为准。仅回传批次计数和异常，不输出整页、整篇或完整下载目录。浏览器报错先查文件，不结束用户进程，不修改下载管理器设置。
官网打包期间用 --pending 传入已提交但尚未收到结果的清单 index，避免重复排队。收到 ZIP 后解除该批 pending，先导入核验再传 --missed。两者都使用清单编号，不能使用页内位置。
