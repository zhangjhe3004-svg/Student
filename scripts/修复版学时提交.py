# -*- coding: utf-8 -*-
"""
修复版学时提交工具（英华课堂及套壳平台，如 xinghanjjkj）
============================================================
v2：完全参照 aoaostar_mooc（v1.3.2，已验证可正常刷完英华课堂平台）的接口与逻辑重写。

背景：
  main 主程序对 YINGHUA（英华课堂套壳）在切换到下一个视频节点时
  没有把 studyId 重置为 0，仍复用上一个节点的 studyId，导致服务器返回
  「当前视频尚未解锁，请先学完上一个视频」（_code:9），进度永远卡住。
  而 aoaostar_mooc 的正确做法是：每个节点首次提交 studyId=0，成功后复用
  服务器返回的 result.data.studyId 继续提交，studyTime 用累计值。

本工具修复点（与 aoaostar_mooc 对齐）：
  1. 登录走 App 接口 /api/login.json，使用固定 imgCode，无需验证码 OCR
     （不再依赖 GitHub 下载 charcode.json，也彻底解决非交互模式 EOFError）；
  2. 课程列表走 /api/course.json；
  3. 每个节点首次提交 studyId=0，成功后复用服务器返回的 studyId；
  4. studyTime 采用累计值（首次 1，之后每次 +step），贴近真实观看；
  5. 每次提交后查询服务器真实进度（result.data.study_total.state/progress），
     以 state=="2" 或 progress>=100 作为完成判断。

能力边界（重要）：
  本工具只覆盖「视频观看学时」的提交。章节测验、作业、在线考试三类任务的
  自动完成**不在本工具范围内**，请勿据此工具名推断其支持这些功能。

用法：
  python 修复版学时提交.py                 # 读取同目录 config.yaml
  python 修复版学时提交.py --list          # 只列出课程和节点进度，不提交
  python 修复版学时提交.py --config 路径   # 指定配置文件

依赖：requests、pyyaml（本机已具备）。
"""
import argparse
import concurrent.futures
import io
import json
import os
import random
import re
import sys
import threading
import time

import requests
import yaml

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 脚本位于 scripts/ 子目录，但 config.yaml 与 assets/ 在项目根目录，
# 因此这里把基路径指向上级目录（项目根）。
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(HERE, "assets")
LOG_DIR = os.path.join(ASSETS, "log")
UA = ("Mozilla/5.0 (Linux; Android 12; Pixel 6) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")

# aoaostar_mooc 登录使用的固定参数（App 接口，免验证码）
LOGIN_CONST = {
    "pushId": "140fe1da9e67b9c14a7",
    "imgSign": "533560501d19cc30271a850810b09e3e",
    "imgCode": "cryd",
}

# ---------------------------------------------------------------- 日志
_log_file = None
_use_color = False
_progress_line_active = False


def _enable_color():
    """检测控制台是否支持 ANSI 颜色（Windows 需开启 VT 处理）。"""
    global _use_color
    if os.name != "nt":
        _use_color = True
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            if k.SetConsoleMode(h, mode.value | 0x0004):  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
                _use_color = True
    except Exception:
        _use_color = False


# ANSI 颜色码（无颜色时为空串）
C = {
    "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m",
    "purple": "\033[35m", "cyan": "\033[36m", "bold": "\033[1m",
    "gray": "\033[90m", "reset": "\033[0m",
}


def _c(code, text):
    """给文本加颜色；若不支持颜色则原样返回。"""
    if _use_color and code in C:
        return C[code] + text + C["reset"]
    return text


def log(msg, color=None, raw=False):
    """打印一行日志。color 取 'green'/'yellow'/'red'/'purple'/'cyan'/'gray' 之一。
    raw=True 时直接输出 msg（不带头部时间戳），用于原地刷新的进度行。"""
    line = msg if raw else "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    if color and _use_color:
        line = _c(color, line)
    print(line, flush=True)
    if _log_file:
        try:
            # 日志文件里不写 ANSI 颜色码，保持纯文本可读
            _log_file.write((msg if raw else "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)) + "\n")
            _log_file.flush()
        except Exception:
            pass


def render_progress(text):
    """原地刷新进度行：光标回到行首覆盖，不产生滚动。"""
    global _progress_line_active
    print("\r" + " " * 120 + "\r" + text, end="", flush=True)
    _progress_line_active = True


def end_progress():
    """结束原地刷新，换行。"""
    global _progress_line_active
    if _progress_line_active:
        print("", flush=True)
        _progress_line_active = False


def open_log():
    global _log_file
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, "fix-submit-%s.txt" % time.strftime("%Y-%m-%d-%H-%M-%S"))
    _log_file = io.open(path, "w", encoding="utf-8")
    log("日志文件：%s" % path)


# ASCII 艺术字 banner（main）
_BANNER = r"""
                             ___
        ,---,              ,--.'|_                      ,--,
       /_ ./|              |  | :,'   ,---.    __  ,-.,--.'|
 ,---, |  ' :         o     :  : ' :  '   ,'\ ,' ,'/ /||  |,
/___/ \.  : |   ,--.--.  .;__,'  /  /   /   |'  | |' |`--'_
 .  \  \ ,' '  /       \ |  |   |  .   ; ,. :|  |   ,',' ,'|
  \  ;  `  ,' .--.  .-. |:__,'| :  '   | |: :'  :  /  '  | |
   \  \    '   \__\/: . .  '  : |__'   | .; :|  | '   |  | :
    '  \   |   ," .--.; |  |  | '.'|   :    |;  : |   '  : |__
     \  ;  ;  /  /  ,.  |  ;  :    ;\   \  / |  , ;   |  | '.'|
      :  \  \;  :   .'   \ |  ,   /  `----'   ---'    ;  :    ;
       \  ' ;|  ,     .-./  ---`-'                    |  ,   /
        `--`  `--`---'                                 ---`-'
                      main  v1.0.0-Beta.
"""


def _print_banner():
    """打印彩色启动横幅，样式对齐主程序 exe 的 banner。"""
    # 标题艺术字（青色加粗）
    logo = _BANNER.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    log(_c("cyan", logo), raw=True)
    log(_c("bold", "  [ 英华课堂修复版 · studyId 修复 + 任意倍速 ]"), raw=True)
    log("", raw=True)
    # 免责声明（黄色）
    log(_c("yellow", "  仅用于学习交流，请勿用于非法和商业用途"), raw=True)
    log(_c("gray", "  GitHub开源地址：https://github.com/yatori-dev/yatori-go-console"), raw=True)
    log(_c("gray", "  原作者博客：https://blogs.changbaiqi.top"), raw=True)
    log("", raw=True)
    # 分隔线（灰色）
    log(_c("gray", "=" * 60), raw=True)


# ---------------------------------------------------------------- 平台客户端
def clean_url(url):
    """清洗站点 URL，只保留「协议 + 域名(含端口)」，去掉路径、查询参数、末尾斜杠。

    用于容错：配置文件生成器导出时若把 URL 填成了完整链接（如
    https://scauzhujiang.xinghanjjkj.com/user/course?courseId=25 或带 /user/login），
    这里自动截取为 https://scauzhujiang.xinghanjjkj.com，避免请求到错误地址。
    """
    u = str(url or "").strip()
    if not u:
        return u
    if "://" not in u:
        u = "https://" + u           # 缺协议时补 https://
    m = re.match(r"(https?://[^/?#]+)", u)
    if m:
        return m.group(1).rstrip("/")
    return u.rstrip("/")


class YinghuaClient:
    """英华课堂套壳平台客户端，接口与 aoaostar_mooc 完全对齐。"""

    def __init__(self, base_url, account, password, school_id="0"):
        self.base = clean_url(base_url)
        self.account = str(account)
        self.password = str(password)
        self.school_id = str(school_id or 0)
        self.token = ""
        self.s = requests.Session()
        self.s.verify = False
        self.s.headers.update({"User-Agent": UA})

    def clone(self):
        """派生共享 token 但独立 Session 的客户端，供并发节点使用。
        英华登录态走参数 token（非 cookie），但 requests.Session 非线程安全，
        并发必须各自持有独立 Session。"""
        c = YinghuaClient(self.base, self.account, self.password, self.school_id)
        c.token = self.token
        return c

    def _post(self, path, fields, retry=5):
        url = self.base + path
        last = ""
        for _ in range(retry):
            try:
                r = self.s.post(url, data=fields, timeout=30)
                body = r.text
                if "502 Bad Gateway" in body or "504 Gateway" in body:
                    time.sleep(0.5)
                    last = body
                    continue
                return json.loads(body)
            except Exception as e:
                last = str(e)
                time.sleep(0.5)
        raise RuntimeError("请求失败 %s：%s" % (path, last[:200]))

    def login(self):
        """App 接口登录：/api/login.json，使用固定 imgCode，无需验证码。"""
        j = self._post("/api/login.json", {
            "platform": "Android",
            "username": self.account,
            "password": self.password,
            "pushId": LOGIN_CONST["pushId"],
            "school_id": self.school_id,
            "imgSign": LOGIN_CONST["imgSign"],
            "imgCode": LOGIN_CONST["imgCode"],
        })
        data = (j.get("result") or {}).get("data") or {}
        token = data.get("token") or ""
        if not token:
            raise RuntimeError("登录失败：%s" % (j.get("msg") or json.dumps(j, ensure_ascii=False)[:200]))
        self.token = str(token)
        log("[%s] 登录成功" % self.account)

    def courses(self):
        j = self._post("/api/course.json", {"token": self.token})
        if j.get("_code") != 0:
            raise RuntimeError("拉取课程失败：%s" % (j.get("msg") or json.dumps(j, ensure_ascii=False)[:200]))
        return (j.get("result") or {}).get("list") or []

    def chapters(self, course_id):
        j = self._post("/api/course/chapter.json",
                       {"token": self.token, "courseId": str(course_id)})
        if j.get("_code") != 0:
            raise RuntimeError("拉取章节失败：%s" % (j.get("msg") or json.dumps(j, ensure_ascii=False)[:200]))
        nodes = []
        for chapter in (j.get("result") or {}).get("list") or []:
            for n in chapter.get("nodeList") or []:
                raw_dur = n.get("videoDuration") or n.get("duration") or 0
                try:
                    duration = int(float(raw_dur))
                except (TypeError, ValueError):
                    duration = 0
                nodes.append({
                    "id": str(n.get("id")),
                    "name": n.get("name") or "",
                    "chapter": chapter.get("name") or "",
                    "tabVideo": bool(n.get("tabVideo")),
                    "tabVote": bool(n.get("tabVote")),
                    "tabWork": bool(n.get("tabWork")),
                    "tabExam": bool(n.get("tabExam")),
                    "duration": duration,
                    "nodeLock": int(n.get("nodeLock") or 0),
                })
        return nodes

    # ------------------------------------------------------------ 节点测验/考试（实测确认）
    def node_exams(self, node_id):
        """拉取某节点下挂载的考试/测验列表（/api/node/exam.json，实测存在）。
        返回 result.list；当前英华课堂该课程节点下暂为空列表。"""
        j = self._post("/api/node/exam.json",
                       {"token": self.token, "nodeId": str(node_id)})
        if j.get("_code") != 0:
            raise RuntimeError("拉取节点考试列表失败：%s"
                               % (j.get("msg") or json.dumps(j, ensure_ascii=False)[:200]))
        return (j.get("result") or {}).get("list") or []

    def node_state(self, node_id):
        """查询单个节点的服务器真实状态。
        返回 (state, progress_percent, viewed_seconds)，其中 state=="2" 表示已完成。
        服务器返回结构：result.data.study_total = {duration(已看秒), progress(0~1分数), state}。"""
        try:
            j = self._post("/api/node/video.json",
                           {"token": self.token, "nodeId": str(node_id)}, retry=3)
        except Exception:
            return "0", 0.0, 0
        data = (j.get("result") or {}).get("data") or {}
        st = data.get("study_total") or {}
        state = str(st.get("state") or "0")
        try:
            progress = float(st.get("progress") or 0) * 100.0   # 分数转百分比
        except (TypeError, ValueError):
            progress = 0.0
        try:
            viewed = int(float(st.get("duration") or 0))        # study_total.duration = 已观看秒数
        except (TypeError, ValueError):
            viewed = 0
        return state, progress, viewed

    def submit(self, node_id, study_id, study_time):
        return self._post("/api/node/study.json", {
            "token": self.token,
            "nodeId": str(node_id),
            "studyTime": str(int(study_time)),
            "studyId": str(study_id),
        })


# ---------------------------------------------------------------- 刷课逻辑
def parse_study_time(value):
    """studyTime 配置：'10' 固定间隔；'10-30' 随机区间。返回 (lo, hi)。"""
    s = str(value or "10").strip()
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return max(5, min(lo, hi)), max(5, max(lo, hi))
    try:
        v = max(5, int(float(s)))
        return v, v
    except ValueError:
        return 10, 10


def parse_speed(value):
    """倍速配置：支持任意 >=1 的数值（含小数，如 1.5/2.5/3.7），默认 1（不加速）。
    小于 1 或非法值回退 1。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 1
    if v < 1:
        return 1
    return v


def parse_fast(value):
    """fast 快速提交（秒刷）开关：1/true/yes/on → True，默认 False。"""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "on")


def parse_cxnode(value, default=1):
    """同时任务点数量：>=1 整数；<=1 表示串行（默认）。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return n if n >= 1 else default


def match_course(name, includes, excludes):
    if excludes and any(x and x in name for x in excludes):
        return False
    if includes and not any(x and x in name for x in includes):
        return False
    return True


def _fmt_duration(sec):
    """把秒数格式化为 5m9s 之类。"""
    sec = int(sec)
    m, s = divmod(sec, 60)
    if m:
        return "%dm%ds" % (m, s)
    return "%ds" % s


def study_node(client, node, lo, hi, speed=1, fast=False, silent=False):
    """修复核心：与 aoaostar_mooc 对齐——studyId 每节点从 0 开始并复用，
    studyTime 用累计值，完成以服务器 state 为准。返回 'done'/'blocked'/'failed'。
    speed：倍速（任意 >=1 的数值，含小数如 1.5/2.5/3.7），学习时长按 speed 倍提交、间隔按 speed 倍缩短。
    fast=True：秒刷模式（对齐原作者"每个任务点单次提交完成"）——直接用整段时长
        一次性提交，不逐步 sleep；服务器未确认时限量快速补交。
    silent=True：并发节点用，不画原地进度条避免多线程刷屏。"""
    node_id, name = node["id"], node["name"]
    duration = node["duration"]
    state, progress, viewed = client.node_state(node_id)
    if duration <= 0:
        log("【%s】时长未知，跳过" % name, "gray")
        return "failed"
    if state == "2" or progress >= 100:
        log("【%s】已完成（服务器进度 %.0f%%），跳过" % (name, progress), "green")
        return "done"
    speed = max(1.0, float(speed or 1))
    log("【%s】开始学习，时长 %s，平台初始进度 %.1f%%（已观看 %s，%g 倍速）%s"
        % (name, _fmt_duration(duration), progress, _fmt_duration(viewed), speed,
           "，快速提交(秒刷)" if fast else ""), "yellow")
    study_id = "0"          # ★ 修复点：每个节点首次提交用 0，由服务器分配
    study_time = max(1, viewed)   # 累计值：从当前已观看秒数继续，避免重置进度
    fail_streak = 0
    # ---------- fast 秒刷：整段时长一次提交，不逐步 sleep ----------
    if fast:
        study_time = duration  # 直接拉满整段时长
        extra = 0
        max_extra = 8
        while True:
            try:
                j = client.submit(node_id, study_id, study_time)
            except Exception as e:
                end_progress()
                log("【%s】快速提交异常：%s" % (name, e), "red")
                extra += 1
                if extra >= 5:
                    return "failed"
                time.sleep(1)
                continue
            msg = j.get("msg") or ""
            if j.get("status") and j.get("_code") == 0:
                new_id = ((j.get("result") or {}).get("data") or {}).get("studyId")
                if new_id:
                    study_id = str(new_id)
                state, progress, _ = client.node_state(node_id)
                if state == "2" or progress >= 100:
                    log("【%s】快速提交完成（服务器进度 %.0f%%）" % (name, progress), "green")
                    return "done"
                extra += 1
                if extra >= max_extra:
                    log("【%s】快速提交 %d 次服务器仍未完成（进度 %.0f%%）：%s"
                        % (name, extra, progress, msg), "yellow")
                    return "failed"
                time.sleep(0.8)
            else:
                fail_streak += 1
                log("【%s】快速提交未成功：%s"
                    % (name, json.dumps(j, ensure_ascii=False)[:160]), "red")
                if "尚未解锁" in msg:
                    log("【%s】前置视频未完成，停止本课程（并发下请调低 cxNode 或设 1）" % name, "red")
                    return "blocked"
                if "超时" in msg or "重新登录" in msg:
                    try:
                        client.login()
                    except Exception:
                        pass
                    study_id = "0"
                    continue
                if fail_streak >= 6:
                    return "failed"
                time.sleep(1)
    # ---------- 普通模式 ----------
    while True:
        step = random.randint(lo, hi)
        try:
            j = client.submit(node_id, study_id, study_time)
        except Exception as e:
            end_progress()
            log("【%s】提交异常：%s" % (name, e), "red")
            time.sleep(10)
            continue
        msg = j.get("msg") or ""
        if j.get("status") and j.get("_code") == 0:
            fail_streak = 0
            new_id = ((j.get("result") or {}).get("data") or {}).get("studyId")
            if new_id:
                study_id = str(new_id)   # ★ 修复点：复用服务器分配的学习ID
            state, progress, _ = client.node_state(node_id)
            # 原地刷新进度条，不刷屏（并发 silent 模式跳过，避免多线程 \r 覆盖）
            if not silent:
                pct = min(100.0, progress)
                bar_len = 30
                filled = int(bar_len * pct / 100.0)
                bar = "#" * filled + "-" * (bar_len - filled)
                render_progress(_c("yellow", "  学习进度 %5.1f%% [%s]  (studyId=%s, 累计+%ds, %gx)"
                            % (pct, bar, study_id, int(study_time), speed)))
            if state == "2" or progress >= 100:
                end_progress()
                log("【%s】学习完毕" % name, "green")
                return "done"
            study_time += step * speed          # ★ 倍速：学习时长按倍数累计
            time.sleep(step / speed)            # ★ 倍速：间隔按倍数缩短
        else:
            end_progress()
            fail_streak += 1
            log("【%s】提交未成功：%s" % (name, json.dumps(j, ensure_ascii=False)[:160]), "red")
            if "尚未解锁" in msg:
                log("【%s】前置视频未完成，停止本课程（请先完成前面的视频）" % name, "red")
                return "blocked"
            if "超时" in msg or "重新登录" in msg:
                try:
                    client.login()
                except Exception:
                    pass
                _, _, viewed = client.node_state(node_id)
                study_id = "0"
                study_time = max(1, viewed)
                fail_streak = 0
                continue
            if fail_streak >= 6:
                log("【%s】连续失败过多，跳过" % name, "red")
                return "failed"
            time.sleep(10)


def run_user(user, list_only=False, bbs_content="1", fast=None, cxnode=None):
    account_type = str(user.get("accountType", "")).upper()
    if account_type != "YINGHUA":
        log("跳过账号 %s：本工具只处理 YINGHUA（英华课堂等套壳），当前为 %s"
            % (user.get("account"), account_type))
        return
    url = (user.get("url") or "").strip()
    if not url:
        log("跳过账号 %s：缺少 url（学校站点地址）" % user.get("account"))
        return
    school_id = user.get("schoolId", user.get("school_id", "0"))
    custom = user.get("coursesCustom") or {}
    lo, hi = parse_study_time(custom.get("studyTime", "10"))
    speed = parse_speed(custom.get("speed", custom.get("videoSpeed", 1)))
    # fast/cxnode：命令行参数优先，否则读 coursesCustom 配置
    use_fast = parse_fast(fast) if fast is not None else parse_fast(custom.get("fast", 0))
    use_cxnode = parse_cxnode(cxnode, default=1) if cxnode is not None \
        else parse_cxnode(custom.get("cxNode", 1), default=1)
    includes = custom.get("includeCourses") or []
    excludes = custom.get("excludeCourses") or []
    client = YinghuaClient(url, user.get("account"), user.get("password"), school_id)
    # 提示实际使用的站点域名（若原始 URL 带了路径/参数，已被自动清洗）
    raw_url = url.rstrip("/")
    if raw_url != client.base:
        log("站点地址已自动清洗：%s → %s" % (raw_url, client.base), "gray")
    client.login()
    log("登录成功，平台：英华课堂" , "green")
    courses = client.courses()
    log("课程列表拉取完毕，共 %d 门课程" % len(courses), "purple")
    log("本次视频模式：%s，%g 倍速，同时任务点 %d"
        % ("快速提交(秒刷)" if use_fast else "普通模式（顺序学习）", speed, use_cxnode), "yellow")
    for course in courses:
        name = course.get("name", "")
        if not match_course(name, includes, excludes):
            continue
        log("正在学习课程：【%s】" % name, "yellow")
        nodes = client.chapters(course["id"])
        videos = [n for n in nodes if n["tabVideo"]]
        # 课程概览：统计已完成 / 待学习
        done = 0
        todo = []
        for n in videos:
            st, pg, _ = client.node_state(n["id"])
            if st == "2" or pg >= 100:
                done += 1
            else:
                todo.append(n)
        log("已跳过 %d 个已完成节点，本次待学习 %d 个" % (done, len(todo)), "yellow")
        if list_only:
            for n in videos:
                state, progress, viewed = client.node_state(n["id"])
                mark = _c("green", "已完成") if (state == "2" or progress >= 100) else _c("gray", "待学习")
                log("  - %s：%.1f%%（已看 %s/%s，%s）"
                    % (n["name"], progress, _fmt_duration(viewed), _fmt_duration(n["duration"]), mark))
            # 列出非视频节点（作业/测验），如实探测其挂载列表
            for n in nodes:
                if n["tabVideo"]:
                    continue
                if n.get("tabVote"):
                    log("  [投票/讨论] %s：默认回复内容 %s（英华接口未提供自动回复，需手动）"
                        % (n["name"], bbs_content), "yellow")
                kind = "测验" if n.get("tabExam") else ("作业" if n.get("tabWork") else None)
                if not kind:
                    continue
                try:
                    exlist = client.node_exams(n["id"])
                except Exception as e:
                    log("  [%s] %s：拉取失败 %s" % (kind, n["name"], e), "red")
                    continue
                if exlist:
                    log("  [%s] %s：%s" % (kind, n["name"], json.dumps(exlist, ensure_ascii=False)[:300]))
                else:
                    log("  [%s] %s：暂未开放/暂无配置" % (kind, n["name"]), "gray")
            continue
        if use_cxnode <= 1 or not todo:
            # ---- 串行（保持原有行为与进度条）----
            for idx, n in enumerate(todo, 1):
                log("节点 %d/%d：%s" % (idx, len(todo), n["name"]), "cyan")
                result = study_node(client, n, lo, hi, speed, fast=use_fast, silent=False)
                if result == "blocked":
                    log("【%s】因节点未解锁停止本课程后续节点" % name, "red")
                    break
        else:
            # ---- 并发：同一课程多个视频节点同时推进（对齐原作者多任务点模式）----
            # 注意：英华节点有前置视频解锁约束，并发提交后续节点可能触发"尚未解锁"，
            # 由 study_node 内部如实返回 blocked/failed 并记录，不阻塞其它节点。
            log("【%s】多任务点并发：%d 个节点，同时 %d 个" % (name, len(todo), use_cxnode), "cyan")
            stop_evt = threading.Event()
            workers = min(use_cxnode, len(todo))

            def node_worker(slot):
                done = blocked = failed = 0
                cli = client.clone()  # 独立 Session，token 共享
                for i in range(slot, len(todo), workers):
                    if stop_evt.is_set():
                        break
                    n = todo[i]
                    try:
                        result = study_node(cli, n, lo, hi, speed,
                                            fast=use_fast, silent=True)
                    except Exception as e:
                        log("【%s】节点并发异常：%s" % (n["name"], e), "red")
                        result = "failed"
                    if result == "done":
                        done += 1
                    elif result == "blocked":
                        blocked += 1
                    elif result == "failed":
                        failed += 1
                return done, blocked, failed

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                results = list(ex.map(node_worker, range(workers)))
            tot_done = sum(r[0] for r in results)
            tot_blocked = sum(r[1] for r in results)
            tot_failed = sum(r[2] for r in results)
            log("【%s】并发完成：成功 %d，未解锁 %d，失败 %d"
                % (name, tot_done, tot_blocked, tot_failed),
                "green" if not (tot_blocked or tot_failed) else "yellow")
        # 非视频节点（tabWork 作业 / tabExam 测验），如实探测其挂载列表
        for n in nodes:
            if n["tabVideo"]:
                continue
            if n.get("tabVote"):
                log("【%s】投票/讨论节点【%s】：默认回复内容 %s（英华接口未提供自动回复，需手动）"
                    % (name, n["name"], bbs_content), "yellow")
            kind = "测验" if n.get("tabExam") else ("作业" if n.get("tabWork") else None)
            if not kind:
                continue
            try:
                exlist = client.node_exams(n["id"])
            except Exception as e:
                log("【%s】节点【%s】拉取%s列表失败：%s" % (name, n["name"], kind, e), "red")
                continue
            if exlist:
                log("【%s】节点【%s】%s列表：%s"
                    % (name, n["name"], kind, json.dumps(exlist, ensure_ascii=False)[:300]))
            else:
                log("【%s】节点【%s】%s：暂未开放/暂无配置（服务器返回空）" % (name, n["name"], kind), "gray")
        log("【%s】课程处理完毕" % name, "green")
    log("账号 %s 所有课程处理完毕" % user.get("account"), "green")


def default_bbs_content(cfg, config_path):
    """读取全平台讨论回复内容（默认 "1"）。
    英华专用配置若没写该字段，回退到项目根目录 config.yaml 的全局设置。"""
    setting = cfg.get("setting") or {}
    content = str((setting.get("bbsReplySetting") or {}).get("content") or "").strip()
    if content:
        return content
    root_config = os.path.join(HERE, "config.yaml")
    if os.path.abspath(config_path) != os.path.abspath(root_config) and os.path.exists(root_config):
        try:
            root_cfg = yaml.safe_load(io.open(root_config, encoding="utf-8"))
            content = str(((root_cfg.get("setting") or {}).get("bbsReplySetting") or {}).get("content") or "").strip()
            if content:
                return content
        except Exception:
            pass
    return "1"


def main():
    requests.packages.urllib3.disable_warnings()
    _enable_color()
    ap = argparse.ArgumentParser(description="修复版学时提交工具")
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--list", action="store_true", help="只列出进度，不提交")
    ap.add_argument("--fast", action="store_true", default=None,
                    help="快速提交（秒刷）：每个节点单次提交完成；不传则读配置")
    ap.add_argument("--no-fast", dest="fast", action="store_false",
                    help="关闭快速提交，走普通逐步模式")
    ap.add_argument("--cxnode", type=int, default=None,
                    help="同时提交的任务点数（并发数），1=串行；不传则读配置")
    args = ap.parse_args()
    if not os.path.exists(args.config):
        print("找不到配置文件：%s" % args.config)
        sys.exit(1)
    cfg = yaml.safe_load(io.open(args.config, encoding="utf-8"))
    open_log()
    # 彩色 banner（对齐主程序样式）
    _print_banner()
    users = cfg.get("users") or []
    if not users:
        log("配置中没有 users")
        sys.exit(1)
    bbs_content = default_bbs_content(cfg, args.config)
    log("全平台讨论回复内容（默认 1）：%s" % bbs_content, "cyan")
    for user in users:
        try:
            run_user(user, list_only=args.list, bbs_content=bbs_content,
                     fast=args.fast, cxnode=args.cxnode)
        except Exception as e:
            end_progress()
            log("账号 %s 处理失败：%s" % (user.get("account"), e), "red")
    log("全部任务执行完毕", "red")


if __name__ == "__main__":
    main()
