# -*- coding: utf-8 -*-
"""
服务端通过诊断工具 v2（一次性、精准、限量请求）

目标：定位"进度已满但 isPassed=false"的脏数据视频，找到能让服务端打勾的提交组合。
v2 相比 v1 补的缺口：
  * 测 playingTime 超过当前记录（向前递增）—— v1 只测了 <= duration，等于倒退
  * 测 view=pc 接口（改动前成功案例用的就是 pc）
  * 测重置：提交低值后回读卡片 playTime，判断服务端记录能否被拉回（关键）
  * 命中 PASS 立即停止；命中风控立即停止

用法：
    python -X utf8 scripts/诊断_服务端通过.py
    --video 《多层次存储器(4)》 --max 14

安全：只针对 1 个视频、1 门课；每请求间隔 >=2s；PASS/风控即停。
"""
import io
import os
import sys
import time
import types
import argparse
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "超星刷课脚本.py")

PC_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36 Edg/139.0.0.0")


def load_module():
    src = io.open(TARGET, encoding="utf-8").read()
    mod = types.ModuleType("xxt")
    mod.__dict__["__name__"] = "xxt"
    mod.__dict__["__file__"] = TARGET
    sys.argv = ["xxt"]
    exec(compile(src, TARGET, "exec"), mod.__dict__)
    return mod


def submit(m, client, p, playing_time, isdrag=0, view="json"):
    """可指定 view 的提交（json=PE 手机端 / pc=PC 端），返回 (passed, text)。"""
    duration = p["duration"]
    clip = "0_%d" % duration
    raw = "[%s][%s][%s][%s][%d][d_yHJ!$pdA~5][%d][%s]" % (
        p["classid"], p["userid"], p["jobid"], p["objectid"],
        playing_time * 1000, duration * 1000, clip)
    enc = hashlib.md5(raw.encode()).hexdigest()
    rt = p.get("rt") or "0.90"
    try:
        rt = "%.2f" % float(rt)
    except (TypeError, ValueError):
        rt = "0.90"
    params = {
        "clazzId": p["classid"], "playingTime": str(playing_time),
        "duration": str(duration), "clipTime": clip, "objectId": p["objectid"],
        "otherInfo": p["otherinfo"], "courseId": p["courseid"],
        "jobid": p["jobid"], "userid": p["userid"], "isdrag": str(isdrag),
        "view": view, "enc": enc, "rt": rt,
        "videoFaceCaptureEnc": p.get("video_face_enc") or "",
        "dtype": "Video", "_t": str(int(time.time() * 1000)),
        "attDuration": str(duration),
        "attDurationEnc": p.get("att_duration_enc") or "",
    }
    url = "https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/%s/%s" % (
        p["cpi"], p["dtoken"])
    if view == "pc":
        headers = {"User-Agent": PC_UA, "Accept": "*/*",
                   "Host": "mooc1.chaoxing.com", "Connection": "keep-alive",
                   "Content-Type": "application/json",
                   "Sec-Ch-Ua-Platform": "Windows",
                   "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                   "Sec-Fetch-Dest": "empty"}
    else:
        headers = {"User-Agent": m.MOBILE_UA, "Accept": "*/*",
                   "Host": "mooc1.chaoxing.com", "Connection": "keep-alive",
                   "Content-Type": "application/json",
                   "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                   "Sec-Fetch-Dest": "empty", "Pragam": "no-cache"}
    for k, v in client._PLAYER_COOKIES.items():
        client.s.cookies.set(k, v)
    r = client._get(url, params=params, headers=headers, retry=1, raise_on_error=False)
    text = r.text or ""
    passed = False
    try:
        passed = bool(r.json().get("isPassed"))
    except Exception:
        passed = '"isPassed":true' in text.replace(" ", "").lower()
    return passed, text


def read_card_playtime(m, client, course, node, objectid):
    """回读卡片，返回该 objectid 当前的 playTime(s) 和 isPassed。"""
    card = client.card(course, node["id"])
    for att in (card or {}).get("attachments") or []:
        prop = att.get("property") or {}
        if str(prop.get("objectid") or "") == objectid:
            pt = int(float(att.get("playTime") or 0) / 1000)
            return pt, m.as_bool(att.get("isPassed"))
    return None, None


def main():
    ap = argparse.ArgumentParser(description="服务端通过诊断 v2")
    ap.add_argument("--video", default="", help="目标视频名关键词")
    ap.add_argument("--max", type=int, default=14, help="最多探测请求数")
    args = ap.parse_args()

    mod = load_module()
    m = mod
    m.requests.packages.urllib3.disable_warnings()
    m._enable_color()
    m.open_log()

    import yaml
    cfg_path = os.path.join(os.path.dirname(HERE), "config.yaml")
    cfg = yaml.safe_load(io.open(cfg_path, encoding="utf-8"))
    user = next((u for u in (cfg.get("users") or [])
                 if str(u.get("accountType", "")).upper() == "XUEXITONG"), None)
    if not user:
        print("没有 XUEXITONG 账号")
        return

    client = m.XXTClient(user.get("account"), user.get("password"))
    client.login()
    courses = client.courses()
    custom = user.get("coursesCustom") or {}
    includes = custom.get("includeCourses") or []
    course = next((c for c in courses if any(x and x in c["name"] for x in includes)),
                  courses[0] if courses else None)
    if not course:
        print("没有课程")
        return
    m.log("诊断课程：%s" % course["name"], "purple")

    nodes = client.chapters(course)
    m.log("知识点 %d 个，扫描脏数据视频…" % len(nodes), "yellow")

    target = None
    for i, node in enumerate(nodes):
        if node.get("jobcount", 0) <= 0:
            continue
        card = client.card(course, node["id"])
        if not card:
            continue
        defaults = card.get("defaults") or {}
        for att in (card.get("attachments") or []):
            if att.get("type") != "video" or not att.get("job"):
                continue
            if m.as_bool(att.get("isPassed")):
                continue
            prop = att.get("property") or {}
            name = prop.get("name") or node["name"]
            if args.video and args.video not in name:
                continue
            dtoken, duration = client.video_status(str(prop.get("objectid") or ""))
            if not duration:
                continue
            playtime = int(float(att.get("playTime") or 0) / 1000)
            if playtime >= duration:
                target = (node, att, defaults, name, playtime, duration, dtoken)
                break
        if target:
            break
        if (i + 1) % 15 == 0:
            m.log("  已扫描 %d/%d 节点" % (i + 1, len(nodes)), "gray")

    if not target:
        m.log("未找到 playTime>=duration 且未通过的视频", "yellow")
        return

    node, att, defaults, name, playtime, duration, dtoken = target
    prop = att.get("property") or {}
    objectid = str(prop.get("objectid") or "")
    p = {
        "classid": course["clazzkey"], "jobid": str(prop.get("jobid") or ""),
        "objectid": objectid, "otherinfo": str(att.get("otherInfo") or "").split("&")[0],
        "duration": duration, "dtoken": dtoken, "cpi": str(course["cpi"]),
        "courseid": course["courseid"],
        "userid": str(defaults.get("userid") or client.userid),
        "rt": str(prop.get("rt") or att.get("rt") or "0.9"),
        "video_face_enc": str(att.get("videoFaceCaptureEnc") or ""),
        "att_duration_enc": str(att.get("attDurationEnc") or ""),
    }
    m.log("=" * 62, "cyan")
    m.log("命中：%s" % name, "yellow")
    m.log("  playTime=%ss  duration=%ss  otherInfo=%s" %
          (playtime, duration, p["otherinfo"][:80]), "yellow")
    m.log("=" * 62, "cyan")

    # 探测计划（按"最可能有效"排序）
    plan = [
        # ① view=pc（改动前成功案例的接口）
        ("pc  isdrag=0 pt=duration      ", lambda: submit(m, client, p, duration, 0, "pc")),
        ("pc  isdrag=0 pt=playTime+1    ", lambda: submit(m, client, p, playtime + 1, 0, "pc")),
        # ② 向前递增（超过当前记录），json 接口
        ("json isdrag=0 pt=playTime+1   ", lambda: submit(m, client, p, playtime + 1, 0, "json")),
        ("json isdrag=0 pt=playTime+5   ", lambda: submit(m, client, p, playtime + 5, 0, "json")),
        ("json isdrag=4 pt=playTime+1   ", lambda: submit(m, client, p, playtime + 1, 4, "json")),
        ("json isdrag=3 pt=playTime+1   ", lambda: submit(m, client, p, playtime + 1, 3, "json")),
        # ③ 重置尝试：提交 0 / 很小值，随后回读卡片看 playTime 是否被拉回
        ("json isdrag=3 pt=0  (重置尝试) ", lambda: submit(m, client, p, 0, 3, "json")),
        ("json isdrag=0 pt=0  (重置尝试) ", lambda: submit(m, client, p, 0, 0, "json")),
    ]
    plan = plan[:args.max]

    results = []
    reset_probe = None
    for idx, (label, fn) in enumerate(plan, 1):
        if idx > 1:
            time.sleep(2.0)
        try:
            passed, text = fn()
        except Exception as e:
            m.log("组合%d %s → 异常 %s" % (idx, label, e), "red")
            results.append((label, "ERR", str(e)[:80]))
            continue
        short = m.brief_text(text, 100)
        risk = m.is_risk_control(text)
        flag = "PASS" if passed else ("RISK" if risk else "false")
        m.log("组合%d %s → %-4s | %s" % (idx, label, flag, short),
              "green" if passed else ("red" if risk else "gray"))
        results.append((label, flag, short))
        if passed:
            m.log("★ 通过！%s" % label, "green")
            break
        if risk:
            m.log("命中风控，停止", "red")
            break
        # 重置探测后回读
        if "重置尝试" in label:
            time.sleep(1.5)
            newpt, nowpass = read_card_playtime(m, client, course, node, objectid)
            if newpt is not None:
                reset_probe = (label, playtime, newpt, nowpass)
                m.log("  ↳ 回读卡片：playTime %ss → %ss（isPassed=%s）"
                      % (playtime, newpt, nowpass),
                      "green" if newpt < playtime else "gray")

    m.log("=" * 62, "cyan")
    m.log("结论：", "purple")
    for label, flag, short in results:
        m.log("  %s → %-4s %s" % (label, flag, short[:60]), "gray")
    if reset_probe:
        _, old, new, _ = reset_probe
        if new < old - 5:
            m.log("★ 服务端记录可被拉回（%ss→%ss）：具备重置可能！" % (old, new), "green")
        else:
            m.log("服务端记录未被拉回（仍 %ss）：进度锁死不可重置。" % new, "yellow")
    if not any(r[1] == "PASS" for r in results):
        m.log("本批组合均未通过。", "yellow")
    m.log("探测结束（%d 个请求）" % len(results), "cyan")


if __name__ == "__main__":
    main()
