import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading


def main():
    os.umask(0o077)
    resources = Path(__file__).resolve().parent
    source = resources / 'runtime'
    sys.path.insert(0, str(source / 'tools'))
    import start_macos
    existing = start_macos.probe()
    if existing:
        start_macos.show(existing, True)
        return
    base = Path.home() / 'Library/Application Support/tokenbook/desktop'
    base.mkdir(parents=True, exist_ok=True)
    runtime = base / (resources / 'release').read_text().strip()
    if not runtime.exists():
        with tempfile.TemporaryDirectory(dir=base) as temp:
            staged = Path(temp) / 'runtime'
            shutil.copytree(source, staged)
            staged.rename(runtime)
    os.chdir(runtime)
    sys.path[0] = str(runtime)
    os.environ.update(TOKENBOOK_READ_ONLY='1', MM_AUTO_RELOAD='0')
    import server

    def open_panel():
        try:
            start_macos.show(start_macos.wait_ready(), True)
        except Exception as error:
            print(error, file=sys.stderr, flush=True)
            os._exit(1)

    threading.Thread(target=open_panel, daemon=True).start()
    server.main()


if __name__ == '__main__':
    main()
