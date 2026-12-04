# -*- coding: utf-8 -*-
"""随行课堂 WELEARN —— 参照 yatori-go-core/api/welearn 移植。
登录：时间戳异或+hex+base64 加密密码 -> SSO 三步回调建立会话。
"""
import re
import json
import base64
import time
import random
import urllib.parse
from .common import BasePlatform, Session, ms, rand_nocache, parallel_map

RTURL = ("%2Fconnect%2Fauthorize%2Fcallback%3Fclient_id%3Dwelearn_web"
         "%26redirect_uri%3Dhttps%253A%252F%252Fwelearn.sflep.com%252Fsignin-sflep"
         "%26response_type%3Dcode%26scope%3Dopenid%2520profile%2520email%2520phone%2520address"
         "%26code_challenge%3Dp18_2UckWpdGfknVKQp6Ang64zAYH6__0Z8eQu2uuZE"
         "%26code_challenge_method%3DS256"
         "%26state%3DOpenIdConnect.AuthenticationProperties%253DBhc1Qn6lYFZrxO_KhC7UzXZTYACtsAnIVT0PgzDlhtuxIXeSFLwXaNbthEeuwSCbzvhrw2wECCxFTq8tbd7k2OFPfH0_TCnMkuh8oBFmlhEsZ3ZXUYecidfT2h2YpAyAoaBaXfpuQj2SGCIEW3KVRYpnljmx-mso97xCbjz72URywiBJRMqDS9TqY-0vaviUIH1X72u_phfuiBdbR1s-WOyUj21KAPdNPJXi1nQtUd-hRoeI53WBTrv2EC0U4SNFvhivPgE6YseB2fdYbPv4u0NiFeHPD3EBQyqE_iUVI1QrGPG3VvhD5xs8odx21WncybewKIuTQpH3MAfJkTmDeQ"
         "%26x-client-SKU%3DID_NET472%26x-client-ver%3D6.32.1.0")
STATE = ("OpenIdConnect.AuthenticationProperties=Bhc1Qn6lYFZrxO_KhC7UzXZTYACtsAnIVT0PgzDlhtuxIXeSFLwXaNbthEeuwSCbzvhrw2wECCxFTq8tbd7k2OFPfH0_TCnMkuh8oBFmlhEsZ3ZXUYecidfT2h2YpAyAoaBaXfpuQj2SGCIEW3KVRYpnljmx-mso97xCbjz72URywiBJRMqDS9TqY-0vaviUIH1X72u_phfuiBdbR1s-WOyUj21KAPdNPJXi1nQtUd-hRoeI53WBTrv2EC0U4SNFvhivPgE6YseB2fdYbPv4u0NiFeHPD3EBQyqE_iUVI1QrGPG3VvhD5xs8odx21WncybewKIuTQpH3MAfJkTmDeQ")


def gen_cipher(password):
    """对齐 GenerateCipherText：返回 (base64密文, ts)"""
    t0 = ms()
    v = (t0 >> 16) & 0xFF
    for b in password.encode("utf-8"):
        v ^= b
    t1 = (t0 // 100) * 100 + (v % 100)
    s = "%d*%s" % (t1, password.encode("utf-8").hex())
    return base64.b64encode(s.encode()).decode(), t1


class WeLearn(BasePlatform):
    NAME = "随行课堂"
    CODE = "WELEARN"

    def __init__(self, user, session=None):
        super(WeLearn, self).__init__(user, session)
        self.uid = ""
        self.classid = ""

    def login(self):
        s = self.session
        ge, ts = gen_cipher(self.password)
        # 原作者把 rturl 作为已编码字面量直接拼接，不能再被 requests 二次编码
        payload = ("rturl=" + RTURL + "&account=" + self.account +
                   "&pwd=" + ge + "&ts=" + str(ts))
        r = s.post("https://sso.sflep.com/idsvr/account/login",
                   data=payload,
                   headers={"Content-Type": "application/x-www-form-urlencoded",
                            "Host": "sso.sflep.com"},
                   allow_redirects=True)
        body = r.text
        self.log("登录响应: %s" % body[:120])
        # 成功时 data 为 SSO 回调地址；失败时 code=-1
        login_ok = False
        try:
            j = r.json()
            login_ok = bool(j.get("data")) or j.get("code") in (0, 200) or j.get("msg") == "OK"
        except Exception:
            login_ok = ("OK" in body)
        if not login_ok:
            self.log("登录失败: %s" % body[:120], "red")
            return False
        # 三步 SSO 回调（禁用自动跳转，手动跟随 Location）
        params = {
            "client_id": "welearn_web",
            "redirect_uri": "https://welearn.sflep.com/signin-sflep",
            "response_type": "code",
            "scope": "openid profile email phone address",
            "code_challenge": "p18_2UckWpdGfknVKQp6Ang64zAYH6__0Z8eQu2uuZE",
            "code_challenge_method": "S256",
            "state": STATE,
            "x-client-SKU": "ID_NET472",
            "x-client-ver": "6.32.1.0",
        }
        cb = "https://sso.sflep.com/idsvr/connect/authorize/callback?" + urllib.parse.urlencode(params)
        hdr = {"Referer": "https://sso.sflep.com/idsvr/login.html",
               "Origin": "https://sso.sflep.com"}
        try:
            r1 = s.get(cb, headers=hdr, allow_redirects=False)
            loc = r1.headers.get("Location")
            if loc:
                if loc.startswith("/"):
                    loc = "https://sso.sflep.com" + loc
                s.get(loc, headers=hdr, allow_redirects=False)
        except Exception as e:
            self.log("SSO 回调警告: %s" % e, "yellow")
        try:
            s.get("https://welearn.sflep.com/user/loginredirect.aspx",
                  headers=hdr, allow_redirects=False)
        except Exception:
            pass
        # 验证：拉课程列表
        r = self._course_list_raw()
        return r is not None

    def _course_list_raw(self):
        r = self.session.get(
            "https://welearn.sflep.com/ajax/authCourse.aspx?action=gmc&nocache=" + rand_nocache(),
            headers={"Accept": "application/json, text/javascript, */*; q=0.01",
                     "Referer": "https://welearn.sflep.com/student/index.aspx"})
        try:
            return r.json()
        except Exception:
            return None

    def courses(self):
        data = self._course_list_raw()
        if not data:
            return []
        clist = data.get("clist") or []
        out = []
        for c in clist:
            cid = str(c.get("cid") or "")
            if not cid:
                continue
            out.append({"id": cid, "name": c.get("name") or cid,
                        "raw": c, "per": c.get("per")})
        return out

    def _load_course_info(self, cid):
        r = self.session.get("https://welearn.sflep.com/student/course_info.aspx?cid=" + cid,
                             headers={"Referer": "https://welearn.sflep.com/student/index.aspx"})
        html = r.text
        m_uid = re.search(r'"uid":\s*(\d+)', html)
        m_cls = re.search(r'classid=(\d+)', html)
        self.uid = m_uid.group(1) if m_uid else ""
        self.classid = m_cls.group(1) if m_cls else ""
        return self.uid, self.classid

    def chapters(self, cid):
        self._load_course_info(cid)
        if not self.uid or not self.classid:
            return []
        params = {"action": "courseunits", "cid": cid, "stuid": self.uid,
                  "classid": self.classid, "nocache": rand_nocache()}
        r = self.session.get("https://welearn.sflep.com/ajax/StudyStat.aspx?" + urllib.parse.urlencode(params))
        try:
            data = r.json()
        except Exception:
            return []
        units = data.get("info") or []
        out = []
        for idx, u in enumerate(units):
            out.append({"idx": idx, "id": u.get("id"), "name": u.get("name"),
                        "visible": str(u.get("visible")).lower() == "true"})
        return out

    def leaves(self, cid, unit_idx):
        params = {"action": "scoLeaves", "cid": cid, "stuid": self.uid,
                  "unitidx": str(unit_idx), "classid": self.classid,
                  "nocache": rand_nocache()}
        r = self.session.get("https://welearn.sflep.com/ajax/StudyStat.aspx?" + urllib.parse.urlencode(params))
        try:
            data = r.json()
        except Exception:
            return []
        return data.get("info") or []

    def _sco_post(self, action, cid, scoid, extra=None):
        data = {"cid": cid, "scoid": str(scoid), "uid": self.uid, "nocache": rand_nocache()}
        if extra:
            data.update(extra)
        return self.session.post("https://welearn.sflep.com/Ajax/SCO.aspx?uid=" + self.uid,
                                 data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "Referer": "https://welearn.sflep.com/Student/StudyCourse.aspx?cid=%s&classid=%s&sco=%s" % (cid, self.classid, scoid)})

    def _submit_leaf(self, cid, leaf):
        """完成单个任务点（对齐原作者单次提交即完成，天然 fast）。返回 True/False。"""
        scoid = leaf.get("id")
        if not scoid:
            return False
        if str(leaf.get("iscomplete")) in ("1", "true", "True"):
            return True  # 已完成
        # 直接完成任务点：setscoinfo，失败则 savescoinfo160928
        crate = leaf.get("crate") or "100"
        js = ("{\"cmi\":{\"completion_status\":\"completed\",\"interactions\":[],\"launch_data\":\"\","
              "\"progress_measure\":\"1\",\"score\":{\"scaled\":\"%s\",\"raw\":\"100\"},"
              "\"session_time\":\"0\",\"success_status\":\"unknown\",\"total_time\":\"0\",\"mode\":\"normal\"},"
              "\"adl\":{\"data\":[]},\"cci\":{\"data\":[],\"service\":{\"dictionary\":{\"headword\":\"\",\"short_cuts\":\"\"},"
              "\"new_words\":[],\"notes\":[],\"writing_marking\":[],\"record\":{\"files\":[]},"
              "\"play\":{\"offline_media_id\":\"9999\"}},\"retry_count\":\"0\",\"submit_time\":\"\"}}[INTERACTIONINFO]" % crate)
        r = self._sco_post("setscoinfo", cid, scoid, {"data": js, "isend": "False"})
        ret = None
        try:
            ret = r.json().get("ret")
        except Exception:
            pass
        if ret != 0:
            self._sco_post("savescoinfo160928", cid, scoid,
                           {"progress": "100", "crate": crate, "status": "unknown",
                            "cstatus": "completed", "trycount": "0"})
        self.log("  完成任务点 %s" % (leaf.get("name") or scoid))
        return True

    def study(self, course):
        cid = course["id"]
        name = course["name"]
        # 只刷 includeCourses 指定的课程
        if self.include and name not in self.include and cid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始课程：%s" % name, "cyan")
        units = self.chapters(cid)
        # 先串行收集所有未完成的任务点（章节/叶子接口不宜并发）
        todo = []
        total = 0
        for u in units:
            if not u["visible"]:
                continue
            for leaf in self.leaves(cid, u["idx"]):
                if not leaf.get("id"):
                    continue
                total += 1
                if str(leaf.get("iscomplete")) in ("1", "true", "True"):
                    continue
                todo.append(leaf)
        # 多任务点并发提交（cxnode<=1 时自动退化为串行）
        def do_one(leaf):
            worker = self.spawn()
            return worker._submit_leaf(cid, leaf)
        results = parallel_map(todo, do_one, self.cxnode, log_fn=self.log)
        done = sum(1 for r in results if r) + (total - len(todo))
        self.log("课程 %s 完成 %d/%d（%s）"
                 % (name, done, total,
                    "%d 并发" % self.cxnode if self.cxnode > 1 else "串行"), "green")
