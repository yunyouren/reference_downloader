# 机构浏览器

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
