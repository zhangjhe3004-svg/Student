# -*- coding: utf-8 -*-
"""
脏数据自动修复程序
==================
用途：修复"已满进度但服务端未通过（历史秒刷遗留）"的视频。

原理（真机实测）：
  * 协议层反复提交 playingTime 无法让这类视频打勾；
  * 用浏览器把该视频**完整真实播放一遍**（静音 1 倍速，播放器自身心跳），
    服务端会把 isPassed 置为 true。短脏数据视频「操作数类型.mp4」已实测通过。

工作流：
  1. 超星刷课脚本.py 检测到脏数据时，把视频写入 assets/dirty_videos.json；
  2. 本程序读取该队列，逐个用浏览器完整播放、回读校验；
  3. 成功修复的条目会从队列移除，失败的保留供下次重试。

用法：
  python scripts/repair_dirty.py                       # 修复队列里全部
  python scripts/repair_dirty.py --course 计算机组成原理  # 只修指定课程
  python scripts/repair_dirty.py --limit 3             # 只修前 3 个
  python scripts/repair_dirty.py --headed              # 显示浏览器窗口
  python scripts/repair_dirty.py --dry-run             # 只列出队列，不播放

注意：修复耗时 = 视频真实时长之和。请勿在其它浏览器标签同时打开超星章节页。
"""
import argparse
import io
import json
import os
import sys
import time
import types

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
TARGET = os.path.join(SCRIPTS, "超星刷课脚本.py")
CONFIG = os.path.join(ROOT, "config.yaml")
DIRTY_FILE = os.path.join(ROOT, "assets", "dirty_videos.json")
LOG_DIR = os.path.join(ROOT, "assets", "log")

LOG_FH = None


def say(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    if LOG_FH:
        LOG_FH.write(line + "\n")
        LOG_FH.flush()


def load_main():
    src = io.open(TARGET, encoding="utf-8").read()
    mod = types.ModuleType("xxt")
    mod.__dict__["__name__"] = "xxt"
    mod.__dict__["__file__"] = TARGET
    old = sys.argv
    sys.argv = ["xxt"]
    try:
        exec(compile(src, TARGET, "exec"), mod.__dict__)
    finally:
        sys.argv = old
    return mod


def find_edge():
    candidates = [
        os.environ.get("EDGE_PATH"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return None


def load_dirty():
    if not os.path.exists(DIRTY_FILE):
        return []
    try:
        with io.open(DIRTY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as e:
        say("读取脏数据队列失败：%s" % e)
        return []


def save_dirty(items):
    tmp = DIRTY_FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DIRTY_FILE)


def password_for(cfg, account):
    for u in cfg.get("users") or []:
        if str(u.get("accountType", "")).upper() != "XUEXITONG":
            continue
        if str(u.get("account")) == str(account):
            return str(u.get("password") or "")
    return ""


def video_index(m, client, course, rec):
    """找到目标视频在本章节视频卡片里的序号，用于浏览器里定位对应 iframe。"""
    try:
        card = client.card(course, rec["nodeid"])
    except Exception:
        return 0
    idx = 0
    for a in (card.get("attachments") or []) if card else []:
        if a.get("type") != "video" or not a.get("job"):
            continue
        p = a.get("property") or {}
        if str(p.get("objectid") or "") == str(rec.get("objectid") or ""):
            return idx
        idx += 1
    return 0


def repair_one(m, ctx, client, rec, headed=False):
    course = {
        "name": rec.get("course") or "",
        "courseid": rec.get("courseid") or "",
        "clazzkey": rec.get("clazzid") or "",
        "cpi": rec.get("cpi") or "",
    }
    idx = video_index(m, client, course, rec)
    url = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards?clazzid=%s&courseid=%s&knowledgeid=%s" % (
        course["clazzkey"], course["courseid"], rec.get("nodeid") or "")
    say("  打开章节：%s（第 %d 个视频）" % (rec.get("node") or rec.get("name"), idx + 1))
    pg = ctx.new_page()
    ok = False
    try:
        pg.goto(url, timeout=60000, wait_until="domcontentloaded")
        pg.wait_for_timeout(4000)
        frames = [f for f in pg.frames if "modules/video" in f.url]
        if not frames:
            say("  未找到视频播放器 iframe，跳过")
            return False
        f = frames[min(idx, len(frames) - 1)]
        v = f.locator("video").first
        if v.count() == 0:
            say("  未找到 video 元素，跳过")
            return False
        duration = int(float(rec.get("duration") or 0) or 0)
        deadline = time.time() + max(duration, 60) + 240
        v.evaluate("(el)=>{el.muted=true;el.playbackRate=1;el.play()}")
        last_report = 0
        ended = False
        while time.time() < deadline:
            pg.wait_for_timeout(10000)
            try:
                st = v.evaluate("(el)=>({t:el.currentTime,d:el.duration,p:el.paused,ended:el.ended})")
            except Exception:
                continue
            if int(st.get("t") or 0) // 60 != last_report:
                last_report = int(st.get("t") or 0) // 60
                say("  播放中 %.0f/%.0fs" % (st.get("t") or 0, st.get("d") or 0))
            if st.get("ended"):
                ended = True
                say("  播放结束，等待心跳回写 15 秒")
                pg.wait_for_timeout(15000)
                break
            if st.get("p"):
                try:
                    v.evaluate("(el)=>el.play()")
                except Exception:
                    pass
        if not ended:
            say("  播放超时，未到片尾")
            return False
    finally:
        try:
            pg.close()
        except Exception:
            pass

    # 回读服务端状态
    try:
        card = client.card(course, rec["nodeid"])
        for a in (card.get("attachments") or []) if card else []:
            p = a.get("property") or {}
            if str(p.get("objectid") or "") == str(rec.get("objectid") or ""):
                passed = m.as_bool(a.get("isPassed"))
                pt = int(float(a.get("playTime") or 0) / 1000)
                say("  回读：isPassed=%s playTime=%ss" % (passed, pt))
                ok = passed
                break
    except Exception as e:
        say("  回读失败：%s" % e)
    return ok


def scan_dirty(m, cfg, account_filter="", course_filter=""):
    """扫描超星课程，把'满进度未通过'的视频写入队列。"""
    import yaml
    found = 0
    for u in cfg.get("users") or []:
        if str(u.get("accountType", "")).upper() != "XUEXITONG":
            continue
        account = str(u.get("account") or "")
        if account_filter and account != account_filter:
            continue
        say("扫描账号 %s" % account)
        try:
            client = m.XXTClient(account, str(u.get("password") or ""))
            client.login()
            courses = client.courses()
        except Exception as e:
            say("  登录/拉课程失败：%s" % e)
            continue
        for course in courses:
            if course_filter and course_filter not in str(course.get("name") or ""):
                continue
            try:
                nodes = client.chapters(course)
            except Exception:
                continue
            for node in nodes:
                if node.get("jobcount", 0) <= 0:
                    continue
                try:
                    card = client.card(course, node["id"])
                except Exception:
                    continue
                if not card:
                    continue
                for att in (card.get("attachments") or []):
                    if att.get("type") != "video" or not att.get("job"):
                        continue
                    if m.as_bool(att.get("isPassed")):
                        continue
                    prop = att.get("property") or {}
                    objectid = str(prop.get("objectid") or "")
                    if not objectid:
                        continue
                    played = int(float(att.get("playTime") or 0) / 1000)
                    try:
                        _dtoken, duration = client.video_status(objectid)
                    except Exception:
                        continue
                    if duration and played >= duration:
                        name = str(prop.get("name") or node.get("name") or "")
                        say("  发现脏数据：%s (%ss/%ss)" % (name, played, duration))
                        m.record_dirty(client, course, node, att, played, duration)
                        found += 1
    say("扫描完成，新记录/更新 %d 个脏数据视频" % found)


def main():
    global LOG_FH
    ap = argparse.ArgumentParser(description="超星脏数据视频自动修复")
    ap.add_argument("--config", default=CONFIG)
    ap.add_argument("--account", default="", help="只修指定账号")
    ap.add_argument("--course", default="", help="课程名关键字过滤")
    ap.add_argument("--name", default="", help="视频名关键字过滤")
    ap.add_argument("--limit", type=int, default=0, help="最多修复多少个（0=全部）")
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    ap.add_argument("--dry-run", action="store_true", help="只列出队列")
    ap.add_argument("--scan", action="store_true", help="先扫描课程，把脏数据写入队列")
    args = ap.parse_args()

    os.makedirs(LOG_DIR, exist_ok=True)
    LOG_FH = io.open(os.path.join(LOG_DIR, "repair-dirty-%s.txt" % time.strftime("%Y-%m-%d-%H-%M-%S")),
                    "w", encoding="utf-8")

    import yaml
    cfg = yaml.safe_load(io.open(args.config, encoding="utf-8"))
    m = load_main()
    m.requests.packages.urllib3.disable_warnings()

    if args.scan:
        scan_dirty(m, cfg, args.account, args.course)

    items = load_dirty()
    if not items:
        say("脏数据队列为空，无需修复。")
        return
    filtered = []
    for it in items:
        if args.account and str(it.get("account")) != args.account:
            continue
        if args.course and args.course not in str(it.get("course") or ""):
            continue
        if args.name and args.name not in str(it.get("name") or ""):
            continue
        filtered.append(it)
    if args.limit > 0:
        filtered = filtered[:args.limit]

    say("队列共 %d 个，本次修复 %d 个" % (len(items), len(filtered)))
    for i, it in enumerate(filtered, 1):
        say("  %d. [%s] %s / %s" % (i, it.get("account"), it.get("course"), it.get("name")))
    if args.dry_run or not filtered:
        return

    edge = find_edge()
    from playwright.sync_api import sync_playwright

    success = 0
    failed = 0
    with sync_playwright() as pw:
        kw = {"headless": not args.headed,
              "args": ["--disable-background-timer-throttling",
                       "--disable-backgrounding-occluded-windows",
                       "--disable-renderer-backgrounding",
                       "--disable-features=CalculateNativeWinOcclusion",
                       "--autoplay-policy=no-user-gesture-required"]}
        if edge:
            kw["executable_path"] = edge
            say("使用浏览器：%s" % edge)
        browser = pw.chromium.launch(**kw)
        try:
            by_account = {}
            for it in filtered:
                by_account.setdefault(str(it.get("account") or ""), []).append(it)
            for account, recs in by_account.items():
                pwd = password_for(cfg, account)
                if not pwd:
                    say("账号 %s 在配置里找不到密码，跳过" % account)
                    failed += len(recs)
                    continue
                say("登录账号 %s" % account)
                client = m.XXTClient(account, pwd)
                try:
                    client.login()
                except Exception as e:
                    say("登录失败：%s，跳过该账号" % e)
                    failed += len(recs)
                    continue
                cookies = [{"name": k, "value": v, "domain": ".chaoxing.com", "path": "/"}
                           for k, v in client.s.cookies.get_dict().items()]
                ctx = browser.new_context()
                ctx.add_cookies(cookies)
                try:
                    for rec in recs:
                        say("开始修复：%s（%ss）" % (rec.get("name"), rec.get("duration")))
                        try:
                            ok = repair_one(m, ctx, client, rec, args.headed)
                        except Exception as e:
                            say("修复异常：%s" % e)
                            ok = False
                        if ok:
                            success += 1
                            items = [x for x in items if not (
                                str(x.get("account")) == str(rec.get("account")) and
                                str(x.get("objectid")) == str(rec.get("objectid")))]
                            save_dirty(items)
                            say("✔ 已修复并从队列移除：%s" % rec.get("name"))
                        else:
                            failed += 1
                            say("✘ 未修复，保留在队列：%s" % rec.get("name"))
                        time.sleep(3)
                finally:
                    ctx.close()
        finally:
            browser.close()
    say("修复完成：成功 %d，失败 %d，队列剩余 %d" % (success, failed, len(load_dirty())))


if __name__ == "__main__":
    main()
