"""Foreground Windows runners; services bind to loopback only."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'.vendor'))


def main():
    mode=sys.argv[1] if len(sys.argv)>1 else 'backend'
    if mode in ('backend','backend-preview'):
        if mode=='backend-preview':
            # Explicit local opt-in; never enable the public integration.
            os.environ['TTDN_TICKETMASTER_ENABLED']='0'
            os.environ['TTDN_TICKETMASTER_DEV_PREVIEW']='1'
        import uvicorn
        from backend.app import app
        uvicorn.run(app,host='127.0.0.1',port=8010)
        return
    runtime=ROOT/'.tools/node-runtime.json'
    if not runtime.exists():raise SystemExit('Portable Node runtime missing; see WEB_APP.md')
    info=json.loads(runtime.read_text());bindir=ROOT/info['directory'];node=bindir/'node.exe'
    env={**os.environ,'PATH':str(bindir)+os.pathsep+os.environ.get('PATH','')}
    if mode=='install':
        cmd=[str(node),str(bindir/'node_modules/npm/bin/npm-cli.js'),'ci','--cache',str(ROOT/'.tools/npm-cache'),'--no-audit','--no-fund']
    elif mode in ('frontend','build'):
        cmd=[str(node),str(ROOT/'frontend/node_modules/vite/bin/vite.js')]
        cmd+=['build'] if mode=='build' else ['--host','127.0.0.1','--port','5173','--strictPort']
    else:raise SystemExit('Use backend, backend-preview, frontend, build, or install')
    raise SystemExit(subprocess.call(cmd,cwd=ROOT/'frontend',env=env))


if __name__=='__main__':main()
