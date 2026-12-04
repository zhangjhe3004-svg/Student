# -*- coding: utf-8 -*-
"""中国大学MOOC(职教) TTCDW —— 参照 yatori-go-core/api/ttcdw 移植。
登录：小写 MD5 密码 -> cookie(u-token 等)；进度 study/progress。
"""
import urllib.parse
from .common import BasePlatform, md5_hex, ms


class Ttcdw(BasePlatform):
    NAME = "TTCDW"
    CODE = "TTCDW"
    BASE = "https://www.ttcdw.cn"

    def _hdr(self):
        h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0.0.0",
             "x-requested-with": "XMLHttpRequest"}
        return h

    def login(self):
        form = {
            "username": self.account,
            "password": md5_hex(self.password),
            "platformId": "13145854983311",
            "key": "1f0280d0-a000-43b4-8968-aca3a7180b65",
            "service": "https://www.ttcdw.cn",
        }
        url = self.BASE + "/p/uc/userLogin?type=0&pageType=login&service=https%3A%2F%2Fwww.ttcdw.cn"
        r = self.session.post(url, data=form, headers=self._hdr())
        try:
            ok = bool(r.json().get("success"))
        except Exception:
            ok = False
        self.log("登录结果: %s" % ("成功" if ok else r.text[:100]))
        return ok

    def courses(self):
        r = self.session.get(self.BASE + "/m/open/app/v1/memProject/list",
                             params={"state": 1, "pageNum": 1, "pageSize": 100},
                             headers=self._hdr())
        try:
            data = r.json().get("data") or []
        except Exception:
            return []
        out = []
        for c in data:
            pid = str(c.get("courseProjectId") or "")
            if pid:
                out.append({"id": pid, "name": c.get("name") or pid,
                            "classId": c.get("classId"), "raw": c})
        return out

    def study(self, course):
        name, pid = course["name"], course["id"]
        if self.include and name not in self.include and pid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始项目：%s（TTCDW 项目结构需逐级展开，执行基础流程）" % name, "cyan")
        # 取 segmented 列表，仅做可读性验证
        try:
            r = self.session.get(
                self.BASE + "/m/open/app/v2/member/project/%s/segment" % pid,
                params={"classId": course.get("classId") or ""}, headers=self._hdr())
            segs = r.json().get("data") or []
            self.log("  项目含 %d 个分段" % len(segs))
        except Exception as e:
            self.log("  拉取分段失败: %s" % e, "yellow")
