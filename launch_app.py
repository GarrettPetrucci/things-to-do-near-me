"""Windows launcher support; existing runners only, no ingestion or schema changes."""
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parent
URL='http://127.0.0.1:5173/'


class StartupError(RuntimeError):pass


def fetch(port,path,as_json=True):
    # Local readiness must not use system HTTP proxies.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f'http://127.0.0.1:{port}{path}',timeout=1) as r:
            content=r.read(32768).decode('utf-8')
            return json.loads(content) if as_json else content
    except Exception:return None


def listening(port):
    with socket.socket() as s:
        s.settimeout(.5)
        return s.connect_ex(('127.0.0.1',port))==0


def backend_ready(port=8010):
    health=fetch(port,'/api/health');status=fetch(port,'/api/ticketmaster/status')
    return health=={'status':'ok','catalog':'PostgreSQL'} and isinstance(status,dict) and status.get('available') is True and status.get('developer_preview') is True and status.get('public_enabled') is False


def frontend_ready():
    html=fetch(5173,'/',False)
    return bool(html and '<title>Things to Do Near Me</title>' in html and backend_ready(5173))


def start_or_reuse(name,port,mode,ready):
    if ready():
        print(f'{name}: already running; reusing.',flush=True);return False
    child=None
    if listening(port):
        print(f'{name}: port {port} is occupied; checking whether startup is in progress.',flush=True)
    else:
        print(f'{name}: starting...',flush=True)
        child=subprocess.Popen([sys.executable,str(ROOT/'run_web.py'),mode],cwd=ROOT,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        if ready():print(f'{name}: ready.',flush=True);return child is not None
        if child and child.poll() is not None:
            raise StartupError(f'{name} exited with code {child.returncode}. Run python run_web.py {mode} from this project to inspect its startup error.')
        time.sleep(.5)
    raise StartupError(f'{name} did not become ready on port {port}. An existing incompatible server may occupy that port. Close only this app\'s old server in its own terminal and try again. No process was terminated.')


def check_database():
    import event_db as d
    cfg=d.config()
    if cfg.get('PGHOST','127.0.0.1')!='127.0.0.1' or str(cfg.get('PGPORT','55432'))!='55432' or cfg.get('DATABASE_URL'):
        raise StartupError('Expected the existing workspace PostgreSQL configuration on 127.0.0.1:55432. No configuration was changed.')
    if not (ROOT/'.env.local').is_file() or not (ROOT/'data/postgres/PG_VERSION').is_file():
        raise StartupError('Existing workspace database/configuration missing. This launcher will not create a replacement database.')
    print('PostgreSQL: starting/checking existing workspace cluster...',flush=True)
    result=subprocess.run([sys.executable,str(ROOT/'db_bootstrap.py'),'start'],cwd=ROOT,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=45)
    if result.returncode:raise StartupError('PostgreSQL startup failed. Run python db_bootstrap.py start from this project to inspect the error. No other service was stopped.')
    with d.connect() as conn:
        conn.read_only=True
        server=conn.execute("SELECT current_setting('port') AS port,current_setting('data_directory') AS directory").fetchone()
        if server['port']!='55432' or Path(server['directory']).resolve()!=(ROOT/'data/postgres').resolve():raise StartupError('Database is not the expected workspace cluster.')
        applied={r['version']:r['sha256'] for r in conn.execute('SELECT version,sha256 FROM schema_migrations').fetchall()}
        if any(applied.get(p.name)!=hashlib.sha256(p.read_text(encoding='utf-8').encode()).hexdigest() for p in (ROOT/'migrations').glob('*.sql')):
            raise StartupError('Database schema needs separate attention. Launcher stopped before backend startup; no migrations were applied.')
    print('PostgreSQL: ready; existing schema verified.',flush=True)


def main():
    os.chdir(ROOT)
    # Serialize double-clicks, including readiness waits, without a persistent service.
    with open(ROOT/'output/launcher.lock','a+b') as lock:
        lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise StartupError('Another launcher is already starting the app. Wait for its result before trying again.') from None
        print('Things to Do Near Me - local developer preview',flush=True)
        print('Using existing Python; no virtual environment required.',flush=True)
        check_database()
        start_or_reuse('Backend developer preview',8010,'backend-preview',backend_ready)
        start_or_reuse('Frontend',5173,'frontend',frontend_ready)
        print('Ready. Opening '+URL,flush=True)
        os.startfile(URL)
        print('Services remain running for reuse next time. Ticketmaster public access is disabled.',flush=True)


if __name__=='__main__':
    try:main()
    except StartupError as exc:print('ERROR: '+str(exc),flush=True);sys.exit(1)
    except Exception:print('ERROR: Startup could not complete. Check Python dependencies, workspace database availability, and local ports 8010/5173. Sensitive error details were suppressed.',flush=True);sys.exit(1)
