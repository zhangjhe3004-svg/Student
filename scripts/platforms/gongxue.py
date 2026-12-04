# -*- coding: utf-8 -*-
"""工学云/蘑菇钉签到 —— 参照 yatori-go-core/internal/api/gongxue 完整移植。
注意：这是实习签到模块（非刷课）。含滑块验证码 + AES 加密 + MD5 签名。
"""
import os
import io
import re
import json
import time
import uuid
import base64
import hashlib
from datetime import datetime
import numpy as np
from PIL import Image
from .common import BasePlatform, md5_hex, ms

try:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad, unpad
    AES_OK = True
except Exception:
    AES_OK = False

BASE = "https://api.moguding.net:9000"
MOGU_KEY = b"23DbtQHR2UMbH6mJ"
SIGN_SUFFIX = "3478cbbc33f84bd00d75d7dfa69e0daa"
DEFAULT_PLAN_ID = "6686304d065db846edab7d4565065abc"


def mogu_enc(plaintext, out="hex", key=None):
    key = key or MOGU_KEY
    if isinstance(key, str):
        key = key.encode()[:16]
    if isinstance(plaintext, str):
        plaintext = plaintext.encode()
    ct = AES.new(key, AES.MODE_ECB).encrypt(pad(plaintext, 16))
    return ct.hex() if out == "hex" else base64.b64encode(ct).decode()


def mogu_dec(cipher_hex, key=None):
    key = key or MOGU_KEY
    if isinstance(key, str):
        key = key.encode()[:16]
    return unpad(AES.new(key, AES.MODE_ECB).decrypt(bytes.fromhex(cipher_hex)), 16).decode()


def create_sign(*args):
    return hashlib.md5(("".join(str(a) for a in args) + SIGN_SUFFIX).encode()).hexdigest()


def slider_x(jigsaw_b64, original_b64):
    """滑块缺口识别：模板匹配拼图块在原图中的位置，返回 x 整数。"""
    try:
        def to_gray(b64):
            data = base64.b64decode(b64)
            img = Image.open(io.BytesIO(data)).convert("RGBA")
            arr = np.array(img).astype(int)
            alpha = arr[:, :, 3] > 10
            gray = (arr[:, :, 0] * 0.299 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.114)
            gray[~alpha] = 255
            return gray, alpha
        jg, ja = to_gray(jigsaw_b64)
        og, oa = to_gray(original_b64)
        # 提取拼图块有效区域
        ys, xs = np.where(ja)
        if not len(xs):
            return 0
        x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
        patch = jg[y0:y1 + 1, x0:x1 + 1]
        pmask = ja[y0:y1 + 1, x0:x1 + 1]
        best = None
        h, w = patch.shape
        for dx in range(0, og.shape[1] - w + 1):
            region = og[y0:y1 + 1, dx:dx + w]
            rmask = oa[y0:y1 + 1, dx:dx + w]
            m = pmask & rmask
            if m.sum() < 10:
                continue
            diff = np.mean(np.abs(region[m] - patch[m]))
            if best is None or diff < best[0]:
                best = (diff, dx)
        return best[1] if best else 0
    except Exception:
        return 0


class Gongxue(BasePlatform):
    NAME = "工学云(实习签到)"
    CODE = "GONGXUE"

    def __init__(self, user, session=None):
        super(Gongxue, self).__init__(user, session)
        self.client_uid = uuid.uuid4().hex
        self.token = ""
        self.user_id = ""
        self.role_key = ""
        self.plan_id = ""
        self.job = {}
        self.captcha = ""
        self.headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/143.0.0.0",
                        "Content-Type": "application/json; charset=UTF-8",
                        "host": "api.moguding.net:9000"}
        self.sign_type = str(user.get("signType") or "").upper() or None  # START/END

    def _req(self, path, body, extra_headers=None):
        h = dict(self.headers)
        if extra_headers:
            h.update(extra_headers)
        return self.session.post(BASE + path, json=body, headers=h, timeout=30)

    def _std_headers(self):
        return {"rolekey": self.role_key, "userid": self.user_id, "authorization": self.token}

    def _captcha(self):
        for attempt in range(15):
            r = self._req("/session/captcha/v1/get",
                          {"clientUid": self.client_uid, "captchaType": "blockPuzzle"})
            try:
                d = r.json().get("data") or {}
                secret = d["secretKey"]
                token = d["token"]
                x = slider_x(d.get("jigsawImageBase64", ""), d.get("originalImageBase64", ""))
            except Exception as e:
                self.log("拉滑块失败: %s" % e, "yellow")
                return False
            jitter = {0: 0.0, 1: 0.5, 2: -0.5}.get(attempt % 3, 0.0)
            xy = json.dumps({"x": str(float(x) + jitter), "y": "5"}, separators=(",", ":"))
            point = mogu_enc(xy, out="base64", key=secret)
            r = self._req("/session/captcha/v1/check",
                          {"pointJson": point, "token": token, "captchaType": "blockPuzzle"})
            try:
                j = r.json()
                if j.get("code") == 6111:
                    continue
                ct = j["data"]["token"]
                self.captcha = mogu_enc(ct + "---" + xy, out="base64", key=secret)
                self.log("滑块验证通过（x=%s）" % x, "green")
                return True
            except Exception:
                continue
            time.sleep(1)
        self.log("滑块验证码连续失败", "red")
        return False

    def login(self):
        if not AES_OK:
            self.log("工学云需要 pycryptodome", "red")
            return False
        if not self._captcha():
            return False
        body = {
            "phone": mogu_enc(self.account),
            "password": mogu_enc(self.password),
            "captcha": self.captcha,
            "loginType": "android", "uuid": self.client_uid,
            "device": "android", "version": "5.15.0",
            "t": mogu_enc(str(ms())),
        }
        r = self._req("/session/user/v6/login", body)
        try:
            j = r.json()
            if j.get("code") != 200:
                self.log("登录失败: %s" % j.get("msg"), "red")
                return False
            info = json.loads(mogu_dec(j["data"]))
            self.token = info.get("token") or ""
            self.user_id = str(info.get("userId") or "")
            self.role_key = str(info.get("roleKey") or "")
            self.log("登录成功，userId=%s" % self.user_id, "green")
            return True
        except Exception as e:
            self.log("登录解析失败: %s" % e, "red")
            return False

    def _plan(self):
        r = self._req("/practice/plan/v3/getPlanByStu", {"pageSize": "999999", "t": mogu_enc(str(ms()))},
                      dict(self._std_headers(), sign=create_sign(self.user_id, self.role_key)))
        try:
            plans = r.json().get("data") or []
            for p in plans:
                pid = str(p.get("planId") or "")
                if pid and pid != DEFAULT_PLAN_ID:
                    self.plan_id = pid
                    return True
        except Exception:
            pass
        self.log("未找到实习计划", "yellow")
        return False

    def _job(self):
        r = self._req("/practice/job/v4/infoByStu",
                      {"planId": self.plan_id, "t": mogu_enc(str(ms()))}, self._std_headers())
        try:
            self.job = r.json().get("data") or {}
            self.log("岗位：%s" % self.job.get("jobName", ""), "cyan")
            return True
        except Exception:
            return False

    def _sign_type(self):
        if self.sign_type in ("START", "END"):
            return self.sign_type
        return "END" if datetime.now().hour >= 12 else "START"

    def do_sign(self):
        typ = self._sign_type()
        body = {
            "address": self.job.get("address", ""),
            "city": self.job.get("city", ""),
            "area": self.job.get("area", ""),
            "country": self.job.get("country", ""),
            "province": self.job.get("province", ""),
            "latitude": self.job.get("latitude", ""),
            "longitude": self.job.get("longitude", ""),
            "createTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "device": "{brand: Redmi Note 5, systemVersion: 14, Platform: Android}",
            "state": "NORMAL", "type": typ,
            "userId": self.user_id, "planId": self.plan_id,
            "t": mogu_enc(str(ms())),
        }
        sign = create_sign(body["device"], typ, self.plan_id, self.user_id, body["address"])
        h = dict(self._std_headers(), sign=sign)
        r = self._req("/attendence/clock/v4/save", body, h)
        self.log("%s 签到结果: %s" % ("下班" if typ == "END" else "上班", r.text[:120]), "green")
        return True

    def run(self):
        if not self.login():
            return False
        if not self._plan():
            return False
        if not self._job():
            return False
        return self.do_sign()

    def courses(self):
        return []

    def study(self, course):
        pass
