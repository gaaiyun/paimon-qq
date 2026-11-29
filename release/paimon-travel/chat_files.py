"""Read an owner's QQ text attachment or deduplicate its table without using an LLM."""

import csv
from contextlib import closing
from hashlib import sha256
import io
from pathlib import Path
import re
import sqlite3
import subprocess
import time


SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".docx", ".pdf"}
_MAX_BYTES = 1024 * 1024
_CHARS = str.maketrans("剛傳檔讀統計複筆數幾資這個幫內容過", "刚传档读统计复笔数几资这个帮内容过")


def request(text):
    line = text.strip().translate(_CHARS)
    if len(line) > 160 or re.search(r"[A-Za-z]:[\\/]|[「“『]|不要|不用|别|別|如果|假如|怎么才能|怎麼才能", line):
        return None
    if not re.search(r"附件|文件|档案|这份表|那份表|刚才的表|csv|tsv", line, re.I):
        return None
    if re.search(r"(整理|排版|导出|轉|转|做)成?\s*PDF", line, re.I):
        return "pdf_copy"
    if re.search(r"去重|去掉重复|移除重复|删除重复|刪除重复", line):
        return "deduplicate"
    if re.search(r"统计|多少行|几行|几列|多少列|多少笔", line):
        return "count"
    if re.search(r"读|看看|看一下|写了什么|寫了什麼|预览|預覽", line):
        return "read"


def incoming(raw, text, cache):
    """Match the adapter-generated suffix, with the private raw caption kept separate."""
    attachments = raw.get("attachments")
    if not isinstance(attachments, list) or len(attachments) != 1 or not isinstance(attachments[0], dict):
        return None
    name = attachments[0].get("filename")
    if not isinstance(name, str) or not re.fullmatch(r"[^\\/\x00-\x1f()\[\]]{1,140}", name) or Path(name).suffix.lower() not in SUFFIXES:
        return None
    caption = (raw.get("content") or "").strip()
    op = request("附件 " + caption) if caption else "received"
    if not op:
        return None
    prefix = (caption + "\n\n" if caption else "") + "[file: " + name + " ("
    if not text.startswith(prefix) or not text.endswith(")]"):
        return None
    path = Path(text[len(prefix):-2])
    if path.parent != cache or not re.fullmatch(r"doc_[0-9a-f]{12}_" + re.escape(name), path.name):
        return None
    return path.name, op


def _file(cache, name):
    path = cache / name
    if path.parent != cache or path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_BYTES:
        raise ValueError
    return path


def process(home, cache, owner, op, new_name=None, *, received_at=None):
    folder = home / "paimon-media"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = sha256(owner.encode()).hexdigest()
    now = time.time()
    with closing(sqlite3.connect(folder / "attachments.sqlite3", timeout=4)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS recent(owner TEXT PRIMARY KEY, name TEXT, stamp REAL)")
        if new_name:
            stamp = min(now, received_at) if received_at else now
            db.execute("INSERT INTO recent VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET "
                       "name=excluded.name,stamp=excluded.stamp WHERE excluded.stamp>=recent.stamp", (key,new_name,stamp))
        row = db.execute("SELECT name FROM recent WHERE owner=? AND stamp>?", (key,now-86400)).fetchone()
    if not new_name and not row:
        return "这个私聊最近一天里没有收到可处理的附件。可以发 TXT、Markdown、CSV、TSV、Word（DOCX）或文字版 PDF。", None
    try:
        path = _file(cache, new_name or row[0])
        data = path.read_bytes()
        if len(data) > _MAX_BYTES:
            raise ValueError
        if path.suffix.lower() in {".docx", ".pdf"}:
            from .document_text import extract
            try:
                text = extract(data, path.suffix.lower())
            except (ValueError, subprocess.TimeoutExpired):
                return "我没读出正文。可以发小于 1 MiB 的 DOCX，或 30 页以内、可选中文字的未加密 PDF。", None
        else:
            if b"\0" in data:
                raise ValueError
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
    except (OSError, ValueError):
        return "这份附件已过期、超过 1 MiB，或不是可读取的 UTF-8 / GB18030 文本。", None
    name = path.name[17:]
    if op == "pdf_copy":
        from .document_text import reading_copy
        try:
            return "我按原文段落排了一份阅读版。", (reading_copy(text), "阅读版-" + Path(name).stem + ".pdf")
        except (OSError, ValueError, StopIteration):
            return "这份材料未能生成阅读版 PDF，可以先让我读一段。", None
    if op == "received":
        return f"收到《{name}》，共 {len(data)} 字节。", None
    if op == "read":
        return f"《{name}》" + ("前 600 字" if len(text)>600 else "全文") + "：\n" + text[:600], None
    if path.suffix.lower() not in {".csv", ".tsv"}:
        if op == "count":
            return f"《{name}》有 {len(text.splitlines())} 行，{len(text)} 个字符。", None
        return "整行去重支持 CSV 和 TSV。", None
    delimiter = "\t" if path.suffix.lower()==".tsv" else ","
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        header = next(reader, [])
        rows = []
        for fields in reader:
            if len(rows)>=20000 or len(fields)>150 or any(len(cell)>32000 for cell in fields):
                raise ValueError
            rows.append(tuple(fields))
    except (csv.Error, ValueError):
        return "这份表格格式异常或超出处理上限（2 万行、150 列，每格 3.2 万字）。", None
    if not header:
        return "这份表没有表头，无法按数据行处理。", None
    if len(header) > 150 or any(len(r)!=len(header) for r in rows):
        return "表头和数据列数不一致，或表格超过 150 列。", None
    unique = dict.fromkeys(rows)
    summary = f"《{name}》共 {len(header)} 列、{len(rows)} 条数据（首行作表头），其中 {len(rows)-len(unique)} 条是整行重复。"
    if op == "count":
        return summary, None
    result = io.StringIO(newline="")
    writer = csv.writer(result, delimiter=delimiter)
    escaped = False
    for record in (header, *unique):
        cells = []
        for cell in record:
            formula = cell.lstrip().startswith(("=", "+", "-", "@")) and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?",cell)
            escaped |= formula
            cells.append("'" + cell if formula else cell)
        writer.writerow(cells)
    note = " 公式样式字段已转为文本。" if escaped else ""
    return summary + f" 去重后保留 {len(unique)} 条。"+note, (result.getvalue().encode("utf-8-sig"), "去重-"+name)
