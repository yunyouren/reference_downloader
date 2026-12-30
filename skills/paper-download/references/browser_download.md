# 机构浏览器

## 流水线

watch.py 加 --pipeline 会先建立快照，同时启动 resolve.py 查询和目录监测，并用两条工作线程检查落盘文件。每次只传本轮能在观察时限内处理的行，--seconds 从监测开始计算，包含排队和浏览器操作。已有文章号可直接打开文章页，只有当前页面明确给出 PDF 入口时才复用全文链接。一次浏览器调用可并行处理同组链接，按站点许可限速。授权失效或入口变化时再检查权限，不要重复请求每一篇。

先收到带 count 的 ready，再按含 indices 的 ready 操作。duplicate 复用 original 所指文章，按原始行核对映射。只有完整标题、署名和主 DOI 均匹配才列入 matched。环境已有 pdftotext 时只提取首页，缺工具、扫描件或证据不足时进入 review，冲突单列 conflict。文件名只是候选线索。summary.files 为编号与实际文件名的映射，unresolved 需补查来源，不占用剩余观察时间。缺失项先按重复映射查找。脚本不移动文件、不保存会话、不点击页面。

## 仅监测

每组只放即将点击的行，group.csv 使用 UTF-8，含 index,title，可选 alias 填出版方实际文件名去掉 .pdf 的部分。例如第 2 篇的 Implementation 在站点文件名中写成 Implimentation。先启动 watch.py，看到 ready 后触发下载。只看本组新增同名文件，忽略大小写、空格、下划线和浏览器的 (1) 后缀。随机名或截断名请单独核对。

遇到 .fdmdownload、.crdownload 或 .part 时继续等待。候选需连续两次大小与修改时间一致且有 PDF 头尾。--seconds 90 限制整组观察时长，超时不取消后台传输。writing 稍后复查，missing 先检查改名或延迟落盘再补。seconds 从启动监测算起，包含等待点击的时间。只输出匹配文件名，不导出会话。以下代码供自定义时参考。

在当前环境允许访问的浏览器中，先检查已有文章页和全文入口。以一篇实际可读正文确认权限，头像或登录标志不足以证明订阅。没有会话时打开官方登录页，由用户完成机构登录和验证。提醒保持窗口开启。能观察页面时等权限恢复再补缺，无法观察时等用户告知。不要复制凭据或自动处理密码。

用正常下载按钮，每组先准备两篇，等待落盘时继续查下一组。点击前对任务专用下载目录做快照，轮询期间只看新增 PDF。若使用共享目录，只检查能归属本任务的候选，不处理其他文件。浏览器可能替换空格、添加序号，甚至报取消后才写完。按首页身份匹配，不能按完成顺序配对。

```python
def snapshot(folder):
    files = {}
    for path in folder.iterdir():
        if path.suffix.lower() != ".pdf" or path.is_symlink():
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        files[path] = (stat.st_size, stat.st_mtime_ns)
    return files


def candidates(before, previous, current):
    for path, stamp in current.items():
        if path not in before and stamp[0] and previous.get(path) == stamp:
            yield path
```

保留初始 before，每隔约一秒更新 previous 和 current。连续两次稳定仅代表可以尝试读取，还要检查文件尾和首页。记住已认领路径，临时文件、占用或截断先等候。设置有限等待时间，到期再扫一次，正在写入的列为待确认，只重试确实缺失项。
