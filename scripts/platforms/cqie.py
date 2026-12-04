# -*- coding: utf-8 -*-
"""重庆工程学院 CQIE —— 参照 yatori-go-core/api/cqie 移植。
登录：SM4-ECB 加密账号密码 -> hex；验证码用 ddddocr；token=data.access_token。
"""
import uuid
import time
import json
from datetime import datetime
from .common import BasePlatform, cqie_encrypt_hex

try:
    import ddddocr
except Exception:
    ddddocr = None


class Cqie(BasePlatform):
    NAME = "重庆工程学院"
    CODE = "CQIE"
    BASE = "https://study.cqie.edu.cn/gateway"

    def __init__(self, user, session=None):
        super(Cqie, self).__init__(user, session)
        self.token = ""
        self.captcha_uuid = ""
        self.ocr = None

    def _hdr(self, auth=True):
        h = {"User-Agent": "Apifox/1.0.0 (https://apifox.com)",
             "Host": "study.cqie.edu.cn"}
        if auth and self.token:
            h["Authorization"] = self.token
        return h

    def _ocr_code(self, img_bytes):
        if ddddocr is None:
            return ""
        try:
            if self.ocr is None:
                self.ocr = ddddocr.DdddOcr(show_ad=False)
            return self.ocr.classification(img_bytes)
        except Exception:
            return ""

    def login(self):
        for attempt in range(5):
            self.captcha_uuid = str(uuid.uuid4())
            r = self.session.get(self.BASE + "/auth/createCaptcha",
                                 params={"uuid": self.captcha_uuid},
                                 headers=self._hdr(auth=False))
            code = self._ocr_code(r.content)
            if not code:
                self.log("验证码识别不可用（需 ddddocr）", "yellow")
            body = {
                "account": cqie_encrypt_hex(self.account),
                "password": cqie_encrypt_hex(self.password),
                "code": code,
                "status": 0,
                "uuid": self.captcha_uuid,
                "student": True,
            }
            r = self.session.post(self.BASE + "/auth/login", json=body,
                                  headers=self._hdr(auth=False))
            try:
                j = r.json()
            except Exception:
                j = {}
            if j.get("code") == 200:
                self.token = (j.get("data") or {}).get("access_token") or ""
                if self.token:
                    self.session.set_cookie("Authorization", self.token)
                self.log("登录成功", "green")
                return True
            self.log("登录失败(%d): %s" % (attempt + 1, j.get("msg") or r.text[:80]), "yellow")
        return False

    def courses(self):
        r = self.session.post(self.BASE + "/frequent/orgStudent/pagedMyCourse",
                              json={"filters": {"courseNature": "", "name": "", "schoolYear": "",
                                                "studentId": "", "term": "", "majorId": ""},
                                    "pageIndex": 1, "pageSize": 200},
                              headers=self._hdr())
        try:
            records = (r.json().get("data") or {}).get("records") or []
        except Exception:
            return []
        out = []
        for c in records:
            cid = str(c.get("id") or "")
            if cid:
                out.append({"id": cid, "name": c.get("name") or cid, "raw": c})
        return out

    def study(self, course):
        name, cid = course["name"], course["id"]
        if self.include and name not in self.include and cid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始课程：%s（CQIE 需账号内具体班级参数，执行基础流程）" % name, "cyan")
        self.log("提示：CQIE 完整学时提交依赖班级/专业参数，当前账号为空账号可能无法提交", "yellow")
