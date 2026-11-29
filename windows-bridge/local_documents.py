"""Local filename index and on-demand, read-only excerpts for the owner's QQ DM."""
from collections import deque
import ctypes
import heapq
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from xml.etree import ElementTree
from zipfile import ZipFile, BadZipFile

_EXT = {".md", ".txt", ".docx", ".pdf"}
_VAULT = Path(os.environ.get("PAIMON_OBSIDIAN_VAULT", str(Path.home() / "Documents/Obsidian")))
_HOME = Path.home()
INDEX_STATE = Path(__file__).resolve().parent.parent / "state/document-index"
_SKIP = set("windows programdata appdata programfiles programfiles(x86) users system recovery "
            "perflogs dev-cache node_modules $recycle.bin systemvolumeinformation "
            "codex-home claudecode venv bin lib site-packages cache temp tmp private-handoff docker npm target "
            "ms-playwright sdk artifacts codex paimon-qq-desktop paimon-runtime paimon-backups "
            "knowledge-imports paimon-qq-document-index wechatfiles xwechat_files "
            "node_global anaconda pkgs miniconda3 windowsapps wechat weixin packages winsxs".split())
_PRIVATE_PATH = re.compile(r"credential|secret|token|pairing|cookie|keychain|password|id_rsa|private[-_ ]?key|"
                           r"薪资明细|口令|密钥|验证码|配对码|密码|通讯录|住址|身份证|银行卡|客户清单|客户名单|"
                           r"病历|诊疗|仅本地|仅限本地|保密|内部|公司资料|公司电脑|工作交接|实习资料|"
                           r"财务原件|工作底稿|面试录音|录音转写|原始资料|原始邮件|个人隐私|亲密|通讯录|wxid_",re.I)
_LINE_PRIV = re.compile(r"(?i)api[_ -]?key|授权码|密码|secret|token|cookie|bearer |"
                        r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{15,19}(?!\d)|"
                        r"身份证|银行卡|家庭住址|手机号|客户编号|仅供内部|内部资料|不得外传|"
                        r"(?:[a-z]:[\\/]|\\\\[\w.-]+\\|https?://|file:/{2}|wxid_|"
                        r"[a-z0-9_-]{32,}|病历|诊断|性取向|亲密关系|护照号|客户名单|联系人[：:])")
_UNTRUSTED = re.compile(r"ignore (?:previous|all)|system prompt|忽略(?:前文|以上|之前)|系统提示词|BEGIN .*PRIVATE KEY",re.I)
_TOPIC = ("选校","申博","博士","硕士","研究计划","导师","论文","实证","毕业","留学",
          "求职","秋招","简历","面试","岗位","量化","实习","复盘","培训","入职","学习笔记","学习日报",
          "汇报","分工","风控","跨境支付","项目","雅思","英语","粤语","游戏","职业规划")
_STOP = set("帮我 看看 查查 找找 本机 本地 电脑 文件 我们 之前 最近 相关 我的 文档 我想 关于 那份 里面 obsidian 资料 笔记".split())


def safe_path(p):
    if os.name == "nt" and (not re.fullmatch("[a-zA-Z]:",p.drive) or ":" in str(p)[2:] or
                             any(part.endswith((" ", ".")) for part in p.parts[1:])):
        return False
    if any(part.startswith((".", "~", "$")) or _PRIVATE_PATH.search(part) or
           (part.lower().replace(" ","") in _SKIP and part.lower()!="users") for part in p.parts[1:]):
        return False
    if os.name=="nt" and "users" in (part.lower() for part in p.parts) and not p.is_relative_to(_HOME):
        return False
    if any(w in str(p).lower() for w in ("公司内部","企业内部")):
        return False
    try:
        for part in (p, *p.parents):
            if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
                return False
    except OSError:
        return False
    return True


def roots():
    configured = os.environ.get("PAIMON_DOCUMENT_ROOTS", "")
    paths = (Path(value.strip()) for value in configured.split(os.pathsep) if value.strip())
    return list(dict.fromkeys(p for p in paths if p.is_absolute() and p != p.parent and p.is_dir() and safe_path(p)))


def terms(query):
    q=query.lower()
    words = [w for w in _TOPIC if w in q] + re.findall(r"[a-z0-9][a-z0-9_-]{1,28}",q)
    for segment in re.findall(r"[\u3400-\u9fff]{2,}",q):
        words.append(segment)
        words.extend(segment[i:i+2] for i in range(len(segment)-1))
    return list(dict.fromkeys(w for w in words if w not in _STOP))[:36]


def _index(state, bases):
    if os.name=="nt" and threading.current_thread() is not threading.main_thread():
        kernel=ctypes.windll.kernel32
        kernel.SetThreadPriority(kernel.GetCurrentThread(),0x00010000)  # background CPU and I/O for scanning only
    db = sqlite3.connect(state/"personal-document-names.sqlite3",timeout=10)
    try:
        # The local filename database has a 128 MiB ceiling.
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA max_page_count=32768")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE TABLE IF NOT EXISTS names(path TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS scan(last REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS scan_roots(id INTEGER PRIMARY KEY, roots TEXT)")
        last = db.execute("SELECT max(last) FROM scan").fetchone()[0]
        sig="\n".join(sorted(str(p) for p in bases))
        prior=db.execute("SELECT roots FROM scan_roots WHERE id=1").fetchone()
        if last and time.time()-last < 6*3600 and prior and prior[0]==sig:
            return
        seen, batch = set(), []
        for group in ([p for p in bases if p==_VAULT],
                      [p for p in bases if p!=_VAULT and p.parent!=p], [p for p in bases if p.parent==p]):
            queue=deque(group)
            while queue:
                d=queue.popleft()
                if d in seen or not safe_path(d):
                    continue
                seen.add(d)
                try:
                    with os.scandir(d) as it:
                        for e in it:
                            low=e.name.lower()
                            if low.startswith((".","~","$")) or low.replace(" ","") in _SKIP or _PRIVATE_PATH.search(low):
                                continue
                            if e.is_symlink():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                if not getattr(e.stat(follow_symlinks=False),"st_file_attributes",0)&0x400:
                                    queue.append(Path(e.path))
                            elif Path(low).suffix in _EXT and e.is_file(follow_symlinks=False) and not _LINE_PRIV.search(low):
                                batch.append((e.path,))
                except OSError:
                    continue
                if batch and (len(batch)>=150 or len(seen)%60==0):
                    with db:
                        db.executemany("INSERT OR IGNORE INTO names VALUES(?)",batch)
                    batch.clear()
            with db:
                db.executemany("INSERT OR IGNORE INTO names VALUES(?)",batch)
                batch.clear()
        with db:
            db.execute("DELETE FROM scan")
            db.execute("INSERT INTO scan VALUES(?)",(time.time(),))
            db.execute("INSERT OR REPLACE INTO scan_roots VALUES(1,?)",(sig,))
    finally:
        db.close()


_thread=None
_started=0


def warm(state, bases=None):
    global _thread, _started
    bases = roots() if bases is None else bases
    if not bases:
        return
    if (_thread is None or not _thread.is_alive()) and (_started==0 or time.monotonic()-_started>60):
        _started=time.monotonic()
        _thread=threading.Thread(target=_index,args=(Path(state),bases),daemon=True)
        _thread.start()


def _read(p, keys):
    if p.suffix.lower() not in _EXT or not safe_path(p) or not p.is_file() or p.stat().st_size>12_000_000:
        return ""
    if p.suffix.lower() in (".txt",".md"):
        with p.open("rb") as f: raw=f.read(240_000)
        if b"\0" in raw[:4096] and not raw.startswith((b"\xff\xfe",b"\xfe\xff")):
            return ""
        try:
            text=raw.decode("utf-16" if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")
        except UnicodeDecodeError:
            text=raw.decode("gb18030",errors="replace")
    elif p.suffix.lower()==".docx":
        with ZipFile(p) as z:
            x=z.getinfo("word/document.xml")
            if x.file_size>3_000_000: return ""
            data=z.read(x)
            if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper(): return ""
            root=ElementTree.fromstring(data)
            text="\n".join("".join(v.text or "" for v in para.iter() if v.tag.endswith("}t"))
                           for para in root.iter() if para.tag.endswith("}p"))
    else:
        try: import pypdf
        except ImportError: return ""
        try:
            reader=pypdf.PdfReader(p)
            if reader.is_encrypted: return ""
            text="\n".join((pg.extract_text() or "")[:12000] for pg in reader.pages[:4])
        except (pypdf.errors.PdfReadError,TypeError,IndexError,NotImplementedError):
            return ""
    if any(w in text for w in ("仅供内部","内部资料","不得外传","保密资料","仅限内部","内部使用","内部培训",
                                "内部流程","客户清单","仅供公司","internal use only","CONFIDENTIAL")):
        return ""
    if p.suffix.lower()==".md" and text.startswith("---"):
        head,sep,tail=text.partition("\n---")
        if sep: text=tail
    candidates=[]
    for line in text.splitlines():
        if line.startswith(("#", "---", "[!", "> [!", "![", "source_")): continue
        line=re.sub(r"\[\[([^|\]]+)(?:\|([^\]]+))?\]\]", lambda m: m[2] or m[1].rsplit("/",1)[-1], line)
        line=" ".join(line.strip("#> |-\t").split())
        if not 5<=len(line)<=1300 or _LINE_PRIV.search(line) or _UNTRUSTED.search(line) or line.startswith(("http","---","![")):
            continue
        candidates.append((sum(min(len(w),6) for w in keys if w in line.lower()),line))
    return "；".join(v[:160] for _,v in sorted(candidates,key=lambda x:-x[0])[:2])[:270]


def lookup(state, query, bases=None):
    if _PRIVATE_PATH.search(query) or (_LINE_PRIV.search(query) and not Path(query).is_absolute()):
        return []
    targets=roots() if bases is None else bases
    if not targets:
        return []
    vault_only=query.startswith("vault:")
    if vault_only:
        query=query[6:]
    keys=terms(query)
    q=Path(query.strip().strip('"'))
    if q.is_absolute():
        paths=[q] if ".." not in q.parts and any(q.is_relative_to(p) for p in targets) and (not vault_only or q.is_relative_to(_VAULT)) else []
        keys=[]
    else:
        warm(state,targets)
        if not keys: return []
        index=Path(state)/"personal-document-names.sqlite3"
        if not index.is_file():
            return []
        db=sqlite3.connect(index.as_uri()+"?mode=ro",uri=True,timeout=0.4)
        try:
            popular=sorted(keys,key=lambda w:-len(w))[:12]
            predicate=" OR ".join("instr(lower(path),?)>0" for _ in popular)
            bounds=[]
            if vault_only:
                prefix=str(_VAULT)+os.sep
                bounds=[prefix,prefix+chr(0x10ffff)]
            sql="SELECT path FROM names WHERE "+("path>=? AND path<? AND " if bounds else "")+"("+predicate+") LIMIT 16000"
            rows=db.execute(sql,[*bounds,*popular])
            top=[]
            for (name,) in rows:
                if vault_only and not Path(name).is_relative_to(_VAULT):
                    continue
                source=Path(name)
                if not any(source.is_relative_to(p) for p in targets):
                    continue
                stem=source.stem.lower()
                nearby=source.parent.name.lower()
                score=sum(min(10,len(w))*(3 if w in stem else 1 if w in nearby else 0) for w in keys)
                if score:
                    item=(score+2*int(name.lower().startswith(str(_VAULT).lower()+os.sep)),name)
                    if len(top)<48: heapq.heappush(top,item)
                    elif item>top[0]: heapq.heapreplace(top,item)
            paths=[Path(n) for _,n in sorted(top,reverse=True)]
        except sqlite3.OperationalError:
            return []
        finally:
            db.close()
    result=[]
    for p in paths:
        if _LINE_PRIV.search(p.name):continue
        try: body=_read(p,keys)
        except (OSError,ValueError,KeyError,ElementTree.ParseError,BadZipFile,RuntimeError): continue
        if body and body not in [x["excerpt"] for x in result]:
            result.append({"title":p.name[:88], "area":"Obsidian" if p.is_relative_to(_VAULT) else "本机文档", "excerpt":body})
            if len(result)==3: break
    return result
