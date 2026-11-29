"""Manage staged Docker releases under PAIMON_QQ_ROOT."""
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time


ROOT = Path(os.environ.get('PAIMON_QQ_ROOT', '/srv/paimon-qq-live'))
DATA = ROOT / 'data'
LIVE = DATA / 'plugins/paimon-travel'
NAME = os.environ.get('PAIMON_QQ_CONTAINER', 'paimon-qq')
MOUNT = '/opt/data/plugins/paimon-travel'
LOG = DATA / 'logs/gateway.log'
UID = 10000


def check(value, reason):
    if not value:
        raise RuntimeError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def manifest(directory):
    check(directory.is_dir() and not directory.is_symlink(), 'plugin directory missing or linked')
    result = {}
    for p in sorted(directory.rglob('*')):
        check(not p.is_symlink() and (p.is_dir() or p.is_file()), 'unsupported file in plugin')
        rel = p.relative_to(directory)
        if p.is_file() and '__pycache__' not in rel.parts and p.suffix != '.pyc':
            result[str(rel)] = digest(p.read_bytes())
    return result


def docker(*args, **kwargs):
    return subprocess.check_output(['docker'] + list(args), stderr=subprocess.PIPE, timeout=75, **kwargs)


def topology():
    info = json.loads(docker('inspect', NAME))[0]
    check(info['Config']['User'] in ('10000:10000', '10000'), 'unexpected container user')
    check(any(m['Destination'] == '/opt/data' and m['Source'] == str(DATA) and m['RW']
              for m in info['Mounts']), 'unexpected container data mount')
    check(not any(m['Destination'].startswith('/opt/data/') for m in info['Mounts']), 'nested data mount')
    return info['State']['Running']


def gateway():
    state = read_json(DATA / 'gateway_state.json')
    qq = state.get('platforms', {}).get('qqbot', {})
    return (state.get('gateway_state') == 'running' and qq.get('state') == 'connected', state.get('active_agents'))


def position():
    s = LOG.stat()
    return s.st_ino, s.st_size


def wait_ready(start):
    for _ in range(85):
        inode, size = position()
        offset = start[1] if (inode == start[0] and size >= start[1]) else 0
        with LOG.open('rb') as logs:
            logs.seek(offset)
            new = logs.read()
        qq_event = b'Ready, session_id=' in new or any(b'qqbot' in row.lower() and b'resumed' in row.lower() for row in new.splitlines())
        if qq_event and gateway()[0] and topology():
            return
        time.sleep(1)
    raise RuntimeError('fresh QQ gateway READY not observed')


def profiles():
    return {n: digest((DATA / n).read_bytes()) for n in ('config.yaml', 'SOUL.md')}


def apply_persona(previous, replacement):
    """Update only the identity prefix in open QQ DMs while the gateway is stopped."""
    path = DATA / 'SOUL.md'
    check(path.is_file() and not path.is_symlink(), 'unexpected persona path')
    before_file = path.read_bytes()
    check(before_file in (previous, replacement), 'unexpected live persona')
    before = previous.decode('utf-8').strip()
    after = replacement.decode('utf-8').strip()
    stat = path.stat()
    def write_file(data):
        with tempfile.NamedTemporaryFile(dir=str(DATA), prefix='.soul-', delete=False) as f:
            f.write(data)
            os.fchown(f.fileno(), stat.st_uid, stat.st_gid)
            os.fchmod(f.fileno(), stat.st_mode & 0o777)
        os.replace(f.name, str(path))
    db = sqlite3.connect(str(DATA / 'state.db'), timeout=10)
    try:
        db.execute('BEGIN IMMEDIATE')
        for sid, prompt in db.execute("SELECT id, system_prompt FROM sessions WHERE source='qqbot' AND chat_type='dm' AND ended_at IS NULL").fetchall():
            if not prompt or prompt.startswith(after):
                continue
            check(prompt.startswith(before), 'active QQ session uses a different identity prefix')
            db.execute('UPDATE sessions SET system_prompt=? WHERE id=?', (after + prompt[len(before):], sid))
        if before_file != replacement:
            write_file(replacement)
        db.commit()
    except BaseException:
        db.rollback()
        if path.read_bytes() != before_file:
            write_file(before_file)
        raise
    finally:
        db.close()


def allowed_member(name):
    p = PurePosixPath(name)
    return (re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_./-]*', name) and not p.is_absolute()
            and '..' not in p.parts and str(p) == name and '__pycache__' not in p.parts
            and p.suffix != '.pyc' and name not in ('config.yaml', 'SOUL.md', 'auth.json', 'state.db'))


def check_python(tree):
    batch = json.dumps({str(p.relative_to(tree)): p.read_text(encoding='utf-8-sig') for p in tree.rglob('*.py')})
    checker = "import json,sys; files=json.load(sys.stdin); [compile(s,n,'exec') for n,s in files.items()]"
    docker('exec', '-i', NAME, 'python', '-B', '-c', checker, input=batch.encode())
    checker = "import sys,yaml; assert yaml.safe_load(sys.stdin)['name']=='paimon-travel'"
    docker('exec', '-i', NAME, 'python', '-B', '-c', checker, input=(tree/'plugin.yaml').read_bytes())


def prepare(release, bundle_sha, upload):
    check(re.fullmatch('[a-f0-9]{32}', upload), 'invalid upload id')
    package = release / ('upload-' + upload + '.tgz')
    check(package.is_file() and not package.is_symlink() and digest(package.read_bytes()) == bundle_sha, 'uploaded bundle checksum mismatch')
    candidate = release / bundle_sha
    if not candidate.exists():
        work = Path(tempfile.mkdtemp(prefix='preparing-', dir=str(release)))
        tree = work / 'plugin'
        tree.mkdir()
        with tarfile.open(str(package), 'r:gz') as archive:
            members = archive.getmembers()
            check(all(m.isfile() and allowed_member(m.name) for m in members), 'unsafe package member')
            check(len({m.name for m in members}) == len(members), 'duplicate package member')
            expected = json.load(archive.extractfile('expected.json'))
            check({'__init__.py', 'plugin.yaml'} <= set(expected), 'plugin entry points missing')
            check(set(expected) | {'expected.json'} == {m.name for m in members}, 'package inventory mismatch')
            for m in members:
                if m.name != 'expected.json':
                    out = tree / m.name
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(archive.extractfile(m).read())
        check(manifest(tree) == expected, 'candidate does not match the local manifest')
        check_python(tree)
        (work / 'expected.json').write_text(json.dumps(expected, sort_keys=True))
        os.rename(str(work), str(candidate))
    expected = read_json(candidate / 'expected.json')
    check(manifest(candidate / 'plugin') == expected, 'stored candidate changed')
    print('PREPARED SHA256={} files={} runtime_compile=ok'.format(bundle_sha, len(expected)))


def verify_live(expected):
    check(manifest(LIVE) == expected, 'live files differ from selected release')
    for path in [LIVE] + list(LIVE.rglob('*')):
        if '__pycache__' in path.relative_to(LIVE).parts or path.suffix == '.pyc':
            continue
        st = path.stat()
        check((st.st_uid, st.st_gid) == (UID, UID), 'incorrect plugin ownership')
        check(st.st_mode & 0o777 == (0o700 if path.is_dir() else 0o600), 'incorrect plugin permissions')
    reads = "import os,pathlib; p=pathlib.Path({!r}); assert all(os.access(str(f),os.R_OK) for f in [p,*p.rglob('*')])".format(MOUNT)
    docker('exec', NAME, 'python', '-B', '-c', reads)


def switch(release, action, bundle_sha):
    previous = read_json(release / 'previous-manifest.json')
    record = release / 'active-bundle'
    mark = record.read_text().strip() if record.exists() else ''
    new = release / bundle_sha if action == 'activate' else release / mark
    if action == 'rollback' and not mark:
        check(manifest(LIVE) == previous and gateway()[0], 'no recorded active release to restore')
        print('ALREADY_ROLLED_BACK ready=true')
        return
    check(new.is_dir() and (new/'expected.json').is_file(), 'prepare the selected bundle first')
    installed = read_json(new / 'expected.json')
    if action == 'activate' and mark == bundle_sha:
        verify_live(installed)
        check(gateway()[0], 'QQ gateway disconnected')
        print('ALREADY_ACTIVE ready=true')
        return
    before, after = (previous, installed) if action == 'activate' else (installed, previous)
    check(not mark or action == 'rollback', 'rollback the earlier activation before another activation')
    check(manifest(LIVE) == before, 'production plugin differs from release baseline')
    source = new / 'plugin' if action == 'activate' else release / 'previous-plugin'
    check(manifest(source) == after, 'selected source changed')
    work = Path(tempfile.mkdtemp(prefix=action+'-', dir=str(release)))
    incoming, displaced = work/'incoming', work/'displaced'
    shutil.copytree(str(source), str(incoming))
    for p in [incoming] + list(incoming.rglob('*')):
        os.chown(str(p), UID, UID)
        os.chmod(str(p), 0o700 if p.is_dir() else 0o600)
    check(manifest(incoming) == after, 'staged plugin mismatch')
    check(ROOT.stat().st_dev == LIVE.stat().st_dev == work.stat().st_dev, 'switch requires one filesystem')
    saved_profiles = profiles()
    persona = release / 'persona'
    identity = None
    expected_profiles = saved_profiles.copy()
    if persona.is_dir():
        identity = tuple((persona / n).read_bytes() for n in ('previous.md', 'next.md'))
        if action == 'rollback':
            identity = identity[::-1]
        check(saved_profiles['SOUL.md'] == digest(identity[0]), 'persona baseline mismatch')
        expected_profiles['SOUL.md'] = digest(identity[1])
    check(topology() and gateway() == (True, 0), 'QQ gateway unavailable or a conversation is active')
    try:
        docker('stop','-t','30',NAME)
        os.rename(str(LIVE), str(displaced))
        os.rename(str(incoming), str(LIVE))
        if identity:
            apply_persona(*identity)
        cursor = position()
        docker('start', NAME)
        wait_ready(cursor)
        verify_live(after)
        check(profiles() == expected_profiles, 'profile or model configuration changed unexpectedly')
        tmp = work/'new-record'
        tmp.write_text((bundle_sha if action == 'activate' else '')+'\n')
        os.replace(str(tmp),str(record))
    except BaseException:
        if displaced.exists():
            if topology():
                docker('stop','-t','30',NAME)
            if identity and profiles()['SOUL.md'] == digest(identity[1]):
                apply_persona(*identity[::-1])
            if LIVE.exists():
                os.rename(str(LIVE),str(work/'failed-plugin'))
            os.rename(str(displaced), str(LIVE))
        if not topology():
            cursor = position()
            docker('start', NAME)
            wait_ready(cursor)
        verify_live(before)
        print('PREVIOUS_PLUGIN_RESTORED ready={}'.format(gateway()[0]))
        raise
    print('{} READY=true files={} permissions=ok profile_hashes=verified'.format(action.upper(),len(after)))


def main():
    os.umask(0o077)
    action, tag, bundle_sha, upload = sys.argv[1:]
    check(re.fullmatch('paimon-media-[0-9]{8}T[0-9]{6}Z',tag), 'invalid release id')
    release = ROOT/'releases'/tag
    check(release.is_dir() and release.resolve() == release, 'backup release is missing or linked')
    check(manifest(release/'previous-plugin') == read_json(release/'previous-manifest.json'), 'backup failed verification')
    check(topology(), 'container is stopped')
    with (release/'control.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action == 'status':
            connected, active = gateway()
            print('STATUS container=running qq_connected={} active_agents={} live_files={} backup_verified=true'.format(connected, active, len(manifest(LIVE))))
        elif action == 'prepare':
            check(re.fullmatch('[a-f0-9]{64}',bundle_sha), 'invalid bundle digest')
            prepare(release, bundle_sha, upload)
        elif action in ('activate', 'rollback'):
            check(action != 'activate' or re.fullmatch('[a-f0-9]{64}',bundle_sha), 'invalid activation digest')
            switch(release, action, bundle_sha)
        else:
            raise ValueError('unknown release action')


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print('Service command failed (exit {}).'.format(exc.returncode), file=sys.stderr)
        sys.exit(1)
