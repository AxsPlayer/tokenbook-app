"""在临时用户目录和随机回环端口验证打包资源，不打开浏览器。"""
import http.client
import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BOOT = '''
import http.client, os, pathlib, sys
root = pathlib.Path(os.environ['TEST_RESOURCES'])
sys.path[:0] = [str(root), str(root / 'runtime/tools')]
import start_macos, desktop
port = int(sys.argv[1])
sys.argv = ['server.py', '--port', str(port)]
orig = http.client.HTTPConnection
http.client.HTTPConnection = lambda host, ignored, **kw: orig('127.0.0.1', port, **kw)
start_macos.show = lambda meta, _: pathlib.Path.home().joinpath('ready').write_text('ok')
start_macos.service_info = lambda label: {'state':'absent'}
desktop.main()
'''


def smoke(app):
    contents = app / 'Contents'
    python = contents / 'MacOS/python3'
    tmp = tempfile.mkdtemp(prefix='.smoke-', dir=app.parent)
    home = Path(tmp)
    env = dict(HOME=tmp, TMPDIR=tmp, PATH='/usr/bin:/bin', LANG='en_US.UTF-8',
               TEST_RESOURCES=str(contents / 'Resources'), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
               MM_OPS_SENTINEL='0', MM_SCHEDULE_MONITOR='0')
    if python.exists():
        env['PYTHONHOME'] = env['TEST_RESOURCES']
    else:
        python = Path(subprocess.check_output([contents / 'MacOS/Tokenbook', '--check-python'], text=True).strip())
        print('已验证本机解释器', python)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    cmd = [python, '-B', '-s', '-S', '-u', '-c', BOOT, str(port)]
    child = subprocess.Popen(cmd, env=env, cwd=tmp)
    try:
        deadline = time.monotonic() + 18
        while not (home / 'ready').exists():
            if child.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError('隔离启动失败')
            time.sleep(.1)
        for path in ['/', '/api/meta']:
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            conn.request('GET', path)
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            assert resp.status == 200 and body
            if path == '/api/meta':
                assert json.loads(body)['data_source']['external'] is False
        subprocess.run(cmd, env=env, cwd=tmp, timeout=8, check=True)
        assert child.poll() is None and not (home / 'Library/LaunchAgents').exists()
        runtime, = (home / 'Library/Application Support/tokenbook/desktop').iterdir()
        (runtime / 'scratch').mkdir(exist_ok=True)
        (runtime / 'scratch/check').write_text('ok')
        code = "import sys,subprocess,ssl,sqlite3;subprocess.run([sys.executable,'tools/local_usage.py'],check=True)"
        subprocess.run([python, '-c', code], cwd=runtime, env=env, check=True, timeout=10)
        print('已通过隔离启动、首页、示例账本、进程复用、scratch 及子脚本测试')
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
    subprocess.run(['codesign', '--verify', '--deep', '--strict', app], check=True)


if __name__ == '__main__':
    smoke(Path(sys.argv[1]).resolve())
