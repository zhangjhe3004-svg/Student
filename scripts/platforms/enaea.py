# -*- coding: utf-8 -*-
"""中国教育干部网络学院 ENAAE(学习公社) —— 参照 yatori-go-core/api/enaea 移植。
登录：大写 MD5 密码 -> passport 登录 -> Set-Cookie ASUSS。
"""
import re
import urllib.parse
from .common import BasePlatform, md5_hex, ms, parallel_map


class Enaea(BasePlatform):
    NAME = "学习公社(ENAAE)"
    CODE = "ENAAE"

    def _get(self, url, **kw):
        # 所有请求都要带 ASUSS Cookie
        ck = dict(self.session.cookies)
        if self.session.cookies.get("ASUSS"):
            ck["ASUSS"] = self.session.cookies["ASUSS"]
        return self.session.get(url, cookies=ck, **kw)

    def login(self):
        t = str(ms())
        url = ("https://passport.enaea.edu.cn/login.do?ajax=true&jsonp=ablesky_%s"
               "&j_username=%s&j_password=%s&_acegi_security_remember_me=false&_=%s" %
               (t, urllib.parse.quote(self.account), md5_hex(self.password, upper=True), t))
        r = self.session.get(url, headers={"Referer": "https://study.enaea.edu.cn/login.do",
                                           "Host": "passport.enaea.edu.cn"})
        body = r.text
        asuss = self.session.cookies.get("ASUSS")
        if not asuss:
            self.session.set_cookie("ASUSS", "")  # 占位
        ok = ("用户名或密码错误" not in body) and ('"success":true' in body or "success" in body and "false" not in body or asuss)
        self.log("登录响应: %s" % body[:100])
        return bool(ok or asuss)

    def courses(self):
        url = ("https://study.enaea.edu.cn/assessment.do?action=getMyCircleCourses"
               "&start=0&limit=200&isFinished=false&_=%d" % ms())
        r = self._get(url)
        try:
            data = r.json()
        except Exception:
            return []
        lst = (data.get("result") or {}).get("list") or []
        out = []
        for c in lst:
            cid = str(c.get("circleId") or "")
            if not cid:
                continue
            out.append({"id": cid, "name": c.get("circleNameShort") or c.get("circleName") or cid,
                        "raw": c})
        return out

    def _syllabus(self, circle_id):
        url = ("https://study.enaea.edu.cn/circleIndexRedirect.do?action=toCircleIndex"
               "&circleId=%s&ct=%d" % (circle_id, ms()))
        r = self._get(url)
        m = re.search(r'syllabusId=([^&"\']+)', r.text)
        return m.group(1) if m else ""

    def chapters(self, course):
        circle_id = course["id"]
        syllabus = self._syllabus(circle_id)
        url = ("https://study.enaea.edu.cn/circleIndex.do?action=getMyClass&start=0&limit=200"
               "&isCompleted=&circleId=%s&syllabusId=%s&categoryRemark=all&_=%d" %
               (circle_id, syllabus, ms()))
        r = self._get(url)
        try:
            data = r.json()
        except Exception:
            return []
        lst = (data.get("result") or {}).get("list") or []
        out = []
        for c in lst:
            dto = c.get("studyCenterDTO") or {}
            cid = str(dto.get("courseId") or "")
            if not cid:
                continue
            out.append({"courseId": cid, "circleId": circle_id,
                        "name": dto.get("courseTitle") or cid,
                        "progress": dto.get("studyProgress")})
        return out

    def _content_list(self, course_id, circle_id):
        url = ("https://study.enaea.edu.cn/course.do?action=getCourseContentList"
               "&courseId=%s&circleId=%s&_=%d" % (course_id, circle_id, ms()))
        r = self._get(url)
        try:
            data = r.json()
        except Exception:
            return []
        return (data.get("result") or {}).get("list") or []

    def _submit_content(self, cid, circle, v):
        """完成单个学时任务点（单次提交即完成，天然 fast）。"""
        vid = v.get("id")
        if not vid:
            return False
        # 打点取 SCFUCKP 动态 cookie
        stat_url = ("https://study.enaea.edu.cn/course.do?action=statisticForCCVideo"
                    "&courseId=%s&coursecontentId=%s&circleId=%s&_=%d" %
                    (cid, vid, circle, ms()))
        self._get(stat_url)
        # 提交学时
        form = {"id": str(vid), "circleId": circle, "ct": str(ms()), "finish": "false"}
        self.session.post("https://study.enaea.edu.cn/studyLog.do", data=form,
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.log("  提交学时 %s" % (v.get("filename") or vid))
        return True

    def study(self, course):
        name = course["name"]
        if self.include and name not in self.include and course["id"] not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始项目：%s" % name, "cyan")
        for sub in self.chapters(course):
            cid, circle = sub["courseId"], sub["circleId"]
            contents = self._content_list(cid, circle)
            def do_one(v):
                worker = self.spawn()
                return worker._submit_content(cid, circle, v)
            results = parallel_map(contents, do_one, self.cxnode, log_fn=self.log)
            done = sum(1 for r in results if r)
            self.log("课程 %s 完成 %d 个任务点（%s）"
                     % (sub["name"], done,
                        "%d 并发" % self.cxnode if self.cxnode > 1 else "串行"), "green")
