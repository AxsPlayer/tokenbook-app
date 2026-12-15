# -*- coding: utf-8 -*-
"""统一解析数据目录，以及所有「只属于这台机器」的文件放在哪。

代码目录里不留任何真实数据与账号信息：

- 账本、采集清单（accounts.json）、自学习规则 → 数据目录
- 本机配置（data_dir 指针、显示名、头像字）→ ~/.config/tokenbook/config.json
- API Key、月费、领取记录 → ~/.config/tokenbook/
- 仓库 data/ 只放标明为示例的样例账本

数据目录解析优先级：

1. 显式参数（`--data-dir`）
2. 环境变量 `MODEL_DATA_DIR`
3. `~/.config/tokenbook/config.json` 的 `data_dir`
4. 旧位置的 `data.local.json`（仅回退读取，首次启动会迁移）
5. 仓库内 `data/`（示例账本，用于首次运行、测试与 CI）

第 5 项会在运行时被标记为 `source="repo"`，界面显示「示例账本」，不能当作真实余额。
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import socket
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 新位置：用户级配置目录，跟产品名一致。
CONFIG_DIR = Path.home() / ".config" / "tokenbook"
CONFIG_FILE = "config.json"
# macOS 登录项默认无法读取「文稿」。只改变新账本的建议值，已有路径仍以配置为准。
SUGGESTED_DATA_DIR = Path.home() / "tokenbook-ledger"
# 账本目录里的归属标记：这个库是谁建的。跟 config.json 各存一份——
# 配置丢了（换机器、重装）还能从目录本身认出主人，而不是把人家的库当成自己的。
LEDGER_MARKER = ".tokenbook.json"
# 旧位置：只读回退，迁移后删除。
LEGACY_CONFIG_DIR = Path.home() / ".config" / "model-management"
LOCAL_CONFIG = ROOT / "data.local.json"
LEGACY_ACCOUNTS = ROOT / "tools" / "collector" / "accounts.json"
# 这些是「本机配置」，迁移时整份搬走。
CONFIG_FILES = ("api-keys.env", "monthly-costs.json", "claims.json", "skill-tests.json")


def config_dir() -> Path:
    """配置目录。测试用 TOKENBOOK_CONFIG_DIR 指到临时目录，避免碰真实用户目录。"""
    override = os.environ.get("TOKENBOOK_CONFIG_DIR")
    return Path(override).expanduser() if override else CONFIG_DIR


def config_file(name: str = CONFIG_FILE) -> Path:
    return config_dir() / name


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def _private_copy(src: Path, dst: Path) -> None:
    """复制配置并收紧权限：里面可能有 Key，别留 644。"""
    _private_dir(dst.parent)
    shutil.copy2(src, dst)
    try:
        dst.chmod(0o600)
    except OSError:
        pass


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def accounts_path(explicit: str | Path | None = None) -> Path:
    """采集账户清单的写入位置：跟账本一起放数据目录。"""
    return resolve_data_dir(explicit) / "accounts.json"


def read_accounts_path() -> Path | None:
    """读账户清单：新位置优先，其次旧位置（仓库 tools/collector/），都没有返回 None。"""
    for path in (accounts_path(), LEGACY_ACCOUNTS):
        if path.is_file():
            return path
    return None


# ------------------------------------------------------------------ 归属
# 「这是谁的库」不靠路径猜，靠建库时写下的标记。一个人一台机器只有一个 ~/Documents，
# 但库可能被拷到移动硬盘、被同事发过来、被两套配置指到同一处——
# 没有标记的话，读别人的余额和读自己的余额，在界面上长得一模一样。
def identity(display_name: str | None = None) -> dict:
    """本机账号身份。取不到用户名也不致命，退成 user/主机名。

    先问 uid 对应的账户名，再看环境变量：sudo 或某些守护进程会把 USER 留成 root，
    按环境变量写归属会把「这是谁的库」记错人。
    """
    user = ""
    try:
        import pwd  # Unix；Windows 上没有，走下面的兜底

        user = pwd.getpwuid(os.getuid()).pw_name
    except Exception:  # noqa: BLE001 - ImportError / KeyError / 无 uid 的平台
        user = ""
    if not user:
        try:
            user = getpass.getuser()
        except Exception:  # noqa: BLE001 - 某些容器里没有 passwd 项
            user = os.environ.get("USER") or os.environ.get("LOGNAME") or "user"
    try:
        host = socket.gethostname()
    except OSError:
        host = "unknown"
    who = {"user": str(user), "host": str(host)}
    if display_name:
        who["name"] = str(display_name)
    return who


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def pretty_path(path: str | Path) -> str:
    """把主目录缩成 ~：界面上 /Users/xxx/Documents/... 太长，一眼看不出是哪儿。"""
    try:
        p = Path(path).expanduser()
        home = Path.home()
        if p == home:
            return "~"
        if home in p.parents:
            return "~/" + str(p.relative_to(home))
        return str(p)
    except (OSError, ValueError):
        return str(path)


def read_marker(data_dir: str | Path | None = None) -> dict:
    """读账本目录里的归属标记；没有或坏了都返回 {}。"""
    path = (Path(data_dir) if data_dir else resolve_data_dir()) / LEDGER_MARKER
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_marker(data_dir: str | Path, display_name: str | None = None,
                 created_at: str | None = ...) -> dict:
    """建库时写一次归属标记；已有标记就只补缺的字段，绝不改写 owner。

    改写 owner 等于把别人的库认领成自己的——真要接管，得先把这个文件删掉，
    那一步是显式的，不该由一次「保存」顺手做掉。

    `created_at=None` 表示「库早就有了，这次只是补登记」：那就只写 registered_at，
    不假装知道它哪天建的。
    """
    target = Path(data_dir)
    current = read_marker(target)
    if current.get("owner"):
        marker = current
        marker.setdefault("schema", "tokenbook-ledger/v1")
    else:
        marker = {"schema": "tokenbook-ledger/v1"}
        if created_at is None:
            marker["registered_at"] = now_iso()
        else:
            marker["created_at"] = now_iso() if created_at is ... else str(created_at)
        marker["owner"] = identity(display_name)
    if display_name:
        marker.setdefault("owner", {}).setdefault("name", str(display_name))
    try:
        target.mkdir(parents=True, exist_ok=True)
        path = target / LEDGER_MARKER
        path.write_text(json.dumps(marker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return marker
    return marker


def update_owner_name(data_dir: str | Path, display_name: str | None) -> bool:
    """改称呼时同步账本里的归属名；只改「同一个系统账号」的库。

    和 write_marker 的分工：那里负责「第一次认领」，这里负责「改称呼」。
    判断依据是 owner.user —— 换个人打开同一份库（user 不同），名字不该被后
    来的人覆盖成他自己的，那等于无声认领。返回是否真的改了。
    """
    name = str(display_name or "").strip()
    if not name:
        return False
    target = Path(data_dir)
    marker = read_marker(target)
    owner = marker.get("owner") if isinstance(marker.get("owner"), dict) else None
    if not owner:
        return False
    mine = identity().get("user")
    if owner.get("user") != mine:
        return False
    if owner.get("name") == name:
        return False
    owner["name"] = name
    marker["owner"] = owner
    try:
        (target / LEDGER_MARKER).write_text(
            json.dumps(marker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        return False
    return True


def migrate() -> list[str]:
    """把散落在代码目录里的本机数据搬到用户级位置；幂等，搬完删旧文件。

    旧文件不删就会变成第二个真相源：改了一处、另一处还是老值，排查时最难看见。
    搬之前先比字节，确认新文件完整才删。
    """
    if os.environ.get("TOKENBOOK_CONFIG_DIR") or os.environ.get("TOKENBOOK_NO_MIGRATE"):
        return []  # 显式指定配置目录（多为测试）时不碰真实用户目录

    moved: list[str] = []
    new_dir = config_dir()

    # 1) 旧的仓库根 data.local.json → ~/.config/tokenbook/config.json
    target = config_file()
    if not target.exists() and LOCAL_CONFIG.is_file():
        try:
            _private_copy(LOCAL_CONFIG, target)
            if _same_bytes(LOCAL_CONFIG, target):
                LOCAL_CONFIG.unlink()
                moved.append(f"{LOCAL_CONFIG} → {target}")
        except OSError:
            pass

    # 2) 旧配置目录 ~/.config/model-management/* → ~/.config/tokenbook/
    if LEGACY_CONFIG_DIR.resolve() != new_dir.resolve() and LEGACY_CONFIG_DIR.is_dir():
        for name in CONFIG_FILES:
            src = LEGACY_CONFIG_DIR / name
            dst = new_dir / name
            if not src.is_file() or dst.exists():
                continue
            try:
                _private_copy(src, dst)
                if _same_bytes(src, dst):
                    src.unlink()
                    moved.append(f"{src} → {dst}")
            except OSError:
                pass
        try:
            LEGACY_CONFIG_DIR.rmdir()  # 只有空了才成功
            moved.append(f"{LEGACY_CONFIG_DIR}（目录已空，删除）")
        except OSError:
            pass

    # 3) 仓库里的 accounts.json → 数据目录/accounts.json
    target = accounts_path()
    if not target.exists() and LEGACY_ACCOUNTS.is_file():
        try:
            _private_copy(LEGACY_ACCOUNTS, target)
            if _same_bytes(LEGACY_ACCOUNTS, target):
                LEGACY_ACCOUNTS.unlink()
                moved.append(f"{LEGACY_ACCOUNTS} → {target}")
        except OSError:
            pass

    return moved


def load_local_config() -> dict:
    try:
        loaded = json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        loaded = None
    if not isinstance(loaded, dict) and not os.environ.get("TOKENBOOK_CONFIG_DIR"):
        # 还没有新配置：读旧位置，让升级后的第一次启动仍能找到账本目录。
        # 显式指定了配置目录（测试）时不回退——否则会读到真实仓库里的那份。
        try:
            loaded = json.loads(LOCAL_CONFIG.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
    return loaded if isinstance(loaded, dict) else {}


def save_local_config(updates: dict) -> dict:
    """合并写入 ~/.config/tokenbook/config.json。未知键保留。"""
    cfg = load_local_config()
    for key, value in updates.items():
        if value is None:
            cfg.pop(key, None)
        else:
            cfg[key] = value
    path = config_file()
    _private_dir(path.parent)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return cfg


def resolve_data_dir(explicit: str | Path | None = None) -> Path:
    """返回应当使用的数据目录（不保证存在）。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("MODEL_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    configured = load_local_config().get("data_dir")
    if configured:
        return Path(str(configured)).expanduser().resolve()
    return (ROOT / "data").resolve()


def learned_rules_path() -> Path:
    """自学习规则的落脚点。

    它是**运行时状态**（每次采集都会加减 hits/misses），不是配置，更不是代码：
    放在仓库里会让每次采集都弄脏工作区，也容易把运行期计数提交进版本库。
    所以跟账本一起放数据目录；仓库里那份只当首次运行的种子。
    """
    return resolve_data_dir() / "learned_rules.json"


def data_source(path: Path) -> dict:
    """描述数据目录的来源与可用性，供界面做降级显示。

    `external=True` 表示读到的是本机真实账本；`False` 表示只是仓库里的样例。
    """
    repo_data = (ROOT / "data").resolve()
    external = path != repo_data
    exists = path.is_dir()
    has_ledger = (path / "billing.json").is_file() or (path / "snapshot.json").is_file()
    marker = read_marker(path) if exists else {}
    owner = marker.get("owner") if isinstance(marker.get("owner"), dict) else {}
    me = identity()
    info = {
        "dir": str(path),
        "display_dir": pretty_path(path),
        "source": "external" if external else "repo",
        "external": external,
        "exists": exists,
        "has_ledger": has_ledger,
        "ok": exists and has_ledger,
        # 归属：空表示这个目录是手建的、没有标记，不臆测是谁的。
        "owner": owner,
        "owner_known": bool(owner),
        "owned_by_me": bool(owner) and str(owner.get("user") or "") == me["user"]
        and str(owner.get("host") or "") == me["host"],
        "created_at": marker.get("created_at"),
        "registered_at": marker.get("registered_at"),
        "suggested_dir": pretty_path(SUGGESTED_DATA_DIR),
    }
    if not exists:
        info["reason"] = "数据目录不存在：尚未配置，或数据目录未就绪"
    elif not has_ledger:
        info["reason"] = "数据目录里没有账本文件：从未采集过，或路径配错了"
    return info
