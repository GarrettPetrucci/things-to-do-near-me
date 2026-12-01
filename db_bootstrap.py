"""Start/stop a workspace-only cluster using an existing PostgreSQL installation."""
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data/postgres'
ENV=ROOT/'.env.local'


def main():
    action=sys.argv[1] if len(sys.argv)>1 else 'start'
    if action not in ('start','stop','status'):raise SystemExit('Use start, stop, or status')
    binary=shutil.which('pg_ctl')
    if not binary:raise SystemExit('Existing PostgreSQL binaries unavailable. See DATABASE.md; no installation attempted.')
    bindir=Path(binary).parent
    if action!='start':
        result=subprocess.run([str(bindir/'pg_ctl.exe'),'-D',str(DATA),action]+(['-m','fast','-w'] if action=='stop' else []))
        raise SystemExit(result.returncode)
    if not ENV.exists():
        ENV.write_text('PGHOST=127.0.0.1\nPGPORT=55432\nPGDATABASE=things_to_do\nPGUSER=things_to_do\nPGPASSWORD='+secrets.token_hex(24)+'\n',encoding='utf-8')
    config=dict(line.split('=',1) for line in ENV.read_text().splitlines() if line and not line.startswith('#'))
    # Environment variables override local configuration without displaying secrets.
    config={k:os.environ.get(k,v) for k,v in config.items()};env={**os.environ,**config}
    if config.get('PGHOST')!='127.0.0.1':raise SystemExit('Bootstrap is for a loopback workspace cluster only')
    DATA.parent.mkdir(exist_ok=True)
    if not (DATA/'PG_VERSION').exists():
        password=ROOT/'data/.postgres-init-password'
        try:
            password.write_text(config['PGPASSWORD'],encoding='utf-8')
            subprocess.run([str(bindir/'initdb.exe'),'-D',str(DATA),'-U',config['PGUSER'],
                '--pwfile='+str(password),'--auth-host=scram-sha-256','--auth-local=scram-sha-256',
                '--encoding=UTF8','--locale=C'],env=env,check=True)
        finally:password.unlink(missing_ok=True)
    status=subprocess.run([binary,'-D',str(DATA),'status'],capture_output=True)
    if status.returncode!=0:
        subprocess.run([binary,'-D',str(DATA),'-l',str(ROOT/'data/postgres-server.log'),
                        '-o',f"-h 127.0.0.1 -p {int(config['PGPORT'])}",'-w','start'],env=env,check=True)
    check=subprocess.run([str(bindir/'psql.exe'),'-d','postgres','-tAc',
        "SELECT 1 FROM pg_database WHERE datname='things_to_do'"],env=env,capture_output=True,text=True,check=True)
    if check.stdout.strip()!='1':
        subprocess.run([str(bindir/'createdb.exe'),'things_to_do'],env=env,check=True)
    print('Workspace PostgreSQL ready on loopback port '+config['PGPORT']+'. Credentials are in ignored .env.local.')


if __name__=='__main__':main()
