# 首页核验

先排除网页、附件、勘误和不可读文件。直接读首页，或用已有 pdftotext -f 1 -l 1 -layout -enc UTF-8 提取。只传题名与署名区域及明确标注的文章 DOI。不要从参考文献、页脚引用或全文任取一个 DOI。doi 参数使用裸 DOI，author 传第一作者全名。

```python
import re
import unicodedata
from html import unescape


def norm(text):
    plain = re.sub(r"<[^>]+>", "", unescape(text))
    return "".join(c for c in unicodedata.normalize("NFKD", plain.casefold())
                   if c.isalnum())


def ieee_primary(page):
    # Only use the publisher's explicit first-page label.
    labels = re.findall(r"(?im)^[ \t]*Digital Object Identifier\s+(10\.1109/[\w.-]+)", page)
    unique = {value.rstrip(".").casefold() for value in labels}
    return unique.pop() if len(unique) == 1 else ""


def verify(title, author, doi, heading, primary):
    if not doi.strip() or not primary.strip():
        return "review"
    if doi.strip().casefold() != primary.strip().casefold():
        return "conflict"
    t, a, h = norm(title), norm(author), norm(heading)
    if not t or not a or t not in h or a not in h.split(t, 1)[1]:
        return "review"
    return "match"
```

只对异常项查看首页局部或出版方元数据。作者缩写、缺 DOI 的公开稿可用完整标题、署名和来源交叉确认。不同主 DOI 先隔离，不能因参考文献中出现目标 DOI 就归为成功。保留公式符号和版本差异供消歧，年份以刊期为准，不从 DOI 字符串推断。
