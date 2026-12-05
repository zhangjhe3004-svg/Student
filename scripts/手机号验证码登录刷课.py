# -*- coding: utf-8 -*-
"""
学习通：手机号 + 短信验证码登录，按课程链接或数字选课刷课
=========================================================
设计目标：
  1. 不依赖 config.yaml 里保存密码；手机号由 bat 输入，验证码由短信获取。
  2. 优先走网页登录协议（/num/phonecode + /fanyaloginbycode），无需浏览器。
  3. 若超星要求点选/滑块验证，自动降级为可见 Edge 浏览器：脚本填手机号、
     点“获取验证码”，用户在窗口里完成验证，再回到控制台输入短信验证码。
  4. 登录成功后复用现有《超星刷课脚本.py》的进度条、并发、脏数据检测逻辑。
  5. 两种选课方式：课程链接/课程名；或登录后列出课程，用数字序号选择。

支持的课程链接：
  - 学生空间：https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=...&clazzid=...&cpi=...
  - 章节页：  https://mooc1.chaoxing.com/mooc-ans/knowledge/cards?clazzid=...&courseid=...&knowledgeid=...
  - 课程页：  https://mooc1.chaoxing.com/mooc-ans/course/<courseId>.html?...
  - 也可以直接输入课程名（会按名称包含匹配）

用法：
  python scripts/手机号验证码登录刷课.py --phone 手机号 --course-link 课程链接
  python scripts/手机号验证码登录刷课.py --phone 手机号 --course-link 课程链接 --code 123456
  python scripts/手机号验证码登录刷课.py --phone 手机号 --course-link 课程链接 --list
  python scripts/手机号验证码登录刷课.py --phone 手机号 --select-course
"""
import argparse
import copy
import importlib.util
import io
import json
import os
import re
import sys
import time
import urllib.parse

import requests
import yaml

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
MAIN_SCRIPT = os.path.join(SCRIPTS, "超星刷课脚本.py")
CONFIG = os.path.join(ROOT, "config.yaml")

LOGIN_URL = "https://passport2.chaoxing.com/login?newversion=true&loginType=2"
SMS_LIMIT_URL = "https://passport2.chaoxing.com/num/booleanCode"
SMS_SEND_URL = "https://passport2.chaoxing.com/num/phonecode"
SMS_LOGIN_URL = "https://passport2.chaoxing.com/fanyaloginbycode"
AES_KEY = b"u2oh6Vu^HWe4_AES"  # 与登录页 encryptByAES 的 key/iv 一致

PC_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0")


def say(msg):
    print("[手机验证码登录] " + msg, flush=True)


def load_xxt():
    """用文件路径加载主脚本（中文文件名，避免包名导入问题）。"""
    spec = importlib.util.spec_from_file_location("xxt_main", MAIN_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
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


def make_session():
    requests.packages.urllib3.disable_warnings()
    s = requests.Session()
    s.verify = False
    s.headers.update({
        "User-Agent": PC_UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": LOGIN_URL,
        "X-Requested-With": "XMLHttpRequest",
    })
    s.get(LOGIN_URL, timeout=30)
    return s


def as_json(text):
    """超星接口有时返回 JSON 字符串，有时返回带前后空白的裸文本。"""
    if isinstance(text, (dict, list)):
        return text
    raw = (text or "").strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"[\{\[].*[\}\]]", raw, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return None


def send_sms_direct(s, phone, country="86"):
    """先尝试无浏览器发送验证码。失败通常意味着需要点选/滑块验证。"""
    try:
        chk = s.post(SMS_LIMIT_URL, params={"key": phone, "type": "1"}, timeout=25)
        txt = (chk.text or "").strip()
        if "alert" in txt:
            return False, "今日验证码发送已达上限"
        j = as_json(txt)
        if isinstance(j, dict) and j.get("result") is False:
            return False, str(j.get("msg") or "发送次数受限")

        r = s.get(SMS_SEND_URL, params={
            "phone": phone,
            "code": "",
            "type": "1",
            "needcode": "false",
            "countrycode": country,
            "validate": "",
            "fid": "-1",
        }, timeout=25)
        j = as_json(r.text)
        if isinstance(j, dict) and j.get("result"):
            return True, str(j.get("msg") or "验证码已发送")
        if isinstance(j, dict):
            return False, str(j.get("msg") or "需要完成安全验证")
        return False, (r.text or "")[:120] or "发送验证码失败"
    except Exception as e:
        return False, str(e)


def uid_from_session(s):
    for k, v in s.cookies.items():
        if str(k).lower() in ("_uid", "uid"):
            return str(v)
    return ""


def login_by_code_direct(s, m, phone, code, country="86"):
    """协议登录：验证码用 AES-CBC(base64) 后，再按页面方式 URL 编码一次。"""
    encrypted = m.aes128_cbc_encrypt(code, AES_KEY)
    data = {
        "fid": "-1",
        "uname": phone,
        # 登录页先 encodeURIComponent，再由 jQuery 编码一次；requests 这里手动模拟
        "verCode": urllib.parse.quote_plus(encrypted),
        "refer": "http%3A%2F%2Fi.mooc.chaoxing.com",
        "doubleFactorLogin": "0",
        "independentNameId": "0",
        "countrycode": country,
    }
    try:
        r = s.post(SMS_LOGIN_URL, data=data, timeout=30,
                   headers={"Referer": LOGIN_URL, "X-Requested-With": "XMLHttpRequest"})
        j = as_json(r.text)
        if isinstance(j, dict) and j.get("status"):
            return True, uid_from_session(s), ""
        if isinstance(j, dict):
            return False, "", str(j.get("msg") or j.get("message") or "验证码错误或已过期")
        return False, "", (r.text or "")[:120] or "登录失败"
    except Exception as e:
        return False, "", str(e)


def client_from_session(m, s, phone, uid):
    """把登录态交给主脚本客户端，并恢复刷课接口需要的手机端请求头。"""
    s.headers.pop("X-Requested-With", None)
    s.headers["Referer"] = "https://mooc1.chaoxing.com/"
    s.headers.update({"User-Agent": m.MOBILE_UA})
    client = m.XXTClient(phone, "")
    client.s = s
    client.userid = uid
    return client


def browser_login(phone, code, country="86"):
    """需要点选/滑块验证时，用可见 Edge 完成发送验证码与登录。"""
    from playwright.sync_api import sync_playwright

    edge = find_edge()
    if not edge:
        raise RuntimeError("未找到 Edge/Chrome，无法进行浏览器辅助验证")

    sent = {"ok": False, "msg": ""}
    logged = {"ok": False, "msg": ""}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, executable_path=edge)
        ctx = browser.new_context(ignore_https_errors=True)
        pg = ctx.new_page()

        def on_send(resp):
            if "/num/phonecode" in resp.url:
                try:
                    j = resp.json()
                    sent["ok"] = bool(j.get("result"))
                    sent["msg"] = str(j.get("msg") or "")
                except Exception:
                    pass

        def on_login(resp):
            if "/fanyaloginbycode" in resp.url:
                try:
                    j = resp.json()
                    logged["ok"] = bool(j.get("status"))
                    logged["msg"] = str(j.get("msg") or "")
                except Exception:
                    pass

        pg.on("response", on_send)
        pg.on("response", on_login)

        try:
            pg.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_selector("#phone", timeout=30000)
            pg.fill("#phone", phone)
            pg.click("#sendCodeBtn")
            say("已点击“获取验证码”。如果弹出安全验证，请在浏览器窗口里完成。")

            deadline = time.time() + 180
            while time.time() < deadline:
                if sent["ok"]:
                    break
                try:
                    validate = pg.input_value("#validate")
                    countdown = pg.locator("#showcountdown").is_visible()
                    err = pg.locator("#err-txt").inner_text().strip()
                except Exception:
                    validate, countdown, err = "", False, ""
                if validate or countdown:
                    break
                if err and ("失败" in err or "上限" in err or "错误" in err):
                    raise RuntimeError(err)
                pg.wait_for_timeout(1000)
            else:
                raise RuntimeError("等待验证码发送超时，请检查浏览器中的安全验证")

            if not code:
                code = input("请输入手机收到的 6 位验证码：").strip()
            if not re.match(r"^\d{6}$", code):
                raise RuntimeError("验证码必须是 6 位数字")

            pg.fill("#vercode", code)
            pg.click("#loginBtn")
            say("已提交验证码，等待登录完成……")

            uid = ""
            deadline = time.time() + 120
            while time.time() < deadline:
                for c in ctx.cookies():
                    if str(c.get("name", "")).lower() in ("_uid", "uid") and c.get("value"):
                        uid = str(c["value"])
                        break
                if uid or logged["ok"]:
                    if not uid:
                        # 登录响应先到、Cookie 稍后写入，给浏览器一点时间同步
                        pg.wait_for_timeout(1500)
                        for c in ctx.cookies():
                            if str(c.get("name", "")).lower() in ("_uid", "uid") and c.get("value"):
                                uid = str(c["value"])
                                break
                    break
                if logged["msg"] and ("错误" in logged["msg"] or "失败" in logged["msg"]):
                    raise RuntimeError(logged["msg"])
                try:
                    if pg.locator("#err-txt").inner_text().strip():
                        err = pg.locator("#err-txt").inner_text().strip()
                        if "错误" in err or "失败" in err or "过期" in err:
                            raise RuntimeError(err)
                except RuntimeError:
                    raise
                except Exception:
                    pass
                pg.wait_for_timeout(1000)
            else:
                raise RuntimeError("登录等待超时；若出现双因子验证，请在浏览器中完成后重试")

            # 把浏览器登录态完整搬回 requests.Session，后续继续用协议刷课
            s = make_session()
            for c in ctx.cookies():
                try:
                    s.cookies.set(c.get("name", ""), c.get("value", ""),
                                  domain=c.get("domain") or ".chaoxing.com",
                                  path=c.get("path") or "/")
                except Exception:
                    pass
            if not uid:
                uid = uid_from_session(s)
            return s, uid
        finally:
            browser.close()


def parse_course_link(raw):
    """从课程链接解析 courseId/clazzid/cpi/章节 ID；解析不到时按课程名处理。"""
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return {}
    url = text if "://" in text else "https://" + text.lstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
    except Exception:
        return {"name": text, "raw": text}

    pairs = []
    for src in (parts.query, parts.fragment):
        if src:
            pairs.extend(urllib.parse.parse_qsl(src, keep_blank_values=True))
    q = {}
    for k, v in pairs:
        q[k.lower()] = v

    def first(*names):
        for n in names:
            val = q.get(n)
            if val:
                return val
        return ""

    courseid = first("courseid", "course_id", "cid")
    clazzid = first("clazzid", "clazz_id", "classid", "class_id")
    cpi = first("cpi", "personid", "person_id")
    nodeid = first("knowledgeid", "knowledge_id", "chapterid", "chapter_id", "nodeid")

    if not courseid:
        m = re.search(r"/course/(\d+)\.html", parts.path or "")
        if m:
            courseid = m.group(1)

    result = {
        "courseid": courseid,
        "clazzid": clazzid,
        "cpi": cpi,
        "nodeid": nodeid,
        "raw": text,
    }
    if not courseid and not clazzid:
        result["name"] = text
    return result


def parse_selection(text, total):
    """解析课程序号输入：1 / 1,3,5 / 2-4 / all；返回 1..total 的序号列表。"""
    raw = (text or "").strip().lower()
    if not raw:
        return []
    if raw in ("all", "a", "*"):
        return list(range(1, total + 1))

    picked = []
    seen = set()
    for part in re.split(r"[,，\s]+", raw):
        if not part:
            continue
        m = re.match(r"^(\d+)\s*[-~]\s*(\d+)$", part)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            if start > end:
                start, end = end, start
            nums = range(start, end + 1)
        elif part.isdigit():
            nums = [int(part)]
        else:
            raise ValueError("无法识别的序号：%s" % part)
        for n in nums:
            if n < 1 or n > total:
                raise ValueError("序号 %d 超出范围（1-%d）" % (n, total))
            if n not in seen:
                seen.add(n)
                picked.append(n)
    return sorted(picked)


def load_config(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception as e:
        say("读取配置失败（将使用默认值）：%s" % e)
        return {}


def build_user(cfg, phone, course_info, args):
    users = cfg.get("users") or []
    base = None
    for u in users:
        if str(u.get("accountType", "")).upper() != "XUEXITONG":
            continue
        if str(u.get("account") or "") == str(phone) or not phone:
            base = u
            break
    user = copy.deepcopy(base) if base else {}
    user["accountType"] = "XUEXITONG"
    user["account"] = phone
    user["password"] = ""  # 验证码登录不需要密码，避免明文保存

    custom = user.get("coursesCustom") or {}
    custom["includeCourses"] = []
    custom["excludeCourses"] = []
    if course_info.get("name"):
        custom["includeCourses"] = [course_info["name"]]
    if args.study_time:
        custom["studyTime"] = args.study_time
    if args.speed is not None:
        custom["speed"] = args.speed
        custom["videoSpeed"] = args.speed
    if args.fast is not None:
        custom["fast"] = 1 if args.fast else 0
    if args.cxnode is not None:
        custom["cxNode"] = args.cxnode
    user["coursesCustom"] = custom
    return user


def main():
    ap = argparse.ArgumentParser(description="手机号验证码登录，按课程链接或数字序号刷课")
    ap.add_argument("--phone", default="", help="手机号；不传则在控制台询问")
    ap.add_argument("--course-link", "--course-url", dest="course_link", default="",
                    help="课程链接或课程名；不传则在控制台询问")
    ap.add_argument("--select-course", action="store_true",
                    help="登录后列出课程，用数字序号选择；与 --course-link 二选一")
    ap.add_argument("--code", default="", help="短信验证码；一般不用传，登录后按提示输入")
    ap.add_argument("--country-code", default="86", help="区号，默认 86")
    ap.add_argument("--config", default=CONFIG, help="配置文件路径，默认 config.yaml")
    ap.add_argument("--list", action="store_true", help="只列出课程/任务点，不提交")
    ap.add_argument("--fast", dest="fast", action="store_true", default=None,
                    help="快速提交；不传则读配置")
    ap.add_argument("--no-fast", dest="fast", action="store_false", help="关闭快速提交")
    ap.add_argument("--cxnode", type=int, default=None, help="同时任务点数，不传则读配置")
    ap.add_argument("--speed", type=float, default=None, help="倍速，不传则读配置")
    ap.add_argument("--study-time", default="", help="学习时段，如 30-100 或 0-0")
    args = ap.parse_args()

    requests.packages.urllib3.disable_warnings()
    m = load_xxt()
    m._enable_color()
    m.open_log()
    m.print_banner()

    phone = (args.phone or input("请输入手机号：").strip()).strip()
    if not re.match(r"^\d{11}$", phone):
        say("手机号格式不正确（应为 11 位数字）")
        sys.exit(1)
    course_info = {}
    if args.select_course:
        say("数字选课模式：登录成功后会列出课程，再输入要刷的序号")
    else:
        course_text = (args.course_link or input("请粘贴课程链接或输入课程名：").strip()).strip()
        course_info = parse_course_link(course_text)
        if course_info.get("courseid") or course_info.get("clazzid"):
            say("课程链接解析：courseId=%s，clazzid=%s，cpi=%s，章节ID=%s"
                % (course_info.get("courseid") or "-", course_info.get("clazzid") or "-",
                   course_info.get("cpi") or "-", course_info.get("nodeid") or "-"))
        else:
            say("未解析到课程 ID，按课程名匹配：%s" % course_text)

    cfg = load_config(args.config)
    setting = cfg.get("setting") or {}
    que_url = (setting.get("apiQueSetting") or {}).get("url") or ""
    bbs_content = str((setting.get("bbsReplySetting") or {}).get("content") or "").strip() or "1"
    if que_url:
        online = m.probe_question_bank(que_url)
        say("题库 API：%s（%s）" % (que_url, "在线" if online else "离线"))
        if not online:
            que_url = ""

    say("正在请求短信验证码……")
    s = make_session()
    sent, msg = send_sms_direct(s, phone, args.country_code)
    client = None
    if sent:
        say(msg)
        code = args.code or input("请输入短信验证码（6 位）：").strip()
        if not re.match(r"^\d{6}$", code):
            say("验证码必须是 6 位数字")
            sys.exit(1)
        ok, uid, err = login_by_code_direct(s, m, phone, code, args.country_code)
        if ok:
            say("验证码登录成功（用户 ID：%s）" % (uid or "-"))
            client = client_from_session(m, s, phone, uid)
        else:
            say("协议登录失败：%s；改用浏览器辅助登录" % err)
    else:
        say("直接发送验证码失败：%s；改用浏览器辅助登录" % msg)

    if client is None:
        s, uid = browser_login(phone, "", args.country_code)
        client = client_from_session(m, s, phone, uid)
        say("浏览器验证码登录成功（用户 ID：%s）" % (uid or "-"))

    course_ids = []
    node_ids = []
    selected_names = []

    if args.select_course:
        courses = client.courses()
        if not courses:
            say("未拉取到课程列表，无法数字选课")
            sys.exit(1)
        say("登录成功，检测到 %d 门课程：" % len(courses))
        for idx, c in enumerate(courses, 1):
            print("  %2d. %s  [courseId=%s clazzid=%s cpi=%s]"
                  % (idx, c.get("name") or "-", c.get("courseid") or "-",
                     c.get("clazzkey") or "-", c.get("cpi") or "-"), flush=True)
        try:
            choice = input("请输入要刷的课程序号（如 1 或 1,3,5 或 2-4，all=全部）：").strip()
            picked = parse_selection(choice, len(courses))
        except ValueError as e:
            say("序号输入有误：%s" % e)
            sys.exit(1)
        if not picked:
            say("没有选择任何课程")
            sys.exit(1)
        for idx in picked:
            c = courses[idx - 1]
            selected_names.append(str(c.get("name") or idx))
            for key in ("courseid", "clazzkey"):
                val = str(c.get(key) or "")
                if val and val not in course_ids:
                    course_ids.append(val)
        say("已选择 %d 门课程：%s" % (len(picked), "、".join(selected_names)))
    else:
        if course_info.get("courseid"):
            course_ids.append(course_info["courseid"])
        if course_info.get("clazzid"):
            course_ids.append(course_info["clazzid"])
        node_ids = [course_info["nodeid"]] if course_info.get("nodeid") else []

    user = build_user(cfg, phone, course_info, args)
    say("开始处理指定课程；只读模式=%s" % ("是" if args.list else "否"))
    m.run_user(user,
               list_only=args.list,
               que_url=que_url,
               bbs_content=bbs_content,
               fast=args.fast,
               cxnode=args.cxnode,
               client=client,
               course_ids=course_ids,
               node_ids=node_ids)
    say("指定课程处理完毕")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已取消", flush=True)
