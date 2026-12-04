# -*- coding: utf-8 -*-
"""统一调度器：读 config.yaml，按 accountType 分派到各平台模块。
除英华外所有平台统一由此驱动（英华仍走 start.bat）。
"""
import os
import sys
import time
import shutil
import subprocess

import yaml

# 兼容直接运行（python runner.py）与作为包导入（-m platforms.runner）
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from platforms.common import log, load_config, Session
    from platforms.welearn import WeLearn
    from platforms.enaea import Enaea
    from platforms.ketangx import Ketangx
    from platforms.hqkj import Hqkj
    from platforms.cqie import Cqie
    from platforms.ttcdw import Ttcdw
    from platforms.qsxt import Qsxt
    from platforms.icve import Icve
    from platforms.misc import Weiban, Cela, ZhiHuiShu, Canghui
    from platforms.gongxue import Gongxue
    from platforms.mooc import Mooc
else:
    from .common import log, load_config, Session
    from .welearn import WeLearn
    from .enaea import Enaea
    from .ketangx import Ketangx
    from .hqkj import Hqkj
    from .cqie import Cqie
    from .ttcdw import Ttcdw
    from .qsxt import Qsxt
    from .icve import Icve
    from .misc import Weiban, Cela, ZhiHuiShu, Canghui
    from .gongxue import Gongxue
    from .mooc import Mooc

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 项目根
EXE = os.path.join(HERE, "main.exe")
RUNTIME = os.path.join(HERE, "runtime", "exe_fallback")


# accountType -> 平台类
REGISTRY = {
    "WELEARN": WeLearn,
    "ENAAE": Enaea,
    "ENAAE ": Enaea,
    "KETANGX": Ketangx,
    "HQKJ": Hqkj,
    "ZXCPKS": Hqkj,
    "CQIE": Cqie,
    "TTCDW": Ttcdw,
    "QSXT": Qsxt,
    "ICVE": Icve,
    "WEIBAN": Weiban,
    "CELA": Cela,
    "MOOC": Mooc,
    "ZHIHUISHU": ZhiHuiShu,
    "GONGXUE": Gongxue,
    "CANGHUI": Canghui,
}

# 这些平台由其它脚本处理，runner 跳过
SKIP = {"XUEXITONG", "YINGHUA"}


def build_platform(user):
    atype = str(user.get("accountType") or "").strip().upper()
    cls = REGISTRY.get(atype)
    if not cls:
        return None
    return cls(user)


def _link_file(src, dst):
    """优先硬链接（同盘瞬时完成），失败则复制。"""
    if os.path.exists(dst):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.link(src, dst)
    except Exception:
        shutil.copy2(src, dst)


def prepare_exe_runtime():
    """准备隔离运行目录：硬链接 main.exe 与 assets，避免污染项目根配置。"""
    os.makedirs(RUNTIME, exist_ok=True)
    if os.path.exists(EXE):
        _link_file(EXE, os.path.join(RUNTIME, "main.exe"))
    assets_src = os.path.join(HERE, "assets")
    if os.path.isdir(assets_src):
        for root, dirs, files in os.walk(assets_src):
            dirs[:] = [d for d in dirs if d not in ("log", "code")]
            for fn in files:
                if fn in ("dirty_videos.json",) or fn.endswith((".bak", ".tmp")):
                    continue
                src = os.path.join(root, fn)
                rel = os.path.relpath(src, HERE)
                _link_file(src, os.path.join(RUNTIME, rel))


def run_via_exe(user, config_path, list_only=False):
    """用原作者 main.exe 跑 Python 端未完整实现的平台。"""
    if list_only:
        log("原作者 main.exe 不支持 --list，跳过列课程：%s" % user.get("accountType"), "gray")
        return False
    if not os.path.exists(EXE):
        log("找不到 main.exe，无法回退：%s" % user.get("accountType"), "red")
        return False
    prepare_exe_runtime()
    cfg = load_config(config_path)
    single = dict(cfg or {})
    single["users"] = [user]
    cfg_path = os.path.join(RUNTIME, "config.yaml")
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(single, f, allow_unicode=True, sort_keys=False)
    log("Python 接口未完整，改用原作者 main.exe：%s" % user.get("accountType"), "yellow")
    try:
        rc = subprocess.call([os.path.join(RUNTIME, "main.exe")], cwd=RUNTIME)
        return rc == 0
    except Exception as e:
        log("main.exe 启动失败：%s" % e, "red")
        return False


def run_all(config_path=None, only=None, list_only=False, no_exe=False):
    cfg = load_config(config_path)
    users = cfg.get("users") or []
    results = []
    for user in users:
        atype = str(user.get("accountType") or "").strip().upper()
        account = str(user.get("account") or "").strip()
        if atype in SKIP:
            continue
        if only and atype not in only:
            continue
        cls = REGISTRY.get(atype)
        if not cls:
            log("Python 引擎未支持平台 %s，尝试原作者 main.exe" % atype, "yellow")
            ok = run_via_exe(user, config_path, list_only) if not no_exe else False
            results.append((atype, "exe" if ok else "skip"))
            continue
        if not account:
            log("跳过空账号：%s" % atype, "gray")
            continue
        if getattr(cls, "EXE_FALLBACK", False) and not no_exe:
            ok = run_via_exe(user, config_path, list_only)
            results.append((atype, "exe" if ok else "exe-fail"))
            continue
        plat = cls(user)
        log("=" * 60, "cyan")
        log("平台 %s  账号 %s" % (plat.NAME, account), "bold")
        if list_only:
            try:
                if plat.login():
                    cs = plat.courses()
                    log("课程列表（%d）：" % len(cs), "green")
                    for c in cs:
                        log("  - %s [%s]" % (c.get("name"), c.get("id")))
                else:
                    log("登录失败，无法列出课程", "red")
            except Exception as e:
                log("列课程异常：%s" % e, "red")
            results.append((atype, "list"))
            continue
        try:
            ok = plat.run()
            results.append((atype, "ok" if ok else "fail"))
        except Exception as e:
            log("运行异常：%s" % e, "red")
            results.append((atype, "error"))
    return results


def main():
    args = sys.argv[1:]
    only = None
    list_only = False
    no_exe = False
    config = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--list":
            list_only = True
        elif a == "--only" and i + 1 < len(args):
            only = set(args[i + 1].split(","))
            i += 1
        elif a == "--config" and i + 1 < len(args):
            config = args[i + 1]
            i += 1
        elif a == "--no-exe":
            no_exe = True
        i += 1
    log("多平台刷课引擎启动（英华请用 start.bat）", "cyan")
    run_all(config_path=config, only=only, list_only=list_only, no_exe=no_exe)
    log("引擎结束", "cyan")


if __name__ == "__main__":
    main()
