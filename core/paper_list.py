"""Parse pasted titles without network access or ambiguous comma splitting."""
import csv
import io
import re

_HEADERS = {
    "title": "title", "英文论文题目": "title", "论文题目": "title",
    "index": "index", "序号": "index", "编号": "index",
    "year": "year", "年份": "year", "doi": "doi", "作者": "author", "author": "author",
}


def parse_paper_list(text: str) -> list[dict[str, str]]:
    # Leading/trailing tabs represent empty Excel cells (often index or DOI).
    lines = [line.strip(" ").rstrip("\\").rstrip(" ")
             for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if not lines:
        raise ValueError("清单为空 / Paper list is empty")
    delimiter = "\t" if "\t" in lines[0] else ","
    first = next(csv.reader([lines[0]], delimiter=delimiter))
    headers = [_HEADERS.get(cell.strip().lower(), "") for cell in first]
    rows = []
    if "title" in headers:
        if len([h for h in headers if h]) != len(set(h for h in headers if h)):
            raise ValueError("重复表头 / Duplicate headers")
        for number, cells in enumerate(csv.reader(io.StringIO("\n".join(lines[1:])), delimiter=delimiter), 2):
            if len(cells) != len(headers):
                raise ValueError(f"第 {number} 行列数不一致 / Inconsistent column count")
            rows.append({key: value.strip() for key, value in zip(headers, cells) if key})
    else:
        for number, line in enumerate(lines, 1):
            cells = line.split("\t")
            if len(cells) == 3 and cells[0].isdigit() and re.fullmatch(r"(?:19|20)\d{2}", cells[1]):
                rows.append(dict(index=cells[0], year=cells[1], title=cells[2].strip()))
            elif len(cells) == 1:
                rows.append(dict(title=line))
            else:
                raise ValueError(f"第 {number} 行格式无法识别，请添加表头 / Add column headers")
    if not rows or any(not row.get("title") for row in rows):
        raise ValueError("论文标题不能为空 / Paper title is required")
    for number, row in enumerate(rows, 1):
        row.setdefault("index", str(number))
    return rows
