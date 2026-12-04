# -*- coding: utf-8 -*-
"""码上研训 KETANGX —— 参照 yatori-go-core/api/ketangx 移植。
登录：base64(账号/密码)；课程/章节为 HTML(goquery->bs4)；进度 SetDuration。
"""
import re
import base64
from .common import BasePlatform, ms, parallel_map

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None


def b64(s):
    return base64.b64encode(str(s).encode()).decode()


class Ketangx(BasePlatform):
    NAME = "码上研训"
    CODE = "KETANGX"

    def login(self):
        data = {"userAccount": b64(self.account), "password": b64(self.password), "returnUrl": ""}
        r = self.session.post("https://www.ketangx.cn/Login/AccLogin", data=data,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            j = r.json()
        except Exception:
            j = {}
        ok = bool(j.get("Success"))
        if ok:
            r2 = self.session.get("https://www.ketangx.cn/Comment/MyInfo?topicType=2")
            try:
                info = r2.json()
                self.user_id = str(info.get("Id") or info.get("UserId") or "")
            except Exception:
                self.user_id = ""
        self.log("登录结果: %s" % ("成功" if ok else r.text[:100]))
        return ok

    def courses(self):
        data = {"actType": "2", "actStart": "", "actClose": "", "formId": "",
                "classId": "", "actKey": "", "actState": "", "timeId": str(ms())}
        r = self.session.post("https://www.ketangx.cn/Activity/Query", data=data,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
        out = []
        if BeautifulSoup is None:
            return out
        soup = BeautifulSoup(r.text, "html.parser")
        for div in soup.select("div.course-history"):
            aid = div.get("activityid") or ""
            title = div.get("title") or ""
            if aid:
                out.append({"id": aid, "name": title})
        return out

    def _sections(self, aid):
        url = "https://www.ketangx.cn/DoAct/ActIndex/%s?_=%d" % (aid, ms())
        r = self.session.get(url, headers={"Referer": "https://www.ketangx.cn/"})
        out = []
        if BeautifulSoup is None:
            return out
        soup = BeautifulSoup(r.text, "html.parser")
        for li in soup.select("li[sectli]"):
            sid = li.get("sectli") or ""
            title_tag = li.select_one("div.leftNodeItemInfo-tit")
            type_tag = li.select_one("div.wis-iconActive-tit")
            typ = type_tag.get_text(strip=True) if type_tag else ""
            if typ not in ("视频", "文档"):
                continue
            icon = li.select_one("img.iconNodeStatus")
            done = bool(icon and "WanCheng" in (icon.get("src") or ""))
            out.append({"id": sid, "name": title_tag.get_text(strip=True) if title_tag else sid,
                        "done": done})
        return out

    def _submit_section(self, sec):
        """完成单个任务点（单次提交即完成，天然 fast）。"""
        sid = sec["id"]
        # 标记任务点
        self.session.get("https://www.ketangx.cn/DoAct/GetSection?id=%s&_=%d" % (sid, ms()),
                         headers={"Referer": "https://www.ketangx.cn/"})
        # 完成任务点（保留原项目 Duraion 拼写错误）
        form = {
            "studyData%5BSectId%5D": sid,
            "studyData%5BUserId%5D": getattr(self, "user_id", ""),
            "studyData%5BStudyTime%5D": "114514",
            "studyData%5BDuraion%5D": "114514",
        }
        self.session.post("https://www.ketangx.cn/Common/SetDuration", data=form,
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.log("  完成 %s" % sec["name"])
        return True

    def study(self, course):
        name, aid = course["name"], course["id"]
        if self.include and name not in self.include and aid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始课程：%s" % name, "cyan")
        secs = self._sections(aid)
        todo = [s for s in secs if not s["done"]]
        def do_one(sec):
            worker = self.spawn()
            return worker._submit_section(sec)
        results = parallel_map(todo, do_one, self.cxnode, log_fn=self.log)
        done = sum(1 for r in results if r)
        self.log("课程 %s 完成 %d/%d（%s）"
                 % (name, done, len(secs),
                    "%d 并发" % self.cxnode if self.cxnode > 1 else "串行"), "green")
