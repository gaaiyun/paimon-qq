"""One-time administrator provisioning. Receives code and an SSH PUBLIC key on stdin."""
import base64
from contextlib import closing
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import sqlite3
import subprocess
import sys
import tempfile


ACCOUNT = "paimon-qqdesk"
CODE = Path("/usr/local/libexec/paimon-qqdesk")
HOME = Path("/var/lib/paimon-qqdesk")
ROOT = Path(os.environ.get("PAIMON_QQ_ROOT", "/srv/paimon-qq-live"))
QUEUE = ROOT / "data/paimon-workstation"
SHELL = CODE / "bridge-login"
WRAPPER = b"""#!/usr/bin/python3 -I
import os,sys
name='paimon-workstation-rpc-v1'
if sys.argv[1:] != ['-c',name] or os.environ.get('SSH_ORIGINAL_COMMAND') != name:
    raise SystemExit(1)
sys.path.insert(0,'/usr/local/libexec/paimon-qqdesk')
import queue_rpc
try:
    queue_rpc.main()
except Exception:
    raise SystemExit(1)
"""


def new_file(path, content, mode):
    if path == CODE / "workstation.py" and path.is_file() and not path.is_symlink() and path.stat().st_uid == 0:
        initial = content.replace(b"for _ in range(56):", b"for _ in range(16):")
        backup = CODE / "workstation_initial.py"
        if initial != content and path.read_bytes() == initial and not backup.exists():
            path.rename(backup)
    if path == CODE / "queue_rpc.py" and path.is_file() and not path.is_symlink() and path.stat().st_uid == 0:
        initial = content.replace(b"/var/lib/paimon-qqdesk/queue/jobs.sqlite3",
                                  b"/srv/paimon-qq-live/data/paimon-workstation/jobs.sqlite3")
        backup = CODE / "queue_rpc_initial.py"
        if initial != content and path.read_bytes() == initial and not backup.exists():
            path.rename(backup)
    if path.exists():
        if path.is_symlink() or path.stat().st_uid != 0 or path.read_bytes() != content:
            raise ValueError("existing installation file differs: " + path.name)
    else:
        with path.open("xb") as out:
            out.write(content)
    os.chmod(str(path), mode)


def upgrade_code(sources):
    """Upgrade previously shipped queue code and install the fixed public-feed reader."""
    expected = {"queue_rpc.py":{"aa7e415a6ae5ae7ef841766cca51bf82041a21c4559617021fd4ed24be314665",
                                "5c493ea6fb109aed6ba88f7fa1adef36721c6da437a328867a0d63ea5dc7f4f0", "886f005cea1b5e57e7098504c2e63cf6b6c02b24e7ff16762b119e8f031be14f"},
                "workstation.py":{"3616a8b514a8ce3a6d9ff161fbbe466de577d50942bd7338adb29359fd145fad",
                                  "9c15bcd38342b9abf4b7973609e8ff88ee57d75589086c99c149d9af1451a155", "9e3b9911b2992c37a097c8ff313efac7182a27b2b1695f03c0dd6afd89fafbce",
                                  "17bb2cd16c1f49a6b27dc1fed698529c2d5f5926bac669bdc6ba58665f7ab5f9", "8488ae437a5949423691956c6f4ae2fde580ed90a48ae418235bc1e48743bcd4"},
                "public_feeds.py":set()}
    if set(sources)!=set(expected) or CODE.resolve()!=CODE or CODE.stat().st_uid!=0:
        raise ValueError("invalid RPC upgrade target")
    staged = []
    for name in sorted(expected):
        dst=CODE/name
        if dst.is_symlink() or (dst.exists() and (dst.stat().st_uid!=0 or dst.stat().st_mode&0o777!=0o644)):
            raise ValueError("unexpected installed RPC permissions")
        content=base64.b64decode(sources[name],validate=True)
        compile(content,name,"exec")
        old=dst.read_bytes() if dst.exists() else None
        if old==content:continue
        backup=None
        if old is not None:
            digest=hashlib.sha256(old).hexdigest()
            if digest not in expected[name]:raise ValueError("unexpected installed RPC revision")
            backup=CODE/(name+"."+digest+".previous")
            new_file(backup,old,0o600)
            if backup.read_bytes()!=old:raise RuntimeError("RPC backup differs")
        elif name!="public_feeds.py":
            raise ValueError("required installed module missing")
        with tempfile.NamedTemporaryFile(dir=str(CODE),prefix="lookup-stage-",delete=False) as tmp:
            tmp.write(content)
            tmp_path=Path(tmp.name)
        os.chmod(str(tmp_path),0o644)
        if tmp_path.read_bytes()!=content:raise RuntimeError("RPC candidate differs")
        staged.append((dst,tmp_path,backup))
    completed=[]
    try:
        for dst,tmp,backup in staged:
            os.replace(str(tmp),str(dst));completed.append((dst,backup))
    except BaseException:
        for dst,backup in reversed(completed):
            if backup is None:
                dst.unlink()
                continue
            with tempfile.NamedTemporaryFile(dir=str(CODE),prefix="rpc-restore-",delete=False) as tmp:
                tmp.write(backup.read_bytes())
            os.chmod(tmp.name,0o644)
            os.replace(tmp.name,str(dst))
        raise
    print("RPC_UPGRADE_OK files={} verified_backups={} ACL_and_device_key_untouched=true".format(len(expected),sum(bool(row[2]) for row in staged)))


def provision(data):
    os.umask(0o077)
    public = data["public"].strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]{40,120}(?: [A-Za-z0-9_@.-]{1,80})?", public):
        raise ValueError("invalid public key")
    if set(data["sources"]) != {"queue_rpc.py", "workstation.py", "public_feeds.py"}:
        raise ValueError("bad inventory")
    for directory in (CODE, HOME, HOME / ".ssh"):
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid != 0:
            raise ValueError("unexpected directory owner")
        os.chmod(str(directory), 0o755)
    for name, encoded in data["sources"].items():
        code = base64.b64decode(encoded, validate=True)
        compile(code, name, "exec")
        new_file(CODE / name, code, 0o644)
    new_file(SHELL, WRAPPER, 0o755)
    try:
        user = pwd.getpwnam(ACCOUNT)
    except KeyError:
        subprocess.check_call(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", str(HOME),
                               "--shell", str(SHELL), ACCOUNT])
        user = pwd.getpwnam(ACCOUNT)
    if user.pw_uid == 0 or user.pw_dir != str(HOME) or user.pw_shell != str(SHELL) or grp.getgrgid(user.pw_gid).gr_name != ACCOUNT:
        raise ValueError("existing account differs")
    if any(ACCOUNT in g.gr_mem and g.gr_gid != user.pw_gid for g in grp.getgrall()):
        raise ValueError("unexpected supplementary group")
    if subprocess.call(["runuser", "-u", ACCOUNT, "--", "test", "-x", str(CODE.parent)]) != 0:
        if CODE.parent.is_symlink() or CODE.parent.stat().st_uid != 0:
            raise ValueError("unexpected libexec directory")
        subprocess.check_call(["setfacl", "-m", "u:" + ACCOUNT + ":--x", str(CODE.parent)])
    key = ('restrict,command="paimon-workstation-rpc-v1" ' + public + "\n").encode("ascii")
    new_file(HOME / ".ssh/authorized_keys", key, 0o644)
    for directory in (ROOT, ROOT / "data"):
        assert directory.resolve() == directory
        acl = subprocess.check_output(["getfacl", "-cp", str(directory)]).decode()
        if "user:" + ACCOUNT + ":--x" in acl:
            subprocess.check_call(["setfacl", "-x", "u:" + ACCOUNT, str(directory)])
    QUEUE.mkdir(mode=0o770, exist_ok=True)
    if QUEUE.resolve() != QUEUE or QUEUE.stat().st_uid != 0:
        raise ValueError("unexpected queue directory")
    os.chown(str(QUEUE), 0, user.pw_gid)
    os.chmod(str(QUEUE), 0o2770)
    subprocess.check_call(["setfacl", "-m", "u:10000:rwx,d:u:10000:rwx,d:g::rwx,d:o::---", str(QUEUE)])
    path = QUEUE / "jobs.sqlite3"
    if path.exists() and (path.is_symlink() or path.stat().st_uid not in (0, 10000)):
        raise ValueError("unexpected queue file")
    sys.path.insert(0, str(CODE))
    import workstation
    with closing(sqlite3.connect(str(path))) as db, db:
        workstation.define_tables(db)
    os.chown(str(path), 10000, user.pw_gid)
    os.chmod(str(path), 0o660)
    exposed = HOME / "queue"
    exposed.mkdir(exist_ok=True)
    if exposed.is_symlink() or exposed.stat().st_uid != 0:
        raise ValueError("unexpected device queue mount")
    unitname = subprocess.check_output(["systemd-escape", "--path", "--suffix=mount", str(exposed)]).decode().strip()
    unit = Path("/etc/systemd/system") / unitname
    spec = ("[Unit]\nDescription=Paimon QQ fixed desktop actions queue\nRequiresMountsFor=" + str(QUEUE) +
            "\n[Mount]\nWhat=" + str(QUEUE) + "\nWhere=" + str(exposed) +
            "\nType=none\nOptions=bind,nosuid,nodev,noexec\n[Install]\nWantedBy=local-fs.target\n")
    new_file(unit, spec.encode("ascii"), 0o644)
    subprocess.check_call(["systemctl","daemon-reload"])
    subprocess.check_call(["systemctl","enable","--now",unitname])
    if not exposed.samefile(QUEUE):
        raise RuntimeError("queue bind mount was not established")
    print("PROVISIONED restricted_account=true queue_only_mount=true profile_traversal=false")


if __name__ == "__main__":
    request=json.load(sys.stdin)
    if request.get("mode")=="upgrade-code":
        upgrade_code(request["sources"])
    else:
        provision(request)
