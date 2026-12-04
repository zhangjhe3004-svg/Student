# -*- coding: utf-8 -*-
"""智慧职教 ICVE —— 参照 yatori-go-core/api/icve 完整移植。
账号密码登录走腾讯云点选验证码自动识别（tencentCollect.exe + tencentPowSolve.exe + ddddocr）；
也兼容 Cookie 登录（password 为 cookie 串时）。
"""
import os
import re
import io
import json
import time
import base64
import subprocess
import urllib.parse
from .common import BasePlatform, Session, cookies_to_dict, HERE

ASSETS = os.path.join(HERE, "assets")
UA_QCLOUD = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0")

try:
    import ddddocr
except Exception:
    ddddocr = None


class Icve(BasePlatform):
    NAME = "智慧职教"
    CODE = "ICVE"

    def __init__(self, user, session=None):
        super(Icve, self).__init__(user, session)
        self.token = ""
        self.zyk_token = ""
        self.user_id = ""
        self.is_cookie = len(self.password) >= 50 and ("=" in self.password or ";" in self.password)

    # ---------- 验证码 ----------
    def _pull_aid(self):
        r = self.session.post("https://sso.icve.com.cn/prod-api/captcha/encrypt",
                              headers={"User-Agent": UA_QCLOUD, "Host": "sso.icve.com.cn"})
        try:
            return r.json().get("data") or ""
        except Exception:
            m = re.search(r'"data"\s*:\s*"([^"]+)"', r.text)
            return m.group(1) if m else ""

    def _pull_ver_data(self):
        aid_enc = self._pull_aid()
        ua = base64.b64encode(UA_QCLOUD.encode()).decode()
        ua = urllib.parse.quote(urllib.parse.quote(ua))
        # 严格照抄原作者：entry_url/js 均为双重编码（%253A%252F%252F / %252F）
        url = ("https://turing.captcha.qcloud.com/cap_union_prehandle?"
               "aid=196632980&protocol=https&accver=1&showtype=popup&ua=" + ua +
               "&noheader=1&fb=1&aged=0&enableAged=0&enableDarkMode=0&grayscale=1&clientype=2"
               "&aidEncrypted=" + str(aid_enc) +
               "&cap_cd=&uid=&lang=zh-cn&entry_url=https%253A%252F%252Fsso.icve.com.cn%252Fsso%252Fauth"
               "&elder_captcha=0&js=%252FtgJCap.977ef8c3.js&login_appid=&wb=1&subsid=3"
               "&callback=_aq_55600&sess=")
        r = self.session.get(url, headers={"User-Agent": UA_QCLOUD,
                                            "Host": "turing.captcha.qcloud.com"})
        m = re.search(r"\(([\w\W]*)\)", r.text)
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except Exception:
            return None

    def _ocr_click(self, instruction, img_bytes):
        """腾讯点选验证码：instruction 形如 '请依次点击：倡 标 睬'。
        用 ddddocr det 找候选框 + OCR 逐框识别汉字，生成按提示顺序排列的坐标。"""
        if ddddocr is None:
            return ""
        import io as _io
        from PIL import Image as _Image
        try:
            det_engine = ddddocr.DdddOcr(det=True, show_ad=False)
            ocr_engine = ddddocr.DdddOcr(show_ad=False)
            boxes = det_engine.detection(img_bytes)
            im = _Image.open(_io.BytesIO(img_bytes)).convert("RGB")
        except Exception:
            return ""
        # 提取要点文字
        words = ""
        if "：" in instruction:
            words = instruction.split("：", 1)[1].strip()
        elif ":" in instruction:
            words = instruction.split(":", 1)[1].strip()
        target = re.sub(r"\s", "", words)
        # 逐框 OCR
        labels = []
        for b in boxes:
            x1, y1, x2, y2 = b[0], b[1], b[2], b[3]
            try:
                crop = im.crop((x1, y1, x2, y2))
                buf = _io.BytesIO()
                crop.save(buf, format="PNG")
                txt = ocr_engine.classification(buf.getvalue()) or ""
            except Exception:
                txt = ""
            labels.append((b, txt))
        results = []
        used = set()
        for i, ch in enumerate(target):
            best = None
            for idx, (b, txt) in enumerate(labels):
                if idx in used:
                    continue
                if ch in txt:  # 识别文本包含目标字
                    best = (idx, b)
                    break
            if best is None:
                # 未精确匹配，按顺序取一个未用框（依赖重试碰运气）
                for idx, (b, txt) in enumerate(labels):
                    if idx not in used:
                        best = (idx, b)
                        break
            if best is None:
                return ""
            idx, b = best
            used.add(idx)
            cx = (b[0] + b[2]) // 2 - 10
            cy = (b[1] + b[3]) // 2 - 8
            results.append('{"elem_id":%d,"type":"DynAnswerType_POS","data":"%d,%d"}' %
                           (i + 1, cx, cy))
        if len(results) != len(target):
            return ""
        return "[" + ",".join(results) + "]"

    def _pass_captcha(self):
        for attempt in range(10):
            data = self._pull_ver_data()
            if not data:
                continue
            inner = data.get("data") or {}
            dyn = inner.get("dyn_show_info") or {}
            instruction = dyn.get("instruction") or ""
            if not instruction:
                continue
            img_url = (dyn.get("bg_elem_cfg") or {}).get("img_url") or ""
            if not img_url:
                continue
            r = self.session.get("https://turing.captcha.qcloud.com" + img_url,
                                 headers={"User-Agent": UA_QCLOUD,
                                          "Host": "turing.captcha.qcloud.com"})
            pos_data = self._ocr_click(instruction, r.content)
            if not pos_data or pos_data == "[]":
                self.log("验证码点选识别失败（需 ddddocr），重试", "yellow")
                continue
            # 拉 VM js
            tdc = (inner.get("comm_captcha_cfg") or {}).get("tdc_path") or ""
            vm = self.session.get("https://turing.captcha.qcloud.com" + tdc,
                                  headers={"User-Agent": UA_QCLOUD,
                                           "Host": "turing.captcha.qcloud.com"}).text
            vm_path = os.path.join(ASSETS, "tencentVM1.js")
            with io.open(vm_path, "w", encoding="utf-8") as f:
                f.write(vm)
            m = re.search(r"(?s)window\.([A-Za-z0-9_$]+)\s*=\s*(?:'([^']*)'|\"([^\"]*)\")", vm)
            eks = (m.group(2) or m.group(3)) if m else ""
            # collect
            try:
                collect = subprocess.check_output([os.path.join(ASSETS, "tencentCollect.exe"),
                                                   vm_path], timeout=60).decode("utf-8", "ignore").replace("\n", "")
            except Exception as e:
                self.log("collect 失败: %s" % e, "red")
                continue
            # pow
            pow_cfg = (inner.get("comm_captcha_cfg") or {}).get("pow_cfg") or {}
            try:
                pow_out = subprocess.check_output([os.path.join(ASSETS, "tencentPowSolve.exe"),
                                                   str(pow_cfg.get("prefix", "")),
                                                   str(pow_cfg.get("md5", "")), "30"],
                                                  timeout=60).decode("utf-8", "ignore")
                pow_arr = json.loads(pow_out)
                pow_answer, pow_time = pow_arr[0], pow_arr[1]
            except Exception as e:
                self.log("pow 失败: %s" % e, "red")
                continue
            sess = data.get("sess") or ""
            payload = {
                "collect": collect, "tlg": str(len(collect)), "eks": eks,
                "sess": sess, "ans": pos_data,
                "pow_answer": pow_answer, "pow_calc_time": pow_time,
            }
            r = self.session.post("https://turing.captcha.qcloud.com/cap_union_new_verify",
                                  data=payload,
                                  headers={"User-Agent": UA_QCLOUD,
                                           "Content-Type": "application/x-www-form-urlencoded",
                                           "Host": "turing.captcha.qcloud.com"})
            try:
                v = r.json()
            except Exception:
                continue
            code = v.get("errorCode")
            if code == "0":
                self.verify_randstr = v.get("randstr", "")
                self.verify_ticket = v.get("ticket", "")
                self.log("验证码通过", "green")
                return True
            self.log("验证码未通过(errorCode=%s)，重试 %d" % (code, attempt + 1), "yellow")
        return False

    # ---------- 浏览器辅助登录（可绕开腾讯云自动化风控）----------
    def browser_login(self):
        """可见 Edge 打开智慧职教登录页，自动填账号密码，用户手动过一次点选验证码，
        登录后程序自动抓取 token 并完成资源库鉴权。需要 playwright + Edge。"""
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            self.log("浏览器辅助登录需要 playwright：pip install playwright", "red")
            return False
        login_url = "https://sso.icve.com.cn/sso/auth"
        token = ""
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=False)
                ctx = browser.new_context(ignore_https_errors=True)
                page = ctx.new_page()
                self.log("打开智慧职教登录页，请在窗口里手动完成验证码登录…", "cyan")
                page.goto(login_url, wait_until="domcontentloaded", timeout=60000)

                def grab():
                    # 1) 直接读 localStorage / cookie 里的 token
                    for key in ("token", "Token", "userToken", "zhzj-Token", "access_token"):
                        try:
                            v = page.evaluate("k => localStorage.getItem(k)", key)
                            if v and len(v) > 20:
                                return v
                        except Exception:
                            pass
                    for ck in ctx.cookies():
                        if ck["name"] in ("token", "zhzj-Token") and len(ck["value"]) > 20:
                            return ck["value"]
                    # 2) 从 sso 域的 XHR 响应里抓 token
                    return ""

                captures = []
                def on_resp(resp):
                    if "userLoginV2" in resp.url or "passLogin" in resp.url:
                        try:
                            j = resp.json()
                            t = (j.get("data") or {}).get("token") or (j.get("data") or {}).get("access_token")
                            if t:
                                captures.append(t)
                        except Exception:
                            pass
                page.on("response", on_resp)

                # 自动填账号密码（若页面有输入框）
                try:
                    page.fill("input[placeholder*='手机'], input[placeholder*='账号'], input[type='tel']", self.account, timeout=5000)
                    page.fill("input[type='password']", self.password, timeout=5000)
                    self.log("已自动填入账号密码，请手动点击登录并完成验证码", "cyan")
                except Exception:
                    self.log("未能自动填表，请在窗口里手动输入账号密码并登录", "yellow")

                # 等待登录成功：轮询抓 token，最多 5 分钟
                deadline = time.time() + 300
                while time.time() < deadline:
                    token = grab() or (captures[-1] if captures else "")
                    if token:
                        break
                    page.wait_for_timeout(1500)
                # 把浏览器 cookie 同步到引擎会话
                for ck in ctx.cookies():
                    self.session.set_cookie(ck["name"], ck["value"])
                browser.close()
        except Exception as e:
            self.log("浏览器辅助登录异常: %s" % e, "red")
            return False
        if not token:
            self.log("未抓到 token（登录超时或未完成）", "red")
            return False
        self.token = token
        self.session.set_cookie("token", token)
        self.log("浏览器登录成功，token=%s..." % token[:8], "green")
        return self._zyk_init()

    # ---------- 登录 ----------
    def login(self):
        # loginMode: cookie / browser / auto(default)
        mode = str(self.user.get("loginMode") or "auto").lower()
        if self.is_cookie or mode == "cookie":
            ck = cookies_to_dict(self.password)
            for k, v in ck.items():
                self.session.set_cookie(k, v)
            self.token = ck.get("token", "")
            self.log("使用 Cookie 登录（token=%s...）" % self.token[:8], "cyan")
            return self._zyk_init()
        if mode == "browser":
            self.log("使用浏览器辅助登录", "cyan")
            return self.browser_login()

        # 默认 auto：先试纯自动（验证码 + ticket），失败降级到浏览器辅助登录
        if self._pass_captcha():
            body = {"userName": self.account,
                    "randstr": getattr(self, "verify_randstr", ""),
                    "ticket": getattr(self, "verify_ticket", ""),
                    "password": self.password, "type": 1, "webPageSource": 1}
            r = self.session.post("https://sso.icve.com.cn/prod-api/data/userLoginV2", json=body,
                                  headers={"Content-Type": "application/json",
                                           "Host": "sso.icve.com.cn"})
            try:
                j = r.json()
            except Exception:
                j = {}
            if j.get("code") == 200:
                self.token = (j.get("data") or {}).get("token", "")
                self.log("自动登录成功，token=%s..." % self.token[:8], "green")
                self.session.post("https://sso.icve.com.cn/prod-api/user/userEncrypt",
                                  json={"source": "25", "token": self.token},
                                  headers={"Content-Type": "application/json"})
                return self._zyk_init()
            self.log("自动登录未通过业务校验：%s" % (j.get("msg") or r.text[:80]), "yellow")
        else:
            self.log("验证码自动识别连续失败（腾讯点选汉字识别率有限）", "yellow")

        # 降级：浏览器辅助登录（用户手动点一次验证码，规避自动化风控）
        self.log("自动登录受阻，改用浏览器辅助登录：请在弹出的 Edge 窗口里完成验证码登录", "cyan")
        if self.browser_login():
            return True
        self.log("浏览器辅助登录未完成。也可把 zyk.icve.com.cn 登录后 Cookie 串填入 password 字段。", "red")
        return False

    def _zyk_init(self):
        if not self.token:
            return False
        r = self.session.get("https://zyk.icve.com.cn/prod-api/auth/passLogin",
                             params={"token": self.token},
                             headers={"Host": "www.icve.com.cn"})
        try:
            j = r.json()
        except Exception:
            j = {}
        if j.get("code") != 200:
            self.log("资源库鉴权失败: %s" % (j.get("msg") or r.text[:80]), "red")
            return False
        self.zyk_token = (j.get("data") or {}).get("access_token", "")
        r2 = self.session.get("https://zyk.icve.com.cn/prod-api/system/user/getInfo",
                              headers={"Authorization": "Bearer " + self.zyk_token,
                                       "Host": "www.icve.com.cn"})
        try:
            info = r2.json()
            self.user_id = str((info.get("user") or {}).get("userId") or "")
            nick = (info.get("user") or {}).get("nickName") or ""
            self.log("资源库鉴权成功，用户：%s" % nick, "green")
        except Exception:
            pass
        return True

    def courses(self):
        r = self.session.get("https://www.icve.com.cn/prod-api/zyk/myLearn",
                             params={"pageSize": 100, "pageNum": 1, "queryType": 2, "selectType": 1},
                             headers={"Host": "www.icve.com.cn"})
        try:
            rows = (r.json().get("rows") or [])
        except Exception:
            rows = []
        out = []
        for c in rows:
            cid = str(c.get("courseId") or c.get("id") or "")
            if cid:
                out.append({"id": cid, "name": c.get("courseName") or c.get("name") or cid,
                            "raw": c})
        return out

    def study(self, course):
        name, cid = course["name"], course["id"]
        if self.include and name not in self.include and cid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("课程 %s：资源库课程学习（ZYK studyList）" % name, "cyan")
        try:
            r = self.session.get("https://zyk.icve.com.cn/prod-api/teacher/courseContent/studyList",
                                 params={"level": 1},
                                 headers={"Authorization": "Bearer " + self.zyk_token,
                                          "Host": "zyk.icve.com.cn"})
            self.log("  studyList 响应: %s" % r.text[:80])
        except Exception as e:
            self.log("  studyList 失败: %s" % e, "yellow")
