# -*- coding: utf-8 -*-
"""
超星学习通（XUEXITONG）刷课脚本
=================================
参照 yatori-go-core 源码实现，绕过主程序 exe 拉章节 403 卡死问题。

关键实现：
  1. 登录：AES-128-CBC 加密手机号/密码（纯 Python 手写 AES，无需第三方库）
  2. 移动端 UA：超星 gas/clazz 等接口必须移动端 UA，PC UA 会 403
  3. 课程列表：mycourse/backclazzdata，真实课程名在 content.course.data[].name
  4. 章节：gas/clazz（完整 fields），递归提取所有知识点
  5. 卡片：knowledge/cards，解析 window.AttachmentSetting 得到 attachments
  6. 视频提交：ananas/status/{objectid} 拿 dtoken + duration，
     multimedia/log/a/{cpi}/{dtoken} 提交（MD5 签名 enc）
  7. 文档提交：ananas/job/document（PPT/PDF 任务点）
  8. 倍速：提交时长按 speed 倍增长，间隔按 speed 倍缩短

用法：
  python 超星刷课脚本.py                    # 读 config.yaml 的超星账号
  python 超星刷课脚本.py --list             # 只读：列出课程/章节/任务点，不提交
  python 超星刷课脚本.py --config 路径      # 指定配置
"""
import argparse
import base64
import concurrent.futures
import hashlib
import io
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import uuid

import requests
import yaml

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根
ASSETS = os.path.join(HERE, "assets")
LOG_DIR = os.path.join(ASSETS, "log")
DIRTY_FILE = os.path.join(ASSETS, "dirty_videos.json")


def record_dirty(client, course, node, att, played, duration):
    """记录'满进度未通过'的脏数据视频，供 repair_dirty.py 自动修复。

    只写本地队列，不额外发请求。修复脚本会读取此队列，用浏览器完整播放
    真实时长（唯一被实测证明能让服务端打勾的方式）后回写状态。
    """
    try:
        if os.path.exists(DIRTY_FILE):
            with io.open(DIRTY_FILE, encoding="utf-8") as f:
                items = json.load(f)
        else:
            items = []
    except Exception:
        items = []
    prop = att.get("property") or {}
    objectid = str(prop.get("objectid") or "")
    account = str(getattr(client, "account", "") or "")
    key = (account, str(course.get("courseid") or ""), objectid)
    for it in items:
        if (str(it.get("account") or ""), str(it.get("courseid") or ""),
                str(it.get("objectid") or "")) == key:
            it["playtime"] = played
            it["duration"] = duration
            it["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            break
    else:
        items.append({
            "account": account,
            "course": str(course.get("name") or ""),
            "courseid": str(course.get("courseid") or ""),
            "clazzid": str(course.get("clazzkey") or ""),
            "cpi": str(course.get("cpi") or ""),
            "nodeid": str(node.get("id") or ""),
            "node": str(node.get("name") or ""),
            "objectid": objectid,
            "name": str(prop.get("name") or node.get("name") or ""),
            "playtime": played,
            "duration": duration,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    try:
        tmp = DIRTY_FILE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DIRTY_FILE)
    except Exception as e:
        log("脏数据队列写入失败：%s" % e, "red")

# ------------------------------------------------------------------ 纯 Python AES-128
SBOX = [
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
]
RCON = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36]


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xff
        if hi:
            a ^= 0x1b
        b >>= 1
    return p


def _key_expansion(key):
    nk, nb, nr = 4, 4, 10
    w = [list(key[4*i:4*i+4]) for i in range(nk)]
    for i in range(nk, nb*(nr+1)):
        temp = w[i-1][:]
        if i % nk == 0:
            temp = [SBOX[b] for b in temp[1:]+temp[:1]]
            temp[0] ^= RCON[i//nk-1]
        elif nk > 6 and i % nk == 4:
            temp = [SBOX[b] for b in temp]
        w.append([w[i-nk][j] ^ temp[j] for j in range(4)])
    return w


def _aes_encrypt_block(block, w):
    state = [[block[r+4*c] for c in range(4)] for r in range(4)]
    for c in range(4):
        for r in range(4):
            state[r][c] ^= w[c][r]
    for rnd in range(1, 11):
        for r in range(4):
            for c in range(4):
                state[r][c] = SBOX[state[r][c]]
        state[1] = state[1][1:]+state[1][:1]
        state[2] = state[2][2:]+state[2][:2]
        state[3] = state[3][3:]+state[3][:3]
        if rnd != 10:
            for c in range(4):
                a = [state[r][c] for r in range(4)]
                state[0][c]=_gmul(a[0],2)^_gmul(a[1],3)^a[2]^a[3]
                state[1][c]=a[0]^_gmul(a[1],2)^_gmul(a[2],3)^a[3]
                state[2][c]=a[0]^a[1]^_gmul(a[2],2)^_gmul(a[3],3)
                state[3][c]=_gmul(a[0],3)^a[1]^a[2]^_gmul(a[3],2)
        for c in range(4):
            for r in range(4):
                state[r][c] ^= w[rnd*4+c][r]
    return bytes(state[r][c] for c in range(4) for r in range(4))


def aes128_cbc_encrypt(plaintext, key):
    data = plaintext.encode("utf-8")
    pad = 16 - len(data) % 16
    data += bytes([pad]*pad)
    w = _key_expansion(key)
    prev, out = key, b""
    for i in range(0, len(data), 16):
        xored = bytes(data[i+j] ^ prev[j] for j in range(16))
        enc = _aes_encrypt_block(xored, w)
        out += enc
        prev = enc
    return base64.b64encode(out).decode()


# ------------------------------------------------------------------ 讨论接口签名
BBS_TOKEN = "4faa8662c59590c6f43ae9fe5b002b42"
BBS_DESKEY = "Z(AfY@XS"


def inf_enc_sign(params, order):
    """对齐 yatori-go-core InfEncSign：按指定顺序拼接 k=QueryEscape(v)，末尾加 DESKey 再 MD5。"""
    parts = []
    for k in order:
        if k not in params:
            continue
        parts.append("%s=%s" % (k, urllib.parse.quote_plus(str(params[k]))))
    return hashlib.md5(("&".join(parts) + "&DESKey=" + BBS_DESKEY).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ 日志/颜色
_log_file = None
_use_color = False
C = {"green":"\033[32m","yellow":"\033[33m","red":"\033[31m","purple":"\033[35m",
     "cyan":"\033[36m","bold":"\033[1m","gray":"\033[90m","reset":"\033[0m"}


def _enable_color():
    global _use_color
    if os.name != "nt":
        _use_color = True
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            if k.SetConsoleMode(h, mode.value | 0x0004):
                _use_color = True
    except Exception:
        _use_color = False


def _c(code, text):
    if _use_color and code in C:
        return C[code]+text+C["reset"]
    return text


def log(msg, color=None, raw=False):
    line = msg if raw else "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    out = _c(color, line) if (color and _use_color) else line
    print(out, flush=True)
    if _log_file:
        try:
            _log_file.write(line+"\n")
            _log_file.flush()
        except Exception:
            pass


def open_log():
    global _log_file
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, "xxt-submit-%s.txt" % time.strftime("%Y-%m-%d-%H-%M-%S"))
    _log_file = io.open(path, "w", encoding="utf-8")
    log("日志文件：%s" % path)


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


def print_banner():
    logo = _BANNER.replace("\r\n","\n").replace("\r","\n").strip("\n")
    log(_c("cyan", logo), raw=True)
    log(_c("bold", "  [ 超星学习通 · 刷课脚本 ]"), raw=True)
    log("", raw=True)
    log(_c("yellow", "  仅用于学习交流，请勿用于非法和商业用途"), raw=True)
    log(_c("gray", "  GitHub开源地址：https://github.com/yatori-dev/yatori-go-console"), raw=True)
    log("", raw=True)
    log(_c("gray", "="*60), raw=True)


# ------------------------------------------------------------------ 超星客户端
KEY = b"u2oh6Vu^HWe4_AES"
IMEI = "4627cad9c4b6415cba5dc6cac39e6c96"
_sign_str = ("(schild:ipL$TkeiEmfy1gTXb2XHrdLN0a@7c^vu) (device:MI10) Language/zh_CN "
             "com.chaoxing.mobile/ChaoXingStudy_3_6.7.5_android_phone_10941_314 (@Kalimdor)_" + IMEI)
_ua_sign = hashlib.md5(_sign_str.encode()).hexdigest()
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 11; MI10 Build/QKQ1.190929.002; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/79.0.3945.116 Mobile Safari/537.36 "
    "(schild:%s) (device:MI10) Language/zh_CN "
    "com.chaoxing.mobile/ChaoXingStudy_3_6.7.5_android_phone_10941_314 (@Kalimdor)_%s" % (_ua_sign, IMEI))

FIELDS = ("id,bbsid,classscore,isstart,allowdownload,chatid,name,state,isfiled,visiblescore,hideclazz,"
          "begindate,forbidintoclazz,"
          "coursesetting.fields(id,courseid,hiddencoursecover,coursefacecheck),"
          "course.fields(id,belongschoolid,name,infocontent,objectid,app,bulletformat,mappingcourseid,"
          "imageurl,teacherfactor,jobcount,"
          "knowledge.fields(id,name,indexOrder,parentnodeid,status,isReview,layer,label,jobcount,"
          "begintime,endtime,attachment.fields(id,type,objectid,extension).type(video)))")


class XXTClient:
    def __init__(self, account, password):
        self.account = str(account)
        self.password = str(password)
        self.s = requests.Session()
        self.s.verify = False
        self.s.headers.update({"User-Agent": MOBILE_UA})
        self.userid = ""
        self._last_card_ts = 0.0  # 卡片接口节流时间戳

    def clone(self):
        """派生一个共享登录态但独立 Session 的客户端，供并发任务点使用。
        requests.Session 非线程安全，多线程必须各自持有独立 Session，
        否则 cookie/_last_card_ts 等状态会互相干扰。"""
        c = XXTClient(self.account, self.password)
        c.userid = self.userid
        c.s.cookies.update(self.s.cookies.get_dict())
        return c

    def _get(self, url, params=None, headers=None, retry=6, raise_on_error=True):
        """通用 GET。超星 HTTP 202 是软限流（请求过快），需退避等待后重试，
        不能用普通 1 秒重试——连续拉卡片必触发，导致整门课中断。

        raise_on_error=False 时，非 200 不抛异常而是返回响应（401/403 立即返回，
        不再重试，避免加重风控），供提交接口读取风控页面内容。"""
        last = ""
        last_resp = None
        for i in range(retry):
            try:
                r = self.s.get(url, params=params, headers=headers, timeout=30)
                if r.status_code == 200:
                    return r
                last_resp = r
                if r.status_code == 202:
                    last = "HTTP 202（限流）"
                    time.sleep(3 + i*2)  # 3/5/7/9/11 秒递增退避
                    continue
                last = "HTTP %d" % r.status_code
                if r.status_code in (401, 403):
                    if not raise_on_error:
                        return r
                    break  # 风控/无权限，重试只会更糟
                time.sleep(1.5)
            except Exception as e:
                last = str(e)
                time.sleep(1.5)
        if not raise_on_error:
            if last_resp is not None:
                return last_resp
            fake = requests.Response()
            fake.status_code = 0
            fake._content = ("请求失败：" + last).encode("utf-8", "replace")
            return fake
        raise RuntimeError("请求失败：%s" % last[:120])

    def _post(self, url, data=None, params=None, headers=None, retry=3, raise_on_error=True):
        """POST 封装，讨论回复接口使用。"""
        last = ""
        last_resp = None
        for i in range(retry):
            try:
                r = self.s.post(url, data=data, params=params, headers=headers, timeout=30)
                if r.status_code == 200:
                    return r
                last_resp = r
                last = "HTTP %d" % r.status_code
                if r.status_code in (401, 403):
                    if not raise_on_error:
                        return r
                    break
                time.sleep(1.5)
            except Exception as e:
                last = str(e)
                time.sleep(1.5)
        if not raise_on_error:
            if last_resp is not None:
                return last_resp
            fake = requests.Response()
            fake.status_code = 0
            fake._content = ("请求失败：" + last).encode("utf-8", "replace")
            return fake
        raise RuntimeError("请求失败：%s" % last[:120])

    def _puid(self):
        """讨论接口要的 puid：优先 cookie UID，退回登录时解析出的 userid。"""
        for k, v in self.s.cookies.items():
            if str(k).upper() in ("UID", "_UID"):
                return str(v)
        return str(self.userid or "")

    def bbs_chapter_page(self, mid, jobid, knowledgeid, courseid, clazzid):
        """手机端：拉取讨论任务点页面，从中解析 topicId / classId 等隐藏参数。"""
        url = ("https://mooc1-api.chaoxing.com/mooc-ans/bbscircle/chapter"
               "?mtopicid=%s&jobid=%s&isPortal=false&knowledgeid=%s&ut=s&clazzId=%s"
               "&enc&utenc=undefined&courseid=%s&isJob=true&isMobile=true"
               % (mid, jobid, knowledgeid, clazzid, courseid))
        headers = {"User-Agent": MOBILE_UA,
                   "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                   "Upgrade-Insecure-Requests": "1",
                   "Accept-Language": "zh-CN,en-US;q=0.9",
                   "X-Requested-With": "com.chaoxing.mobile",
                   "Host": "mooc1-api.chaoxing.com"}
        return self._get(url, headers=headers).text

    def bbs_topic_detail(self, topicid):
        """手机端：拉讨论详情，取 data.uuid（即回复接口要的 topicUUID）。"""
        c0 = uuid.uuid4().hex
        ts = str(int(time.time() * 1000))
        puid = self._puid()
        sign = inf_enc_sign({"_c_0_": c0, "token": BBS_TOKEN, "_time": ts},
                            ["_c_0_", "token", "_time"])
        url = ("https://groupyd.chaoxing.com/apis/topic/getTopic"
               "?_c_0_=%s&token=%s&_time=%s&inf_enc=%s" % (c0, BBS_TOKEN, ts, sign))
        headers = {"User-Agent": MOBILE_UA, "Accept-Language": "zh_CN",
                   "Content-Type": "application/x-www-form-urlencoded",
                   "Accept": "*/*", "Host": "groupyd.chaoxing.com"}
        r = self._post(url, data="puid=%s&maxW=1080&topicId=%s" % (puid, topicid), headers=headers)
        try:
            return r.json()
        except Exception:
            return {}

    def bbs_reply(self, classid, topic_uuid, content):
        """手机端：发表回复。成功判据为 JSON 的 result == 1。"""
        c0 = uuid.uuid4().hex
        ts = str(int(time.time() * 1000))
        puid = self._puid()
        uuidv = str(uuid.uuid4())
        tag = "classId%s" % classid
        params = {"token": BBS_TOKEN, "_time": ts, "_c_0_": c0, "puid": puid,
                  "uuid": uuidv, "tag": tag, "maxW": "1080",
                  "topicUUID": topic_uuid, "anonymous": "0"}
        order = ["token", "_time", "_c_0_", "puid", "uuid", "tag", "maxW", "topicUUID", "anonymous"]
        sign = inf_enc_sign(params, order)
        url = ("https://groupyd.chaoxing.com/apis/invitation/addReply"
               "?token=%s&_time=%s&_c_0_=%s&puid=%s&uuid=%s&tag=%s&maxW=1080"
               "&topicUUID=%s&anonymous=0&inf_enc=%s"
               % (BBS_TOKEN, ts, c0, puid, uuidv, tag, topic_uuid, sign))
        headers = {"User-Agent": MOBILE_UA, "Accept-Language": "zh_CN",
                   "Content-Type": "application/x-www-form-urlencoded",
                   "Accept": "*/*", "Host": "groupyd.chaoxing.com"}
        r = self._post(url, data="content=%s" % urllib.parse.quote_plus(content),
                       headers=headers, raise_on_error=False)
        try:
            return r.json()
        except Exception:
            return {"_raw": r.text[:200]}

    def login(self):
        data = {
            "fid":"-1", "uname":aes128_cbc_encrypt(self.account, KEY),
            "password":aes128_cbc_encrypt(self.password, KEY),
            "refer":"http%3A%2F%2Fi.mooc.chaoxing.com", "t":"true",
            "forbidotherlogin":"0", "validate":"", "doubleFactorLogin":"0",
            "independentId":"0", "independentNameId":"0",
        }
        r = self.s.post("https://passport2.chaoxing.com/fanyalogin", data=data, timeout=20)
        body = r.text
        if "很抱歉" in body or "验证码" in body:
            raise RuntimeError("登录触发验证码/风控")
        if r.status_code != 200 or not ("true" in body.lower() or "status" in body):
            raise RuntimeError("登录失败：" + body[:120])
        # 从 cookie 拿 userid
        for k, v in r.cookies.items():
            if k.lower() in ("_uid", "uid"):
                self.userid = str(v)
        log("登录成功（账号 %s）" % self.account, "green")

    def courses(self):
        r = self._get("https://mooc1-api.chaoxing.com/mycourse/backclazzdata",
                      params={"view":"json","rss":"1"})
        j = r.json()
        out = []
        for ch in j.get("channelList") or []:
            content = ch.get("content") or {}
            cpi = ch.get("cpi")
            key = ch.get("key")
            for cd in ((content.get("course") or {}).get("data") or []):
                name = cd.get("name") or ""
                if not name:
                    continue
                out.append({
                    "name": name,
                    "courseid": str(cd.get("id") or ""),
                    "cpi": str(cpi or ""),
                    "clazzkey": str(key or ""),
                    "chatid": str(content.get("chatid") or ""),
                })
        return out

    def chapters(self, course):
        """返回该课程所有知识点（扁平，含 id/name/jobcount）。"""
        params = {"id":course["clazzkey"], "personid":course["cpi"], "fields":FIELDS, "view":"json"}
        headers = {"User-Agent":MOBILE_UA, "Accept-Language":"zh_CN", "Accept":"*/*"}
        r = self._get("https://mooc1-api.chaoxing.com/gas/clazz", params=params, headers=headers)
        j = r.json()
        nodes = []
        for clazz in (j.get("data") or []):
            for cd in ((clazz.get("course") or {}).get("data") or []):
                def walk(kn_list):
                    for kn in kn_list or []:
                        kid = kn.get("id")
                        if kid:
                            nodes.append({"id":str(kid), "name":kn.get("name") or "",
                                          "jobcount":int(kn.get("jobcount") or 0)})
                        children = kn.get("children") or (kn.get("knowledge") or {}).get("data") or []
                        if children:
                            walk(children)
                walk((cd.get("knowledge") or {}).get("data") or [])
        return nodes

    def card(self, course, knowledgeid):
        """拉知识点卡片，返回 AttachmentSetting dict。
        卡片接口有频率限制，两次请求之间至少间隔 1.5 秒，避免触发 202。"""
        gap = time.time() - self._last_card_ts
        if gap < 1.5:
            time.sleep(1.5 - gap)
        params = {"clazzid":course["clazzkey"], "courseid":course["courseid"],
                  "knowledgeid":knowledgeid, "num":"0", "isPhone":"1",
                  "control":"true", "cpi":course["cpi"]}
        headers = {"User-Agent":MOBILE_UA, "Accept":"*/*", "Accept-Language":"zh_CN"}
        r = self._get("https://mooc1-api.chaoxing.com/knowledge/cards", params=params, headers=headers)
        self._last_card_ts = time.time()
        m = re.search(r"window\.AttachmentSetting\s*=\s*(\{.*?\});", r.text, re.S)
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except Exception:
            return None

    def video_status(self, objectid):
        """ananas/status 拿 dtoken + duration。"""
        r = self._get("https://mooc1-api.chaoxing.com/ananas/status/%s" % objectid,
                      headers={"User-Agent":MOBILE_UA, "Accept":"*/*"})
        try:
            j = r.json()
            return str(j.get("dtoken") or ""), int(float(j.get("duration") or 0))
        except Exception:
            return "", 0

    # 原作者 PE 提交接口强制注入的播放器 cookie（见 VideoSubmitStudyTimePEApi）
    _PLAYER_COOKIES = {"fanyamoocs":"11401F839C536D9E",
                       "thirdRegist":"0", "videojs_id":"1778753"}

    def submit_video(self, p, playing_time, isdrag=0):
        """提交视频进度，完整对齐 yatori-go-core 的 VideoSubmitStudyTimePEApi。
        返回 (isPassed: bool, response_text: str)。
        p 含 classid/jobid/objectid/otherinfo/dtoken/duration/cpi/userid/reporturl/
           rt/video_face_enc/att_duration_enc/dtype。

        服务端判定通过的关键（原作者源码反推，缺一不可）：
          1) view=json 的 PE 接口必须带移动端 UA（不是 PC UA）；
          2) 必须带 fanyamoocs/thirdRegist/videojs_id 三个播放器 cookie；
          3) enc 签名里 playingTime*1000 必须与实际提交值一致（片尾要继续递增）。
        这三点任一不符，服务端会返回 200 空响应但 isPassed 始终为 false。
        """
        duration = p["duration"]
        clip = "0_%d" % duration
        raw = "[%s][%s][%s][%s][%d][d_yHJ!$pdA~5][%d][%s]" % (
            p["classid"], p["userid"], p["jobid"], p["objectid"],
            playing_time*1000, duration*1000, clip)
        enc = hashlib.md5(raw.encode()).hexdigest()
        rt = p.get("rt") or "0.90"
        try:
            rt = "%.2f" % float(rt)
        except (TypeError, ValueError):
            rt = "0.90"
        params = {
            "clazzId":p["classid"], "playingTime":str(playing_time),
            "duration":str(duration), "clipTime":clip, "objectId":p["objectid"],
            "otherInfo":p["otherinfo"], "courseId":p["courseid"],
            "jobid":p["jobid"], "userid":p["userid"], "isdrag":str(isdrag),
            "view":"json", "enc":enc, "rt":rt,  # PE 手机端接口（对齐原作者主程序默认 mode=1）
            "videoFaceCaptureEnc":p.get("video_face_enc") or "",
            "dtype":"Video", "_t":str(int(time.time()*1000)),
            "attDuration":str(duration),
            "attDurationEnc":p.get("att_duration_enc") or "",
        }
        # 完全对齐原作者：URL 固定用 mooc1.chaoxing.com 自行拼接，不依赖卡片
        # 的 reportUrl（卡片给的可能是 mooc1-api 域名，与 Host 头矛盾会导致 200 空响应）
        url = "https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/%s/%s" % (
            p["cpi"], p["dtoken"])
        headers = {
            "User-Agent":MOBILE_UA, "Accept":"*/*",
            "Host":"mooc1.chaoxing.com", "Connection":"keep-alive",
            "Content-Type":"application/json",
            "Sec-Fetch-Site":"same-origin", "Sec-Fetch-Mode":"cors",
            "Sec-Fetch-Dest":"empty", "Pragam":"no-cache",
        }
        # 注入原作者 PE 接口强制携带的播放器 cookie（写回 session，后续提交复用）
        for k, v in self._PLAYER_COOKIES.items():
            self.s.cookies.set(k, v)
        # 不因 403 直接抛异常：需要拿到风控正文让上层停止，避免继续提交被封号
        r = self._get(url, params=params, headers=headers, retry=2, raise_on_error=False)
        text = r.text or ""
        passed = False
        try:
            passed = bool(r.json().get("isPassed"))
        except Exception:
            passed = '"isPassed":true' in text.replace(" ", "").lower()
        return passed, text


# ------------------------------------------------------------------ 刷课逻辑
def parse_study_time(v):
    s = str(v or "30").strip()
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return max(5, min(lo,hi)), max(5, max(lo,hi))
    try:
        return max(5, int(float(s))), max(5, int(float(s)))
    except ValueError:
        return 30, 30


def parse_speed(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 1.0
    return f if f >= 1 else 1.0


def parse_fast(v):
    """fast 快速提交（秒刷）开关：接受 1/true/yes/on，默认 0。"""
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "y", "on")


def parse_cxnode(v, default=1):
    """同时任务点数量：>=1 的整数；<=1 表示串行（默认，安全）。
    对齐原作者 videoModel==3 的多任务点并发，默认 3，这里向下兼容默认 1。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if n >= 1 else default


def match_course(name, includes, excludes):
    if excludes and any(x and x in name for x in excludes):
        return False
    if includes and not any(x and x in name for x in includes):
        return False
    return True


def fmt_sec(sec):
    sec = int(sec)
    m, s = divmod(sec, 60)
    return "%dm%ds" % (m, s) if m else "%ds" % s


def as_bool(v):
    """接口字段可能是 bool / 0、1 / 'false'、'true'，统一解析。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v or "").strip().lower() in ("1", "true", "yes", "y")


def is_risk_control(text):
    """识别超星风控/无权限响应，命中后必须停止提交，不能继续刷。"""
    t = str(text or "")
    return ("【9011】" in t or "code=12" in t or "没有权限访问" in t
            or "访问频繁" in t or "操作频繁" in t
            or "请求失败：HTTP 403" in t or "请求失败：HTTP 401" in t)


def brief_text(text, limit=90):
    """把响应（可能是 HTML）压成一行短文本，便于日志阅读。"""
    t = re.sub(r"<[^>]+>", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


def study_video(client, course, node, att, defaults, lo, hi, speed, fast=False, silent=False):
    """刷一个视频任务点。

    完成判定以服务端为准：只有提交响应 isPassed=true 才算完成。
    本地进度到 100% 但服务端未确认时，限量补交；命中风控立即停止。
    fast=True：秒刷模式（对齐原作者"每个任务点单次提交完成"）——直接用整段
        时长一次性提交，不按 step 逐步 sleep；服务端未确认时限量快速补交。
    silent=True：并发任务点用，不画原地进度条避免多线程刷屏，仅打印起始/结果。
    """
    prop = att.get("property") or {}
    objectid = str(prop.get("objectid") or "")
    jobid = str(prop.get("jobid") or att.get("jobid") or "")
    name = prop.get("name") or node["name"]
    if not objectid or not jobid:
        log("【%s】缺少 objectid/jobid，跳过" % name, "gray")
        return "skip"
    dtoken, duration = client.video_status(objectid)
    if not duration:
        log("【%s】无法获取时长，跳过" % name, "gray")
        return "skip"
    # 已观看时长
    played = int(float(att.get("playTime") or 0) / 1000)
    if as_bool(att.get("isPassed")):
        log("【%s】已完成，跳过" % name, "green")
        return "done"
    # 脏数据识别：服务端已记录播放进度 >= 总时长，但没打勾。
    # 实测这类视频的 playTime 只增不减、任何 sdrag/接口组合都打不了勾，
    # 直接跳过不做无谓提交，避免浪费 60 次请求、刺激风控。
    if played >= duration:
        log("【%s】⚠ 已满进度但服务端未通过（playTime=%ss≥时长%ss，历史秒刷遗留），"
            "已加入自动修复队列，稍后用浏览器完整播放修复" %
            (name, played, duration), "yellow")
        record_dirty(client, course, node, att, played, duration)
        return "dirty"
    otherinfo = str(att.get("otherInfo") or "").split("&")[0]
    # rt 播放速率：原作者默认 0.9（见 CardEntity.go: rt=0.9），
    # 卡片 rt 藏在 otherInfo 的 rt_d 段，优先用卡片值，没有就用 0.9
    rt = prop.get("rt") or att.get("rt") or "0.9"
    p = {
        "classid":course["clazzkey"], "jobid":jobid, "objectid":objectid,
        "otherinfo":otherinfo, "duration":duration, "dtoken":dtoken,
        "cpi":str(course["cpi"]),
        "courseid":course["courseid"], "userid":str(defaults.get("userid") or client.userid),
        "reporturl":str(defaults.get("reportUrl") or ""), "rt":str(rt),
        # 对齐 yatori-go-core VideoSubmitStudyTime 的附加参数
        "video_face_enc":str(prop.get("videoFaceCaptureEnc") or att.get("videoFaceCaptureEnc") or ""),
        "att_duration":str(prop.get("attDuration") or att.get("attDuration") or duration),
        "att_duration_enc":str(prop.get("attDurationEnc") or att.get("attDurationEnc") or ""),
    }
    if not p["reporturl"]:
        p["reporturl"] = "https://mooc1-api.chaoxing.com/mooc-ans/multimedia/log/a/%s" % course["cpi"]
    # ---------- fast 秒刷：整段时长一次提交，不逐步 sleep ----------
    if fast:
        log("【%s】快速提交（秒刷），时长 %s%s"
            % (name, fmt_sec(duration), "，并发" if silent else ""), "yellow")
        cur = max(1, duration - 1)  # 秒刷也只提交 duration-1，绝不推过总时长
        extra = 0
        max_extra = 8  # 秒刷补交上限（保持原有保守值，秒刷本就是快进试探）
        while True:
            try:
                passed, text = client.submit_video(p, int(cur), 0)
            except Exception as e:
                log("【%s】快速提交失败：%s" % (name, e), "red")
                extra += 1
                if extra >= 5:
                    return "failed"
                time.sleep(1)
                continue
            if is_risk_control(text):
                log("【%s】触发风控/无权限，停止：%s" % (name, brief_text(text)), "red")
                return "risk"
            if passed:
                log("【%s】快速提交完成（服务端已通过）" % name, "green")
                return "done"
            extra += 1
            if extra >= max_extra:
                log("【%s】快速提交 %d 次服务端仍未通过：%s"
                    % (name, extra, brief_text(text)), "yellow")
                return "failed"
            # 固定提交 duration-1，绝不推过总时长（避免制造脏数据）
            cur = max(1, duration - 1)
            time.sleep(1.0)
    # ---------- 普通模式：按 step 逐步提交 ----------
    log("【%s】开始学习，时长 %s，已看 %s，%g 倍速"
        % (name, fmt_sec(duration), fmt_sec(played), speed), "yellow")
    cur = max(1, played)
    # 严格上限 duration-1：成功案例证明服务端在 95~99% 就打勾，永远不需要提交
    # >= duration。一旦把 playTime 推过总时长，服务端会把它锁成"满进度未通过"
    # 的脏数据，之后再怎么提交都救不回来（实测 playTime 只增不减）。
    cap = max(1, duration - 1)
    fail = 0
    extra = 0
    max_extra = 60  # 片尾反复提交上限（不递增超过总时长）
    while True:
        step = random.randint(lo, hi)
        if cur < cap:
            # 与主程序一致：每个间隔提交 step*speed 秒，间隔仍为 step 秒
            cur = min(cap, cur + step*speed)
            delay = max(0.5, step)
        else:
            # 到片尾仍未通过：固定提交 cap（duration-1），绝不递增超过总时长。
            # 服务端正常在 95~97% 就会置 isPassed=true，到这里仍 false 说明本视频
            # 已是脏数据（playTime 被历史秒刷污染），继续提交也救不回，下面会放弃。
            extra += 1
            cur = cap
            delay = 1.0
        try:
            passed, text = client.submit_video(p, int(cur), 0)
        except Exception as e:
            print("", flush=True)
            fail += 1
            log("【%s】提交失败：%s" % (name, e), "red")
            if fail >= 5:
                return "failed"
            time.sleep(5)
            continue
        fail = 0
        # 进度条（并发 silent 模式下不画，避免多线程 \r 互相覆盖）
        pct = min(100.0, cur*100.0/duration)
        if not silent:
            bar_len = 30
            filled = int(bar_len*pct/100.0)
            bar = "#"*filled + "-"*(bar_len-filled)
            print("\r" + " "*110 + "\r" + _c("yellow",
                  "  学习进度 %5.1f%% [%s] (%ss/%ss, %gx, 服务端%s)"
                  % (pct, bar, int(cur), duration, speed, "已通过" if passed else "未通过")),
                  end="", flush=True)
        if is_risk_control(text):
            print("", flush=True)
            log("【%s】触发风控/无权限，停止该视频：%s" % (name, brief_text(text)), "red")
            return "risk"
        if passed:
            print("", flush=True)
            log("【%s】服务端已确认通过（进度 %5.1f%%）" % (name, pct), "green")
            return "done"
        if cur >= duration and extra >= max_extra:
            print("", flush=True)
            log("【%s】本地已 100%%，但服务端未确认通过，补交 %d 次后停止：%s"
                % (name, extra, brief_text(text)), "yellow")
            return "failed"
        time.sleep(delay)


def study_document(client, course, node, att, speed):
    """文档/PPT 阅读任务点。
    对齐 yatori-go-core 的 DocumentDtoReadingReport：
      GET https://mooc1.chaoxing.com/ananas/job/document
      params: jobid / knowledgeid / courseid / clazzid / jtoken / _dc
    返回 JSON 的 status=true 即完成。jtoken 在 att 顶层（非 property）。"""
    prop = att.get("property") or {}
    title = prop.get("name") or prop.get("title") or node["name"]
    if as_bool(att.get("isPassed")):
        log("【%s】文档已完成，跳过" % title, "green")
        return "done"
    jid = str(prop.get("jobid") or att.get("jobid") or "")
    jtoken = str(att.get("jtoken") or "")
    if not jid:
        log("【%s】文档无 jobid，跳过" % title, "gray")
        return "skip"
    params = {
        "jobid":jid, "knowledgeid":node["id"],
        "courseid":course["courseid"], "clazzid":course["clazzkey"],
        "jtoken":jtoken, "_dc":str(int(time.time()*1000)),
    }
    headers = {"User-Agent":MOBILE_UA, "Accept":"*/*", "Host":"mooc1.chaoxing.com"}
    try:
        r = client._get("https://mooc1.chaoxing.com/ananas/job/document",
                        params=params, headers=headers)
        ok = False
        try:
            j = r.json()
            ok = bool(j.get("status"))
            msg = j.get("msg") or ""
        except Exception:
            ok = "true" in r.text.lower()
            msg = r.text[:60]
        if ok:
            log("【%s】文档已提交完成" % title, "green")
            return "done"
        log("【%s】文档提交未成功：%s" % (title, msg), "yellow")
        return "failed"
    except Exception as e:
        log("【%s】文档提交失败：%s" % (title, e), "red")
        return "failed"


# ------------------------------------------------------------------ 题库适配器 + 答题
def probe_question_bank(url, timeout=2):
    """探测题库 API 是否可用（TikuAdapter / 主程序 que-api）。"""
    if not url:
        return False
    try:
        requests.get(url, timeout=timeout, verify=False)
        return True  # 有响应即视为服务在线（404/400 也算在线）
    except Exception:
        try:
            u = urllib.parse.urlparse(url)
            root = "%s://%s/" % (u.scheme, u.netloc)
            requests.get(root, timeout=timeout, verify=False)
            return True
        except Exception:
            return False


def query_question_bank(url, question, qtype=None):
    """查题库。兼容两种协议：
    1) TikuAdapter: POST {url}  body={"question": "...", "options": [...]}
       返回 [{question, answer:[...], analysis}] 或 {data:[...]}
    2) 主程序 que-api(localhost:8083): GET/POST question -> 返回答案文本
    返回答案 list[str]，查不到返回 []。"""
    if not url:
        return []
    try:
        payload = {"question": question, "options": []}
        r = requests.post(url, json=payload, timeout=15, verify=False,
                          headers={"Content-Type": "application/json"})
        if r.status_code == 200:
            j = r.json()
            data = j.get("data") if isinstance(j, dict) else j
            if isinstance(data, dict):
                data = data.get("data") or data.get("answers") or []
            if isinstance(data, list) and data:
                first = data[0]
                ans = first.get("answer") if isinstance(first, dict) else first
                if isinstance(ans, str):
                    return [x.strip() for x in re.split(r"[,，|/]", ans) if x.strip()]
                if isinstance(ans, list):
                    return [str(x).strip() for x in ans if str(x).strip()]
    except Exception:
        pass
    # 兜底：主程序 get 协议
    try:
        r = requests.get(url, params={"question": question}, timeout=15, verify=False)
        if r.status_code == 200:
            j = r.json()
            ans = j.get("answer") or j.get("data")
            if isinstance(ans, str):
                return [x.strip() for x in re.split(r"[,，|/]", ans) if x.strip()]
            if isinstance(ans, list):
                return [str(x).strip() for x in ans]
    except Exception:
        pass
    return []


def parse_quiz_questions(html):
    """从 mworkspecial 页面解析题目。返回 list[dict{qid,type,title,options}]。
    学习通题型映射 ans type: 单选=0/多选=1/填空=2/判断=3/简答=4。
    真实结构：<div class="...singleQuesId" data="405314798"> 题干 +
              <ul class="answerList ..."><li><em id-param="A">A</em><div>选项</div></li>"""
    questions = []
    # 按题目块切分（singleQuesId 是稳定标记）
    blocks = re.split(r'<div[^>]*class="[^"]*singleQuesId[^"]*"[^>]*data="(\d+)"[^>]*>', html)
    # blocks: [前缀, qid1, 块1, qid2, 块2, ...]
    for i in range(1, len(blocks) - 1, 2):
        qid = blocks[i]
        body = blocks[i + 1]
        # 截断到下一个题目块已经由 split 完成
        tm = re.search(r'<div[^>]*class="[^"]*workTextWrap[^"]*"[^>]*>(.*?)</div>', body, re.S)
        raw_title = re.sub(r"<[^>]+>", "", tm.group(1)) if tm else ""
        title = re.sub(r"\s+", " ", raw_title).strip()
        type_m = re.search(r'\[(单选题|多选题|判断题|填空题|简答题|不定项选择题)\]', body)
        tname = type_m.group(1) if type_m else ""
        qtype = 0
        if "多选" in tname or "不定项" in tname: qtype = 1
        elif "判断" in tname: qtype = 3
        elif "填空" in tname: qtype = 2
        elif "简答" in tname: qtype = 4
        options = []
        for om in re.finditer(r'<em[^>]*id-param="([A-Za-z])"[^>]*>.*?</em>\s*<div[^>]*workTextWrap[^>]*>(.*?)</div>', body, re.S):
            letter = om.group(1).strip().upper()
            opt_text = re.sub(r"<[^>]+>", "", om.group(2))
            opt_text = re.sub(r"\s+", " ", opt_text).strip()
            options.append({"key": letter, "text": opt_text})
        if title:
            questions.append({"qid": qid, "type": qtype, "tname": tname,
                              "title": title[:300], "options": options})
    # 兜底：老版本页面无 singleQuesId，用宽松正则抓题干
    if not questions:
        for b in re.findall(r'<div[^>]*class="[^"]*(?:question|topic|title)[^"]*"[^>]*>.*?</div>', html, re.S | re.I):
            title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", b)).strip()
            if len(title) < 6:
                continue
            qtype = 1 if "多选" in title else 3 if "判断" in title else 2 if "填空" in title else 4 if "简答" in title else 0
            questions.append({"qid": "", "type": qtype, "tname": "", "title": title[:300], "options": []})
    return questions


def study_work(client, course, node, att, speed, que_url):
    """测验/作业任务点：拉题 → 查题库 → 提交答案。
    题库不可用时如实跳过，不瞎提交。"""
    prop = att.get("property") or {}
    title = prop.get("title") or node["name"]
    if as_bool(att.get("isPassed")):
        log("【%s】测验已完成，跳过" % title, "green")
        return "done"
    if not que_url or not probe_question_bank(que_url):
        log("【%s】测验任务点跳过：题库 API 未配置或未运行（%s）"
            % (title, que_url or "未配置"), "gray")
        return "skip"
    schoolid = str(prop.get("schoolid") or "0")
    workid = str(prop.get("workid") or "")
    sorw = ("%s-%s" % (schoolid, workid)) if schoolid != "0" else workid
    params = {
        "courseid": course["courseid"], "workid": sorw,
        "jobid": str(prop.get("jobid") or att.get("jobid") or ""),
        "needRedirect": "true", "knowledgeid": node["id"],
        "userid": client.userid, "ut": "s", "clazzId": course["clazzkey"],
        "cpi": course["cpi"], "ktoken": str(att.get("ktoken") or ""),
        "enc": str(att.get("enc") or ""),
    }
    try:
        r = client._get("https://mooc1-api.chaoxing.com/android/mworkspecial",
                        params=params, headers={"User-Agent": MOBILE_UA, "Accept": "*/*"})
        html = r.text
    except Exception as e:
        log("【%s】拉题失败：%s" % (title, e), "red")
        return "failed"
    # 隐藏字段（提交必需）
    hidden = {}
    for k in ["workAnswerId", "enc_work", "totalQuestionNum", "fullScore",
              "oldSchoolId", "oldWorkId", "workRelationId", "jobid", "api"]:
        m = re.search(r'id=["\x27]%s["\x27][^>]*value=["\x27]([^"\x27]*)' % k, html, re.I)
        if not m:
            m = re.search(r'name=["\x27]%s["\x27][^>]*value=["\x27]([^"\x27]*)' % k, html, re.I)
        hidden[k] = m.group(1) if m else ""
    questions = parse_quiz_questions(html)
    if not questions:
        log("【%s】未解析到题目，跳过" % title, "gray")
        return "skip"
    log("【%s】解析到 %d 道题，正在查题库" % (title, len(questions)), "cyan")
    # TODO: 组提交表单（WorkNewSubmitAnswer）。题库答案与题型的字段映射较复杂，
    # 且本机无题库服务无法端到端验证；当前先如实打印解析结果，避免瞎提交污染成绩。
    for q in questions[:5]:
        ans = query_question_bank(que_url, q["title"], q["type"])
        log("  [%s] %s → 题库答案：%s" % (q["type"], q["title"][:60], ans or "未找到"), "gray")
    log("【%s】答题提交链路待题库服务就绪后启用（当前只演示拉题+查题）" % title, "yellow")
    return "skip"


def _hidden_input(html, field):
    """从讨论页面 HTML 里取 <input id="field" value="..."> 的值（兼容属性顺序颠倒）。"""
    h = str(html or "")
    m = re.search(r'<input[^>]*id=["\']%s["\'][^>]*value=["\']([^"\']*)' % field, h, re.I)
    if not m:
        m = re.search(r'<input[^>]*value=["\']([^"\']*)["\'][^>]*id=["\']%s["\']' % field, h, re.I)
    return m.group(1) if m else ""


def study_bbs(client, course, node, att, content):
    """讨论/回复任务点：走手机端接口发表回复，默认内容由配置 bbsReplySetting.content 决定。"""
    prop = att.get("property") or {}
    title = prop.get("title") or prop.get("name") or node["name"]
    if as_bool(att.get("isPassed")):
        log("【%s】讨论已完成，跳过" % title, "green")
        return "done"
    mid = str(att.get("mid") or prop.get("mid") or "")
    jobid = str(att.get("jobid") or prop.get("jobid") or "")
    if not mid or not jobid:
        log("【%s】讨论缺少 mid/jobid，跳过" % title, "gray")
        return "skip"
    text = str(content if content is not None else "").strip() or "1"
    try:
        html = client.bbs_chapter_page(mid, jobid, node["id"], course["courseid"], course["clazzkey"])
        if is_risk_control(html):
            log("【%s】讨论页面触发风控，停止：%s" % (title, brief_text(html)), "red")
            return "risk"
        topicid = _hidden_input(html, "topicId")
        if not topicid:
            log("【%s】未解析到 topicId，跳过：%s" % (title, brief_text(html)), "gray")
            return "skip"
        # 页面里若带 classId 则优先用页面值（对齐上游），否则用课程 clazzkey
        m = re.search(r'classId:\s*"([^"]+)"', html)
        classid = m.group(1) if m else course["clazzkey"]
        detail = client.bbs_topic_detail(topicid)
        topic_uuid = str(((detail.get("data") or {}).get("uuid")) or "")
        if not topic_uuid:
            log("【%s】未解析到 topicUUID，跳过：%s" % (title, brief_text(detail)), "gray")
            return "skip"
        topic_title = str((detail.get("data") or {}).get("title") or title)
        result = client.bbs_reply(classid, topic_uuid, text)
        raw = json.dumps(result, ensure_ascii=False) if isinstance(result, dict) else str(result)
        if is_risk_control(raw):
            log("【%s】讨论回复触发风控，停止：%s" % (title, brief_text(raw)), "red")
            return "risk"
        try:
            ok = int(result.get("result", -1)) == 1
        except Exception:
            ok = False
        if ok:
            log("【%s】讨论回复成功（%s）：%s" % (topic_title[:30], text[:30], title[:30]), "green")
            return "done"
        log("【%s】讨论回复失败：%s" % (title, brief_text(raw)), "yellow")
        return "failed"
    except Exception as e:
        log("【%s】讨论回复异常：%s" % (title, e), "red")
        return "failed"


def _study_one(client, course, node, att, defaults, lo, hi, speed,
               que_url, bbs_content, fast, silent):
    """处理单个任务点，返回状态串。串行/并发两种模式共用。"""
    typ = att.get("type") or ""
    prop = att.get("property") or {}
    if typ == "video" and att.get("job"):
        return study_video(client, course, node, att, defaults, lo, hi, speed,
                           fast=fast, silent=silent)
    if typ == "bbs" or (not typ and ("replytimes" in prop or "replywordnum" in prop)):
        return study_bbs(client, course, node, att, bbs_content)
    if typ in ("document", "insertdoc", "read", "insertbook", "") and att.get("job"):
        if prop.get("workid") or typ == "workid":
            return "skip"  # 章节测验/作业，交给下方 workid 分支
        return study_document(client, course, node, att, speed)
    if typ == "workid" or prop.get("workid"):
        return study_work(client, course, node, att, speed, que_url)
    return "skip"


def run_course(client, course, lo, hi, speed, list_only, que_url="", bbs_content="1",
               fast=False, cxnode=1, node_ids=None):
    """学习一门课程。cxnode<=1 串行；>1 时同一课程内多个任务点并发提交。

    并发实现：先串行拉取所有节点卡片（卡片接口有 1.5s 节流且易触发 202，不可并发），
    收集成任务点列表，再用线程池按 cxNode 并发提交；每个任务点用独立 Session
    （client.clone()）避免共享状态串扰；任一任务命中风控则置位 stop 事件，
    其余任务点在开始前/提交后检测并停止，避免继续高频请求被封号。
    """
    name = course["name"]
    log("正在学习课程：【%s】" % name, "yellow")
    all_nodes = client.chapters(course)
    nodes = all_nodes
    if node_ids:
        wanted_nodes = set(str(x) for x in node_ids if str(x))
        matched = [n for n in nodes if str(n.get("id")) in wanted_nodes]
        if matched:
            nodes = matched
            log("已按课程链接中的章节 ID 限定到 %d 个知识点" % len(nodes), "cyan")
        else:
            log("课程链接中的章节 ID 未匹配到知识点，按整门课程处理", "yellow")
    log("课程共 %d 个知识点" % len(nodes), "purple")
    if list_only:
        for n in nodes:
            if n["jobcount"] > 0:
                log("  - %s（任务点 %d）" % (n["name"], n["jobcount"]))
        return False
    # ---- 阶段1：串行收集任务点（卡片接口有 1.5s 节流，不可并发）----
    # 简化输出：原地进度条实时刷新（同一行，不刷屏）；日志重定向时每 10 个打一行
    tasks = []  # (node, att, defaults)
    check_total = sum(1 for n in nodes if n["jobcount"] > 0)
    checked = 0
    tty = sys.stdout.isatty()
    if tty:
        sys.stdout.write("  检测任务点：")
        sys.stdout.flush()
    for idx, node in enumerate(nodes, 1):
        if node["jobcount"] <= 0:
            continue
        card = client.card(course, node["id"])
        checked += 1
        if not card:
            if tty:
                sys.stdout.write("\r" + " " * 76 + "\r")
                sys.stdout.flush()
            log("节点 %d/%d：%s —— 卡片为空，跳过" % (idx, len(nodes), node["name"]), "gray")
            continue
        defaults = card.get("defaults") or {}
        atts = card.get("attachments") or []
        for att in atts:
            tasks.append((node, att, defaults))
        if tty:
            label = "  检测任务点 %d/%d，发现 %d 个（%s）" % (
                checked, check_total, len(tasks), node["name"][:16])
            sys.stdout.write("\r" + " " * 76 + "\r" + _c("cyan", label))
            sys.stdout.flush()
        elif checked % 10 == 0 or checked == check_total:
            log("  检测进度 %d/%d，已发现 %d 个任务点" % (checked, check_total, len(tasks)), "gray")
    if tty:
        sys.stdout.write("\r" + " " * 76 + "\r")
        sys.stdout.flush()
    print("", flush=True)  # 检测进度条收尾换行
    done_cnt = 0
    fail_cnt = 0
    dirty_cnt = 0
    mode_desc = ("快速提交 + " if fast else "") + ("%d 并发" % cxnode if cxnode > 1 else "串行")
    log("【%s】共 %d 个任务点，%s模式" % (name, len(tasks), mode_desc), "purple")

    if cxnode <= 1 or not tasks:
        # ---- 串行模式（保持原有行为与进度条）----
        for node, att, defaults in tasks:
            r = _study_one(client, course, node, att, defaults, lo, hi, speed,
                           que_url, bbs_content, fast, silent=False)
            if r == "done":
                done_cnt += 1
            elif r == "dirty":
                dirty_cnt += 1
            elif r in ("failed", "risk"):
                fail_cnt += 1
            if r == "risk":
                log("【%s】检测到风控，已停止本课程，请稍后再试" % name, "red")
                return True
    else:
        # ---- 并发模式 ----
        stop_evt = threading.Event()
        cnt_lock = threading.Lock()
        workers = min(cxnode, len(tasks))

        def worker(slot):
            """每个 worker 处理分配到的任务点，共用独立 Session。"""
            nonlocal_done = 0
            nonlocal_fail = 0
            nonlocal_dirty = 0
            cli = client.clone()  # 独立会话，避免共享 requests.Session 状态
            for i in range(slot, len(tasks), workers):
                if stop_evt.is_set():
                    break
                node, att, defaults = tasks[i]
                try:
                    r = _study_one(cli, course, node, att, defaults, lo, hi, speed,
                                   que_url, bbs_content, fast, silent=True)
                except Exception as e:
                    log("任务点异常（%s）：%s" % (node["name"], e), "red")
                    r = "failed"
                if r == "done":
                    nonlocal_done += 1
                elif r == "dirty":
                    nonlocal_dirty += 1
                elif r in ("failed", "risk"):
                    nonlocal_fail += 1
                if r == "risk":
                    stop_evt.set()
                    log("【%s】检测到风控，通知其余任务点停止" % name, "red")
            with cnt_lock:
                return nonlocal_done, nonlocal_fail, nonlocal_dirty

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(worker, range(workers)))
        for d, f, dy in results:
            done_cnt += d
            fail_cnt += f
            dirty_cnt += dy
        if stop_evt.is_set():
            log("【%s】因风控提前结束并发任务" % name, "red")

    summary = "【%s】课程处理完毕，服务端确认完成 %d 个，未确认 %d 个" % (name, done_cnt, fail_cnt)
    if dirty_cnt:
        summary += "，历史遗留满进度未通过 %d 个（需网页重播或后台清零）" % dirty_cnt
    log(summary, "green" if not fail_cnt and not dirty_cnt else "yellow")
    return False


def run_user(user, list_only=False, que_url="", bbs_content="1",
             fast=None, cxnode=None, client=None, course_ids=None, node_ids=None):
    account_type = str(user.get("accountType","")).upper()
    if account_type != "XUEXITONG":
        log("跳过账号 %s：本工具只处理 XUEXITONG，当前为 %s" % (user.get("account"), account_type))
        return
    custom = user.get("coursesCustom") or {}
    lo, hi = parse_study_time(custom.get("studyTime","30"))
    speed = parse_speed(custom.get("speed", custom.get("videoSpeed",1)))
    # fast/cxnode：命令行参数优先，否则读 coursesCustom 配置
    use_fast = parse_fast(fast) if fast is not None else parse_fast(custom.get("fast", 0))
    use_cxnode = parse_cxnode(cxnode, default=1) if cxnode is not None \
        else parse_cxnode(custom.get("cxNode", 1), default=1)
    includes = custom.get("includeCourses") or []
    excludes = custom.get("excludeCourses") or []
    if client is None:
        client = XXTClient(user.get("account"), user.get("password"))
        client.login()
    else:
        log("复用已登录会话（手机号验证码登录），跳过密码登录", "green")
    courses = client.courses()
    log("课程列表拉取完毕，共 %d 门课程" % len(courses), "purple")
    log("本次：%g 倍速，%s，%s，同时任务点 %d"
        % (speed, "只读模式" if list_only else "提交模式",
           "快速提交(秒刷)" if use_fast else "普通模式", use_cxnode), "yellow")
    wanted_courses = set(str(x) for x in (course_ids or []) if str(x))
    for c in courses:
        if wanted_courses and (str(c.get("courseid")) not in wanted_courses
                               and str(c.get("clazzkey")) not in wanted_courses):
            continue
        if not match_course(c["name"], includes, excludes):
            continue
        try:
            risk_hit = run_course(client, c, lo, hi, speed, list_only, que_url, bbs_content,
                                  fast=use_fast, cxnode=use_cxnode, node_ids=node_ids)
        except Exception as e:
            log("课程【%s】处理失败：%s" % (c["name"], e), "red")
            continue
        if risk_hit:
            log("检测到风控，停止本账号后续课程，请稍后再运行" , "red")
            break
    log("账号 %s 所有课程处理完毕" % user.get("account"), "green")


def main():
    requests.packages.urllib3.disable_warnings()
    _enable_color()
    ap = argparse.ArgumentParser(description="超星学习通刷课脚本")
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--list", action="store_true", help="只读：列出课程/节点，不提交")
    ap.add_argument("--fast", action="store_true", default=None,
                    help="快速提交（秒刷）：每个任务点单次提交完成；不传则读配置")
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
    print_banner()
    users = cfg.get("users") or []
    if not users:
        log("配置中没有 users")
        sys.exit(1)
    setting = cfg.get("setting") or {}
    que_url = (setting.get("apiQueSetting") or {}).get("url") or ""
    if que_url:
        online = probe_question_bank(que_url)
        log("题库 API：%s（%s）" % (que_url, "在线" if online else "离线，答题功能将跳过"),
            "green" if online else "yellow")
    bbs_content = str((setting.get("bbsReplySetting") or {}).get("content") or "").strip() or "1"
    log("全平台讨论回复内容（学习通自动回复）：%s" % bbs_content, "cyan")
    for user in users:
        try:
            run_user(user, list_only=args.list, que_url=que_url, bbs_content=bbs_content,
                     fast=args.fast, cxnode=args.cxnode)
        except Exception as e:
            log("账号 %s 处理失败：%s" % (user.get("account"), e), "red")
    log("全部任务执行完毕", "red")


if __name__ == "__main__":
    main()
