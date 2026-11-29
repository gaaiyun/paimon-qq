"""Personal QQ bridge. Only the named desktop apps and this installation's generated documents are reachable."""
import ctypes
import hashlib
import io
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

import workstation
import local_documents
import edge_channel


RUNTIME = Path(__file__).resolve().parent.parent
BASE = RUNTIME
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_last_status = ("",0.0)
_last_failure = ""
_last_connected = 0
_edge_server = None


def worker_status(phase):
    global _last_status,_last_failure,_last_connected
    now=time.monotonic()
    if _last_status[0]==phase and now-_last_status[1]<60:
        return
    try:
        if phase.startswith("retry_"): _last_failure=phase
        if phase=="online": _last_connected=int(time.time())
        (RUNTIME/"state"/"worker-status.json").write_text(json.dumps({"phase":phase,"at":int(time.time()),
            "previous_failure":_last_failure,"last_connected":_last_connected}),encoding="ascii")
        _last_status=phase,now
    except OSError:
        pass


def workbook(rows):
    book = ET.Element("workbook", xmlns=_NS, attrib={"xmlns:r": _DOC})
    ET.SubElement(ET.SubElement(book, "sheets"), "sheet", name="表格", sheetId="1", attrib={"r:id": "rId1"})
    sheet = ET.Element("worksheet", xmlns=_NS)
    data = ET.SubElement(sheet, "sheetData")
    for i, cells in enumerate(rows, 1):
        row = ET.SubElement(data, "row", r=str(i))
        for j, cell in enumerate(cells):
            entry = ET.SubElement(row, "c", r=chr(65 + j) + str(i), t="inlineStr")
            node = ET.SubElement(ET.SubElement(entry, "is"), "t", {"xml:space": "preserve"})
            node.text = cell
    rootrels = ET.Element("Relationships", xmlns=_PKG)
    ET.SubElement(rootrels, "Relationship", Id="rId1", Type=_DOC + "/officeDocument", Target="xl/workbook.xml")
    bookrels = ET.Element("Relationships", xmlns=_PKG)
    ET.SubElement(bookrels, "Relationship", Id="rId1", Type=_DOC + "/worksheet", Target="worksheets/sheet1.xml")
    types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    ET.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    ET.SubElement(types, "Override", PartName="/xl/workbook.xml", ContentType=mime + "sheet.main+xml")
    ET.SubElement(types, "Override", PartName="/xl/worksheets/sheet1.xml", ContentType=mime + "worksheet+xml")
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as out:
        for path, content in (("[Content_Types].xml", types), ("_rels/.rels", rootrels),
                              ("xl/workbook.xml", book), ("xl/_rels/workbook.xml.rels", bookrels),
                              ("xl/worksheets/sheet1.xml", sheet)):
            out.writestr(path, ET.tostring(content, encoding="utf-8", xml_declaration=True))
    with ZipFile(buf) as checked:
        cells = ET.fromstring(checked.read("xl/worksheets/sheet1.xml")).findall(".//{%s}t" % _NS)
        if checked.testzip() or [c.text or "" for c in cells] != [v for row in rows for v in row]:
            raise ValueError("workbook validation failed")
    return buf.getvalue()


def no_links(path):
    return not (path.is_symlink() or (path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400))


def output(base, kind, ref):
    if not re.fullmatch("[0-9a-f]{24}", ref) or kind not in ("note", "sheet"):
        raise ValueError("invalid artifact identifier")
    folder = base / "outputs"
    name = ("便签-" + ref + ".txt") if kind == "note" else ("表格-" + ref + ".xlsx")
    result = folder / name
    if not all(no_links(p) for p in (base, folder, result)):
        raise ValueError("linked artifact")
    return result


def executable(app):
    if app in ("calculator", "notepad"):
        return Path(os.environ["SystemRoot"]) / "System32" / ("calc.exe" if app == "calculator" else "notepad.exe")
    import winreg
    roots = [Path(os.environ[k]).resolve() for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)]
    for access in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, access=winreg.KEY_READ | access) as k:
                p = Path(winreg.QueryValueEx(k, "")[0].strip('"')).resolve(strict=True)
            if p.name.lower() == "excel.exe" and any(p.is_relative_to(root) for root in roots):
                return p
        except OSError:
            pass
    return None


def visible(app, stem=""):
    from ctypes import wintypes
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    found = False
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        nonlocal found
        if not user.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return True
        try:
            path, n = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(n)):
                return True
            title = ctypes.create_unicode_buffer(1024)
            user.GetWindowTextW(hwnd, title, len(title))
            names = {"calculator": ("calculatorapp.exe", "calculator.exe", "calc.exe"),
                     "notepad": ("notepad.exe",), "excel": ("excel.exe",)}
            found = Path(path.value).name.lower() in names[app] and stem.lower() in title.value.lower()
            return not found
        finally:
            kernel.CloseHandle(handle)
    user.EnumWindows(visit, 0)
    return found


def perform(base, db, job):
    kind, payload, ref = job["kind"], job["payload"], job["id"]
    if kind in ("note", "sheet"):
        if shutil.disk_usage(base).free < 8 * 1024 * 1024:
            return "failed", "no_space", ""
        path = output(base, kind, ref)
        content = payload.encode("utf-8-sig") if kind == "note" else workbook(workstation.sheet_rows(payload))
        digest = hashlib.sha256(content).hexdigest()
        if path.exists():
            return "failed", "error", ""
        # An exFAT volume-wide FlushFileBuffers can stall unrelated disk work.
        # Close, read back and then publish. Windows rename refuses an existing target.
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".paimon-", suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        try:
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                return "failed", "error", ""
            temporary.rename(path)
        finally:
            temporary.unlink(missing_ok=True)
        if path.stat().st_size != len(content):
            return "failed", "error", ""
        return "done", "saved:" + ref, digest
    arg = None
    app = kind
    if kind in ("open_note", "open_sheet"):
        target = "note" if kind == "open_note" else "sheet"
        prev = db.execute("SELECT id,sha FROM ledger WHERE kind=? AND status='done' ORDER BY rowid DESC LIMIT 1",
                          (target,)).fetchone()
        if not prev:
            return "failed", "missing", ""
        arg = output(base, target, prev[0])
        if not arg.is_file() or arg.stat().st_size > 1024 * 1024 or hashlib.sha256(arg.read_bytes()).hexdigest() != prev[1]:
            return "failed", "missing", ""
        app = "notepad" if target == "note" else "excel"
    program = executable(app)
    if not program or not program.is_file():
        return "failed", "unavailable", ""
    stem = arg.stem if arg else ""
    if visible(app, stem):
        return "done", "visible", ""
    subprocess.Popen([str(program)] + ([str(arg)] if arg else []), shell=False, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        time.sleep(0.3)
        if visible(app, stem):
            return "done", "opened", ""
    return "failed", "unconfirmed", ""


def handle(base, job, state_dir=None, index_dir=None):
    if (not isinstance(job, dict) or set(job) != {"id","kind","payload"} or not isinstance(job["id"], str)
            or not re.fullmatch("[0-9a-f]{24}", job["id"]) or not workstation.valid(job["kind"], job["payload"])):
        raise ValueError("invalid job")
    db = sqlite3.connect((state_dir or base / "state") / "local.sqlite3", timeout=5)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS ledger(id TEXT PRIMARY KEY, kind TEXT, status TEXT, result TEXT, sha TEXT)")
            seen = db.execute("INSERT OR IGNORE INTO ledger VALUES(?,?,'started','','')", (job["id"], job["kind"])).rowcount
        if not seen:
            status, result = db.execute("SELECT status,result FROM ledger WHERE id=?", (job["id"],)).fetchone()
            if job["kind"] == "lookup":
                # A read can safely be repeated after reconnect. Do not persist excerpts here.
                return "done",json.dumps(local_documents.lookup(index_dir or local_documents.INDEX_STATE,job["payload"]),ensure_ascii=False)
            return ("failed", "unconfirmed") if status == "started" else (status, result)
        try:
            if job["kind"] == "lookup":
                status, result, sha = "done",json.dumps(local_documents.lookup(index_dir or local_documents.INDEX_STATE,job["payload"]),ensure_ascii=False),""
            elif job["kind"] == "public_cards":
                site = job["payload"]
                edge = _edge_server.channel.ask(site) if _edge_server else None
                cards, reason = (edge, "edge") if edge else workstation.public_feeds.fetch(site)
                if cards:
                    packet = {"via":"edge","cards":cards[:3]} if reason == "edge" else cards[:3]
                    result = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
                    workstation.decode_cards(site, result)
                    status, sha = "done", ""
                else:
                    status, result, sha = "failed", reason if workstation.card_failure(reason) else "unavailable", ""
            else:
                status, result, sha = perform(base, db, job)
        except (OSError, ValueError, sqlite3.Error):
            status, result, sha = "failed", "error", ""
        with db:
            db.execute("UPDATE ledger SET status=?,result=?,sha=? WHERE id=?", (status, "" if job["kind"]=="lookup" else result, sha, job["id"]))
        return status, result
    finally:
        db.close()


def session():
    worker_status("connecting")
    sysdir = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH"
    secret = RUNTIME / "private"
    selection = secret / "server_host"
    host = str(IPv4Address(selection.read_text(encoding="ascii").strip()))
    pins = secret / ("known_hosts-" + host if selection.is_file() else "known_hosts")
    args = [str(sysdir / "ssh.exe"), "-F", "NUL", "-T", "-i", str(secret / "device"), "-o", "BatchMode=yes",
            "-o", "IdentitiesOnly=yes", "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
            "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + pins.as_posix(),
            "-o", "GlobalKnownHostsFile=NUL", "-o", "ConnectTimeout=25", "-o", "ServerAliveInterval=20",
            "-o", "ServerAliveCountMax=2", "paimon-qqdesk@" + host, "paimon-workstation-rpc-v1"]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW) as pipe:
        def rpc(request):
            timeout=threading.Timer(40,lambda: pipe.kill() if pipe.poll() is None else None)
            timeout.daemon=True
            timeout.start()
            try:
                pipe.stdin.write((json.dumps(request, ensure_ascii=True) + "\n").encode("ascii"))
                pipe.stdin.flush()
                line = pipe.stdout.readline(16000)
            finally:
                timeout.cancel()
            if not line or not line.endswith(b"\n"):
                if pipe.poll() is not None:
                    reason=pipe.stderr.read(4096).lower()
                    for key,marker in ((b"timed out","transport_timeout"),(b"permission denied","device_auth"),
                                       (b"connection reset","transport_reset"),(b"host key","host_identity")):
                        if key in reason:
                            worker_status("retry_"+marker)
                            break
                raise ConnectionError()
            return json.loads(line)
        try:
            worker_status("starting_index")
            local_documents.warm(local_documents.INDEX_STATE)
            worker_status("polling")
            while True:
                job = rpc({"op": "poll"})["job"]
                worker_status("online")
                if job:
                    status, result = handle(BASE, job, RUNTIME / "state")
                    rpc({"op": "ack", "id": job["id"], "status": status, "result": result})
                else:
                    time.sleep(2.5)
        finally:
            pipe.terminate()


if __name__ == "__main__":
    try:
        _edge_server = edge_channel.start(RUNTIME)
    except (OSError, ValueError):
        pass  # The anonymous public reader also runs without the optional paired extension.
    retry_delay=8
    while True:
        began=time.monotonic()
        try:
            session()
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            tb=error.__traceback__
            while tb.tb_next: tb=tb.tb_next
            if not _last_status[0].startswith("retry_"):
                worker_status("retry_"+type(error).__name__+"_"+str(getattr(error,"errno",0))+"_"+Path(tb.tb_frame.f_code.co_filename).name+"_"+str(tb.tb_lineno))
            retry_delay=8 if time.monotonic()-began>90 else min(30,retry_delay+4)
            time.sleep(retry_delay)
