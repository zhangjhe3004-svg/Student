# -*- coding: utf-8 -*-
"""海课科技 HQKJ(ZXCPKS) —— 参照 yatori-go-core/api/haiqikeji 移植。
需要用户配置 url（学校子域，如 https://swxy.haiqikeji.com）。
登录：明文密码；token 直接是响应 data；进度用 study_session 心跳。
"""
import urllib.parse
from .common import BasePlatform, ms, parallel_map


class Hqkj(BasePlatform):
    NAME = "海课科技"
    CODE = "HQKJ"

    def __init__(self, user, session=None):
        super(Hqkj, self).__init__(user, session)
        self.pre = self.url.rstrip("/")
        self.school_id = ""
        self.user_id = ""

    def _hdr(self):
        return {"authorization": self.session.cookies.get("token", ""),
                "User-Agent": "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36"}

    def login(self):
        if not self.pre:
            self.log("缺少 url（学校子域，如 https://swxy.haiqikeji.com）", "red")
            return False
        host = urllib.parse.urlparse(self.pre).hostname or ""
        r = self.session.get(self.pre + "/api/course/selectdomain",
                             params={"domain": host})
        try:
            self.school_id = str(r.json().get("data", {}).get("id") or "")
        except Exception:
            pass
        r = self.session.get(self.pre + "/api/user/login",
                             params={"number": self.account, "password": self.password,
                                     "schoolId": self.school_id},
                             headers={"User-Agent": "Mozilla/5.0 (Linux; Android 10)"})
        try:
            j = r.json()
        except Exception:
            j = {}
        token = j.get("data")
        if isinstance(token, str) and token:
            self.session.set_cookie("token", token)
        ok = j.get("code") == 200 and bool(token)
        if ok:
            r2 = self.session.get(self.pre + "/api/user/yee_student_info", headers=self._hdr())
            try:
                self.user_id = str(r2.json().get("data", {}).get("id") or "")
            except Exception:
                pass
        self.log("登录结果: %s (schoolId=%s)" % ("成功" if ok else r.text[:100], self.school_id))
        return ok

    def courses(self):
        r = self.session.get(self.pre + "/api/user/yee_my_course_list",
                             params={"schoolId": self.school_id, "studentId": self.user_id,
                                     "type": 0, "pageNum": 1, "pageSize": 10000, "_t": ms()},
                             headers=self._hdr())
        try:
            data = r.json().get("data") or []
        except Exception:
            return []
        out = []
        for c in data:
            cid = str(c.get("id") or "")
            if cid:
                out.append({"id": cid, "name": c.get("name") or c.get("courseName") or cid})
        return out

    def _nodes(self, cid):
        r = self.session.get(self.pre + "/api/user/yee_node_select",
                             params={"studentId": self.user_id, "courseId": cid,
                                     "schoolId": self.school_id},
                             headers=self._hdr())
        try:
            return r.json().get("data") or []
        except Exception:
            return []

    def _submit_node(self, cid, n):
        """完成单个视频节点（study_session 心跳，单次即完成，天然 fast）。"""
        nid = str(n.get("id") or "")
        r = self.session.post(self.pre + "/api/user/study_session_start",
                              json={"schoolId": int(self.school_id or 0),
                                    "userId": int(self.user_id or 0),
                                    "nodeId": nid, "courseId": cid,
                                    "terminal": "web"},
                              headers=self._hdr())
        try:
            sid = r.json().get("data")
        except Exception:
            sid = None
        if not sid:
            return False
        self.session.post(self.pre + "/api/user/study_session_heartbeat",
                          json={"sessionId": sid, "progress": "100"}, headers=self._hdr())
        self.session.post(self.pre + "/api/user/study_session_end",
                          json={"sessionId": sid}, headers=self._hdr())
        self.log("  完成节点 %s" % (n.get("name") or nid))
        return True

    def study(self, course):
        cid, name = course["id"], course["name"]
        if self.include and name not in self.include and cid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始课程：%s" % name, "cyan")
        nodes = self._nodes(cid)
        # 先递归收集所有待学习视频节点
        todo = []
        def walk(ns):
            for n in ns:
                if str(n.get("tabVideo")).lower() in ("true", "1") or n.get("videoDuration"):
                    nid = str(n.get("id") or "")
                    if nid and not str(n.get("lock")).lower() in ("true", "1"):
                        todo.append(n)
                children = n.get("children") or []
                if children:
                    walk(children)
        walk(nodes)
        def do_one(n):
            worker = self.spawn()
            return worker._submit_node(cid, n)
        results = parallel_map(todo, do_one, self.cxnode, log_fn=self.log)
        done = sum(1 for r in results if r)
        self.log("课程 %s 完成 %d 个节点（%s）"
                 % (name, done,
                    "%d 并发" % self.cxnode if self.cxnode > 1 else "串行"), "green")
        # 作业/考试自动答题
        try:
            self.do_works(cid, name)
        except Exception as e:
            self.log("  作业处理异常: %s" % e, "yellow")

    # ---------- 作业/考试（HqkjWorkExamApi.go 完整移植）----------
    def _work_req(self, path, params=None, json_body=None):
        url = self.pre + path
        if json_body is not None:
            return self.session.post(url, json=json_body, headers=self._hdr())
        return self.session.get(url, params=params, headers=self._hdr())

    def _find_record_id(self, data):
        """从开考响应里取 recordId（校验非空，不能是 0/null）"""
        candidates = []
        if isinstance(data, dict):
            topics = data.get("workTopics") or data.get("examTopics") or []
            if topics and isinstance(topics[0], dict):
                candidates.append(topics[0].get("recordId"))
            for k in ("recordId", "id"):
                candidates.append(data.get(k))
        for c in candidates:
            s = str(c or "")
            if s and s not in ("0", "null", "None"):
                return s
        return ""

    def _topic_answers(self, topic):
        """从题面提取标答：option.scale>=100 为正确答案"""
        typ = int(topic.get("type") or 0)
        opts = topic.get("option") or topic.get("options") or []
        correct = []
        for o in opts:
            try:
                if int(o.get("scale") or 0) >= 100:
                    correct.append(str(o.get("idx") or ""))
            except Exception:
                pass
        if typ in (1, 3):  # 单选/判断
            correct = correct[:1]
        else:
            correct = list(dict.fromkeys(correct))
        if typ == 4:  # 简答
            return topic.get("referenceAnswer") or "", "text"
        if typ == 5:  # 填空
            ans = topic.get("builtin_text") or correct
            return {"a%d" % (i + 1): a for i, a in enumerate(ans)}, "blank"
        return correct, "choice"

    def _do_exam_set(self, course_id, kind, item, submit):
        """处理一套作业或考试。kind: 'work' / 'exam'"""
        item_id = str(item.get("id") or item.get("workId") or item.get("examId") or "")
        title = item.get("title") or item.get("name") or item_id
        if not item_id:
            return False
        prefix = "yee_course_student_" + kind
        # 详情取 paperId / classId
        detail = self._work_req("/api/user/" + prefix + "_detail",
                                {"schoolId": self.school_id, "studentId": self.user_id,
                                 kind + "Id": item_id, "courseId": course_id,
                                 "title": title})
        try:
            dlist = (detail.json().get("data") or {}).get(kind + "Detail") or []
            d = dlist[0] if dlist else {}
        except Exception:
            d = {}
        paper_id = str(d.get("paperId") or "0")
        class_id = str(d.get("classId") or "")
        # 开考拉题
        start = self._work_req("/api/user/" + prefix + "_start",
                               {"schoolId": self.school_id, "studentId": self.user_id,
                                "courseId": course_id, kind + "Id": item_id,
                                "platform": "pc", "createUserId": self.user_id,
                                "state": 1, "classId": class_id, "paperId": paper_id,
                                "random": "", "randData": "{}", "randNumber": ""})
        try:
            sdata = (start.json().get("data") or {})
        except Exception:
            sdata = {}
        topics = sdata.get(kind + "Topics") or []
        record_id = self._find_record_id(sdata)
        if not record_id:
            self.log("  %s %s 无有效 recordId，跳过" % (kind, title), "yellow")
            return False
        id_key = "workId" if kind == "work" else "examId"
        n = 0
        for t in topics:
            tid = str(t.get("id") or t.get("topicId") or "")
            if not tid:
                continue
            answer, atype = self._topic_answers(t)
            base = {"schoolId": int(self.school_id or 0), "courseId": int(course_id or 0),
                    "userId": int(self.user_id or 0), id_key: int(item_id or 0),
                    "topicId": int(tid or 0), "recordId": int(record_id or 0), "type": int(t.get("type") or 1)}
            suffix = {"choice": "add", "text": "addText", "blank": "addBlank"}[atype]
            body = dict(base)
            body["answer"] = answer
            if atype == "text":
                body["images"] = []
                body["files"] = []
            self._work_req("/api/user/yee_%s_answer_%s" % (kind, suffix), json_body=body)
            n += 1
        if submit:
            self._work_req("/api/user/yee_%s_answer_finish" % kind,
                           {"schoolId": self.school_id, "studentId": self.user_id,
                            "userId": self.user_id, id_key: item_id,
                            "examId": item_id if kind == "exam" else "",
                            "state": 2, "recordId": record_id, "courseId": course_id})
        self.log("  %s %s 完成 %d 题%s" % (kind, title, n, "并交卷" if submit else "(暂存)"), "green")
        return True

    def do_works(self, course_id, course_name="", submit=None):
        submit = (submit if submit is not None else bool(getattr(self, "exam_auto_submit", 0)))
        total = 0
        for kind in ("work", "exam"):
            lst = self._work_req("/api/user/yee_course_student_%s_list" % kind,
                                 {"schoolId": self.school_id, "studentId": self.user_id,
                                  "courseId": course_id, "nodeId": ""})
            try:
                d = (lst.json().get("data") or {})
                items = d.get(kind + "Info") or []
            except Exception:
                items = []
            for it in items:
                if self._do_exam_set(course_id, kind, it, submit):
                    total += 1
        self.log("课程 %s 作业/考试处理 %d 套" % (course_name, total))
        return total
