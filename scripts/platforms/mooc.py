# -*- coding: utf-8 -*-
"""中国大学MOOC(icourse163) —— 参照 yatori-go-core/internal/api/mooc 完整移植。

包含原作者 MoocUtils.go 的全部算法链：
  SM4-ECB(MS4) / RSA-PKCS1v15 / MurmurHash3 x86_32(powSign) / VDF 反复平方取模
以及 MOOCLoginApi.go 的四步登录：
  ini -> powGetP -> gt -> pwd/l
课程接口在原作者源码中是空文件(MOOCCourseApi.go 仅 package 声明)，
这里用登录后的 web 页面尽力解析课程列表。
"""
import re
import os
import json
import time
import random
import base64
import string
import urllib.parse

from .common import BasePlatform, Session, sm4_ecb_encrypt, log

# MoocUtils.go: publicKey / rsaPublic
PUBLIC_KEY = bytes.fromhex("BC60B8B9E4FFEFFA219E5AD77F11F9E2")
RSA_PUBLIC = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC5gsH+AA4XWONB5TDcUd+xCz7e
jOFHZKlcZDx+pF1i7Gsvi1vjyJoQhRtRSn950x498VUkx7rUxg1/ScBVfrRxQOZ8
xFBye3pjAzfb22+RCuYApSVpJ3OO3KsEuKExftz9oFBv3ejxPlYc5yq7YiBO8XlT
nQN0Sa4R4qhPO3I2MQIDAQAB
-----END PUBLIC KEY-----"""

PD = "imooc"
PKID = "cjJVGQM"
CHANNEL = 1
TOP_URL = "https://www.icourse163.org/member/login.htm"
RT_URL = "aHR0cHM6Ly93d3cuaWNvdXJzZTE2My5vcmcvaW5kZXguaHRtIy93ZWJMb2dpbkluZGV4"
REG = "https://reg.icourse163.org/dl/zj/yd"

try:
    from Crypto.PublicKey import RSA as _RSA
    from Crypto.Cipher import PKCS1_v1_5 as _PKCS1
    RSA_OK = True
except Exception:
    RSA_OK = False


# ---------------- 算法链 ----------------
def mooc_enc_ms4(content):
    """对齐 MOOCEncMS4：SM4-ECB+PKCS7 后 hex 小写。"""
    return sm4_ecb_encrypt(content, PUBLIC_KEY).hex()


def mooc_rsa(content):
    """对齐 MOOCRSA：RSA PKCS1v15 + base64。"""
    if not RSA_OK:
        raise RuntimeError("MOOC 需要 pycryptodome：pip install pycryptodome")
    key = _RSA.import_key(RSA_PUBLIC)
    cipher = _PKCS1.new(key)
    return base64.b64encode(cipher.encrypt(content.encode("utf-8"))).decode()


def build_rtid():
    charset = string.digits + string.ascii_uppercase + string.ascii_lowercase
    return "".join(random.choice(charset) for _ in range(32))


def build_dl_init_params(pd, pkid, pkht, channel, top_url, rtid):
    return ('{"pd":"' + pd + '","pkid":"' + pkid + '","pkht":"' + pkht +
            '","channel":' + str(channel) + ',"topURL":"' + top_url +
            '","rtid":"' + rtid + '"}')


def build_pow_get_p_params(pd, pkid, un, pv_sid, channel, top_url, rtid):
    return ('{"pd":"' + pd + '","pkid":"' + pkid + '","un":"' + un +
            '","pvSid":"' + pv_sid + '","channel":"' + str(channel) +
            '","topURL": "' + top_url + '","rtid":"' + rtid + '"}')


def build_gt_params(un, channel, pd, pkid, top_url, rtid):
    return ('{"un":"' + un + '","pd":"' + pd + '","pkid":"' + pkid +
            '","channel":' + str(channel) + ',"topURL":"' + top_url +
            '","rtid":"' + rtid + '"}')


def build_l_params(l, d, un, pw, pd, pkid, tk, domains, puzzle,
                   spend_time, run_times, sid, x, t, sign, channel, top_url, rtid):
    args = ('{"x":"' + x + '","t":' + str(t) + ',"sign":' + str(sign) + '}')
    return ('{"l":' + str(l) + ',"d":' + str(d) + ',"un":"' + un +
            '","pw":"' + pw + '","pd":"' + pd + '","pkid":"' + pkid +
            '","tk":"' + tk + '","domains":"' + domains +
            '","pVParam":{"puzzle":"' + puzzle + '","spendTime":' + str(spend_time) +
            ',"runTimes":' + str(run_times) + ',"sid":"' + sid +
            '","args": ' + json.dumps(args, ensure_ascii=False) +
            '},"channel":' + str(channel) + ',"topURL":"' + top_url +
            '","rtid":"' + rtid + '"}')


def murmurhash3_x86_32(key, seed=0):
    """对齐 PowSign：MurmurHash3 x86_32。"""
    data = key.encode("utf-8") if isinstance(key, str) else key
    h1 = seed & 0xffffffff
    c1, c2 = 0xcc9e2d51, 0x1b873593
    mask = 0xffffffff
    nblocks = len(data) // 4
    for i in range(nblocks):
        j = i * 4
        k1 = (data[j] | data[j + 1] << 8 | data[j + 2] << 16 | data[j + 3] << 24) & mask
        k1 = (k1 * c1) & mask
        k1 = ((k1 << 15) | (k1 >> 17)) & mask
        k1 = (k1 * c2) & mask
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & mask
        h1 = (h1 * 5 + 0xe6546b64) & mask
    tail = data[nblocks * 4:]
    k1 = 0
    if len(tail) == 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & mask
        k1 = ((k1 << 15) | (k1 >> 17)) & mask
        k1 = (k1 * c2) & mask
        h1 ^= k1
    h1 ^= len(data)
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85ebca6b) & mask
    h1 ^= h1 >> 13
    h1 = (h1 * 0xc2b2ae35) & mask
    h1 ^= h1 >> 16
    return h1 & mask


def vdf_async(x_hex, mod_hex, t, min_time, max_time):
    """对齐 VdfAsync：反复平方取模，返回 (runTimes, spendTime, x, sign)。"""
    start = time.time()
    bigx, bigmod = int(x_hex, 16), int(mod_hex, 16)
    count = 0
    i = 0
    while i < t or (time.time() - start) * 1000 < min_time:
        bigx = (bigx * bigx) % bigmod
        count += 1
        i += 1
        if (time.time() - start) * 1000 > max_time:
            break
    spend = int((time.time() - start) * 1000)
    x_out = format(bigx, "x")
    sign_obj = {"runTimes": count, "spendTime": spend, "t": count, "x": x_out}
    joined = "&".join(
        urllib.parse.quote_plus(k) + "=" + urllib.parse.quote_plus(str(sign_obj[k]))
        for k in ("runTimes", "spendTime", "t", "x")
    )
    sign = murmurhash3_x86_32(joined, count)
    return count, spend, x_out, sign


# ---------------- 平台类 ----------------
class Mooc(BasePlatform):
    NAME = "中国大学MOOC"
    CODE = "MOOC"
    EXE_FALLBACK = True  # 依赖 pycryptodome/VDF，失败时回退原作者 main.exe
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36")

    def __init__(self, user, session=None):
        super(Mooc, self).__init__(user, session or Session(ua=self.UA))
        self.tk = ""
        self.sid = ""
        self.x = ""
        self.t = 0
        self.puzzle = ""
        self.mod = ""
        self.min_time = 0
        self.max_time = 0
        self.logged_in = False

    def _post(self, path, params_obj):
        enc = mooc_enc_ms4(params_obj)
        body = json.dumps({"encParams": enc}, separators=(",", ":"))
        r = self.session.post(REG + path, data=body.encode("utf-8"), headers={
            "Origin": "https://reg.icourse163.org",
            "User-Agent": self.UA,
            "Content-Type": "application/json",
            "Accept": "*/*",
            "Host": "reg.icourse163.org",
            "Connection": "keep-alive",
            "Referer": TOP_URL,
        })
        try:
            return r.json()
        except Exception:
            try:
                return json.loads(r.text)
            except Exception:
                self.log("响应非 JSON: %s" % r.text[:100], "yellow")
                return {}

    def login(self):
        if not RSA_OK:
            self.log("MOOC 登录需要 pycryptodome：pip install pycryptodome", "red")
            return False
        try:
            # 1) ini：初始化 cookie
            self.session.get(TOP_URL, headers={"Referer": TOP_URL})
            self._post("/ini", build_dl_init_params(PD, PKID, "www.icourse163.org",
                                                     CHANNEL, TOP_URL, build_rtid()))
            # 2) powGetP：取 VDF 参数
            un = self.account
            pv_sid = str(self.user.get("pvSid") or "5722fb36-7665-4510-8281-c202f414978c")
            d = self._post("/powGetP", build_pow_get_p_params(
                PD, PKID, un, pv_sid, CHANNEL, TOP_URL + "?returnUrl=" + RT_URL, build_rtid()))
            pv = (d.get("pVInfo") or {}) if isinstance(d, dict) else {}
            self.sid = str(pv.get("sid") or "")
            self.puzzle = str(pv.get("puzzle") or (pv.get("args") or {}).get("puzzle") or "")
            args = pv.get("args") or {}
            self.x = str(args.get("x") or "")
            self.t = int(args.get("t") or 0)
            self.mod = str(args.get("mod") or "")
            self.min_time = int(pv.get("minTime") or 0)
            self.max_time = int(pv.get("maxTime") or 0)
            if not self.x or not self.mod:
                self.log("powGetP 未返回 VDF 参数：%s" % json.dumps(d, ensure_ascii=False)[:160], "yellow")
            # 3) gt：取 tk
            d = self._post("/gt", build_gt_params(un, CHANNEL, PD, PKID, TOP_URL, build_rtid()))
            self.tk = str(d.get("tk") or "")
            # 4) pwd/l：VDF + RSA 登录
            run_times, spend, x_out, sign = vdf_async(
                self.x or "1", self.mod or "17", self.t or 1, self.min_time, self.max_time)
            pw = mooc_rsa(self.password)
            params = build_l_params(1, 10, un, pw, PD, PKID, self.tk, "",
                                    self.puzzle, spend, run_times, self.sid,
                                    x_out, run_times, sign, CHANNEL, TOP_URL, build_rtid())
            d = self._post("/pwd/l", params)
            ret = str(d.get("ret")) if isinstance(d, dict) else ""
            self.logged_in = ret in ("0", "200", "100", "1") or bool(d.get("token") or d.get("ticket"))
            self.log("登录结果: %s" % ("成功" if self.logged_in else
                                     json.dumps(d, ensure_ascii=False)[:160]),
                     "green" if self.logged_in else "red")
            return self.logged_in
        except Exception as e:
            self.log("登录异常: %s" % e, "red")
            return False

    def courses(self):
        if not self.logged_in:
            return []
        r = self.session.get("https://www.icourse163.org/myCourses.htm", headers={
            "User-Agent": self.UA, "Referer": TOP_URL})
        courses = []
        # 页面里常见 {id:xxx,name:"..."} 或 courseName 字段，尽力解析
        for m in re.finditer(r'"(?:courseId|id)"\s*:\s*"?(\d+)"?[^}]{0,400}?"(?:courseName|name)"\s*:\s*"([^"]+)"', r.text):
            courses.append({"id": m.group(1), "name": m.group(2)})
        if not courses:
            for m in re.finditer(r'"(?:courseName|name)"\s*:\s*"([^"]+)"', r.text):
                courses.append({"id": "", "name": m.group(1)})
        self.log("解析到 %d 门课程" % len(courses), "cyan")
        return courses

    def study(self, course):
        self.log("MOOC 课程进度接口在原作者源码中为空(MOOCCourseApi.go)，暂仅登录验证", "yellow")
