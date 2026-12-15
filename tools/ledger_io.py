"""初始化与采集共用的账本锁和单文件原子写入。"""
import fcntl
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

LOCK_NAME = "collector.lock"


def try_ledger_lock(path: Path):
    """非阻塞获取独占锁，关闭返回的句柄即释放。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = path.open("a+", encoding="utf-8")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            return None
        fh.seek(0)
        fh.truncate()
        since = datetime.now().astimezone().isoformat(timespec="seconds")
        fh.write(f"{os.getpid()} {since}\n")
        fh.flush()
        return fh
    except BaseException:
        fh.close()
        raise


def write_json_atomic(path: Path, payload) -> None:
    """写入方自行持锁，每次独占同目录临时文件。"""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
