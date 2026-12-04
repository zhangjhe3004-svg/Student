# -*- coding: utf-8 -*-
"""其余平台登录框架：WEIBAN / CELA / MOOC / ZHIHUISHU / GONGXUE / CANGHUI
参照 yatori-go-core 对应 api/aggregation 移植。这些平台原作者源码多为登录环节，
课程/进度接口在原项目中不完整，本模块实现登录验证 + 课程列表（可得部分）。
"""
import re
import io
import os
import json
import time
import base64
import hashlib
from .common import BasePlatform, Session, ms, aes_ecb_b64, md5_hex

try:
    import ddddocr
except Exception:
    ddddocr = None


def _ocr_text(img_bytes, shape=(1, 18)):
    if ddddocr is None:
        return ""
    try:
        o = ddddocr.DdddOcr(show_ad=False)
        return o.classification(img_bytes)
    except Exception:
        return ""


class Weiban(BasePlatform):
    NAME = "微班/weiban"
    CODE = "WEIBAN"
    BASE = "https://weiban.mycourse.cn"
    SUPPORTED = False
    EXE_FALLBACK = True

    def __init__(self, user, session=None):
        super(Weiban, self).__init__(user, session)
        self.token = ""
        self.tenant = ""
        self.school = str(user.get("schoolName") or user.get("school") or "")

    def login(self):
        # 1) 租户列表
        r = self.session.post(self.BASE + "/pharos/login/getTenantListWithLetter.do",
                              params={"timestamp": "1758343815.004"})
        try:
            data = r.json().get("data") or []
        except Exception:
            data = []
        tenants = []
        for item in data:
            for t in (item.get("list") or []):
                tenants.append(t)
        for t in tenants:
            if self.school and self.school in (t.get("name") or ""):
                self.tenant = t.get("code") or ""
                break
        if not self.tenant and tenants:
            self.tenant = tenants[0].get("code") or ""
        # 2) 简单配置
        self.session.post(self.BASE + "/pharos/tenantconfig/getSimpleConfig.do",
                          params={"timestamp": "1758343997.34"},
                          data={"tenantCode": self.tenant})
        # 3) 验证码 + OCR
        r = self.session.get(self.BASE + "/pharos/login/randLetterImage.do",
                             params={"time": ms()})
        verify = _ocr_text(r.content)
        verify_time = ms()
        # 4) AES 加密登录
        key = base64.urlsafe_b64decode("d2JzNTEyAAAAAAAAAAAAAA==")
        plain = json.dumps({"keyNumber": self.account, "password": self.password,
                            "tenantCode": self.tenant, "time": int(verify_time),
                            "verifyCode": verify}, separators=(",", ":"))
        enc = aes_ecb_b64(plain, key, urlsafe=True)
        r = self.session.post(self.BASE + "/pharos/login/login.do",
                              params={"timestamp": str(verify_time)}, data={"data": enc})
        try:
            j = r.json()
            d = j.get("data") or {}
            self.token = str(d.get("token") or "")
            ok = str(j.get("code")) == "0" and bool(self.token)
        except Exception:
            ok = False
        self.log("登录结果: %s (tenant=%s 验证码=%s)" %
                 ("成功" if ok else r.text[:80], self.tenant, verify))
        return ok

    def courses(self):
        return []

    def study(self, course):
        self.log("weiban 课程/进度接口在原作者源码中不完整，暂仅支持登录验证", "yellow")


class Cela(BasePlatform):
    NAME = "中国继续教育 EL"
    CODE = "CELA"
    BASE = "https://www.cela.gov.cn"
    SUPPORTED = False
    EXE_FALLBACK = True

    def login(self):
        r = self.session.get(self.BASE + "/home/default?")
        m = re.search(r'name="params"[^>]*value="([^"]+)"', r.text)
        params = m.group(1) if m else ""
        # 验证码
        r = self.session.get(self.BASE + "/home/captcha")
        code = _ocr_text(r.content, (1, 12))
        # 校验验证码
        self.session.post(self.BASE + "/home/captcha", params={"v": int(time.time())},
                          data={"captcha": code, "account": self.account})
        # AES：key = 时间戳(13位) + 验证码前3位
        ts = str(ms())
        key = (ts + code[:3]).encode()[:16]
        key = key + b"\x00" * (16 - len(key))
        plain = json.dumps({"account": self.account, "password": self.password,
                            "verificationCode": code}, separators=(",", ":"))
        content = aes_ecb_b64(plain, key, urlsafe=False)
        r = self.session.post(self.BASE + "/cas/account/check",
                              params={"v": ts},
                              data={"params": params, "code": code, "content": content},
                              headers={"Accept": "application/json, text/javascript, */*; q=0.01",
                                       "Content-Type": "application/x-www-form-urlencoded"})
        try:
            j = r.json()
            data = j.get("data")
            if isinstance(data, str):
                self.session.set_cookie("cela#sso#logged", data)
                # 三段 302
                p = self.session.get(self.BASE + "/cas/account/login/process/" + data,
                                     allow_redirects=False)
                loc = p.headers.get("Location")
                if loc:
                    p2 = self.session.get(loc, allow_redirects=False)
                    loc2 = p2.headers.get("Location")
                    if loc2:
                        self.session.get(loc2, allow_redirects=False)
            ok = data is not None
        except Exception:
            ok = False
        self.log("登录结果: %s (验证码=%s)" % ("成功" if ok else r.text[:80], code))
        return ok

    def courses(self):
        return []

    def study(self, course):
        self.log("cela 课程/进度接口在原作者源码中不完整，暂仅支持登录验证", "yellow")


class Mooc(BasePlatform):
    NAME = "中国大学MOOC"
    CODE = "MOOC"

    def login(self):
        self.log("icourse163 登录依赖 MS4+RSA+VDF 复杂算法链（原作者源码缺失辅助函数），暂不支持自动登录", "red")
        return False

    def courses(self):
        return []

    def study(self, course):
        pass


class ZhiHuiShu(BasePlatform):
    NAME = "智慧树"
    CODE = "ZHIHUISHU"
    SUPPORTED = False
    EXE_FALLBACK = True

    def login(self):
        # 仅扫码登录可用
        self.log("智慧树仅支持扫码登录（账号密码在原作者源码中为未完成实现）", "yellow")
        r = self.session.get("https://passport.zhihuishu.com/qrCodeLogin/getLoginQrImg",
                             headers={"Host": "passport.zhihuishu.com"})
        try:
            j = r.json()
            img = j.get("img") or ""
            qr_token = j.get("qrToken") or ""
            if img:
                if img.startswith("data:image"):
                    img = img.split(",", 1)[1]
                path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "assets", "code", "zhihuishu_qr.png")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(base64.b64decode(img))
                self.log("二维码已保存: %s（请用智慧树APP扫码）" % path, "cyan")
            self.qr_token = qr_token
            return bool(qr_token)
        except Exception:
            return False

    def courses(self):
        return []

    def study(self, course):
        self.log("智慧树课程/进度接口在原作者源码中缺失", "yellow")


class Gongxue(BasePlatform):
    NAME = "工学云(实习签到)"
    CODE = "GONGXUE"
    SUPPORTED = False
    EXE_FALLBACK = True

    def login(self):
        self.log("工学云为实习签到模块（非刷课），核心方法在原作者源码中缺失，暂不支持", "yellow")
        return False

    def courses(self):
        return []

    def study(self, course):
        pass


class Canghui(BasePlatform):
    """仓辉 —— 原作者未支持。多数为英华(星汉)套壳，复用英华接口。
    需配置 url 指向学校站点。"""
    NAME = "仓辉"
    CODE = "CANGHUI"
    SUPPORTED = False
    EXE_FALLBACK = True

    def __init__(self, user, session=None):
        super(Canghui, self).__init__(user, session)
        self.pre = self.url.rstrip("/")

    def login(self):
        if not self.pre:
            self.log("仓辉为英华套壳，请在 url 填写学校站点地址", "red")
            return False
        r = self.session.post(self.pre + "/api/login.json",
                              data={"username": self.account, "password": self.password},
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.log("仓辉(英华套壳)登录响应: %s" % r.text[:100])
        try:
            j = r.json()
            return bool(j.get("success") or j.get("code") in (0, 200) or r.status_code == 200)
        except Exception:
            return False

    def courses(self):
        return []

    def study(self, course):
        self.log("仓辉课程接口未知（原作者未支持），仅做登录验证", "yellow")
