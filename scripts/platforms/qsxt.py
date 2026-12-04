# -*- coding: utf-8 -*-
"""青书学堂 QSXT —— 参照 yatori-go-core/api/qingshuxuetang 移植。
登录：明文密码 + 算术验证码(ddddocr)；token=data.token -> Authorization-QS。
"""
import base64
import json
from .common import BasePlatform, ms, parallel_map

try:
    import ddddocr
except Exception:
    ddddocr = None

DEVICE_INFO = ("{\"appType\":1,\"appVersion\":\"25.10.0\",\"clientType\":2,"
               "\"deviceName\":\"xiaomi MI 5X\",\"netType\":1,\"osVersion\":\"8.1.0\"}")


class Qsxt(BasePlatform):
    NAME = "青书学堂"
    CODE = "QSXT"
    BASE = "https://api.qingshuxuetang.com/v25_10"

    def __init__(self, user, session=None):
        super(Qsxt, self).__init__(user, session)
        self.token = ""
        self.ocr = None

    def _hdr(self):
        return {
            "User-Agent": "okhttp/4.2.2", "Connection": "Keep-Alive",
            "Authorization-QS": self.token,
            "Device-Trace-Id-QS": "b0afcf7e-a8ae-48f2-b438-66982a13dc16",
            "Device-Info-QS": DEVICE_INFO, "User-Agent-QS": "QSXT",
            "Content-Type": "application/json; charset=UTF-8",
            "Host": "api.qingshuxuetang.com",
        }

    def _calc_captcha(self, img_b64):
        """算术验证码：ddddocr 检测+计算"""
        if ddddocr is None:
            return ""
        try:
            img = base64.b64decode(img_b64)
            if self.ocr is None:
                self.ocr = ddddocr.DdddOcr(show_ad=False)
            dets = self.ocr.detection(img)
            dets = sorted(dets, key=lambda d: d.get("x1", 0))
            expr = "".join(str(d.get("label", "")) for d in dets)
            expr = expr.replace("x", "*").replace("×", "*").replace("÷", "/").replace("−", "-")
            if not expr:
                return ""
            # 安全求值
            import re
            if not re.fullmatch(r"[0-9+\-*/().]+", expr):
                return ""
            return str(int(eval(expr)))
        except Exception:
            return ""

    def login(self):
        # Cookie 登录模式：password 当 token
        if len(self.password) >= 50:
            self.token = self.password
            self.log("使用传入 token 登录（密码字段）", "cyan")
            return True
        for attempt in range(5):
            r = self.session.post(self.BASE + "/account/getValidationCode",
                                  json={"recv": self.account, "validationType": 3},
                                  headers=self._hdr())
            try:
                j = r.json()
                if j.get("hr") != 0:
                    self.log("获取验证码失败: %s" % j.get("message"), "yellow")
                    continue
                d = j["data"]
                sid = d["sessionId"]
                code = self._calc_captcha(d.get("code", ""))
            except Exception as e:
                self.log("验证码解析失败: %s" % e, "yellow")
                continue
            body = {"name": self.account, "password": self.password, "type": 1,
                    "validation": {"sessionId": sid, "type": 3, "userInput": code}}
            r = self.session.post(self.BASE + "/account/login", json=body, headers=self._hdr())
            try:
                j = r.json()
            except Exception:
                j = {}
            if j.get("hr") == 0 and (j.get("data") or {}).get("token"):
                self.token = j["data"]["token"]
                self.log("登录成功", "green")
                return True
            self.log("登录失败(%d): %s" % (attempt + 1, j.get("message") or r.text[:80]), "yellow")
        return False

    def courses(self):
        r = self.session.get(self.BASE + "/course/mine", headers=self._hdr())
        try:
            data = r.json().get("data") or []
        except Exception:
            return []
        out = []
        for proj in data:
            class_id = proj.get("classId")
            school_id = proj.get("schoolId")
            for period in proj.get("periods") or []:
                pid = period.get("id")
                for c in period.get("courses") or []:
                    cid = str(c.get("id") or "")
                    if cid:
                        out.append({"id": cid, "name": c.get("name") or cid,
                                    "periodId": pid, "classId": class_id, "schoolId": school_id})
        return out

    def _get(self, path, params=None):
        return self.session.get(self.BASE + path, params=params, headers=self._hdr())

    def _post(self, path, body):
        return self.session.post(self.BASE + path, json=body, headers=self._hdr())

    # ---------- 作业/考试（原作者 QsxtWorkApi.go 完整移植）----------
    def work_list(self, course):
        """拉取作业列表 /quiz/search"""
        r = self._get("/quiz/search", {"periodId": course.get("periodId"),
                                       "classId": course.get("classId"),
                                       "schoolId": course.get("schoolId"),
                                       "type": 2, "courseId": course["id"]})
        try:
            return (r.json().get("data") or {}).get("rows") or []
        except Exception:
            return []

    def work_questions(self, course, quiz_id):
        """拉取试卷题目 /quiz/detail，题目自带 solution 标答"""
        r = self._get("/quiz/detail", {"classId": course.get("classId"),
                                       "quizId": quiz_id,
                                       "schoolId": course.get("schoolId"),
                                       "courseId": course["id"]})
        try:
            return (r.json().get("data") or {}).get("studentQuestions") or []
        except Exception:
            return []

    def do_work(self, course, work, submit=False):
        """答题并保存/提交整卷。platform 自带 solution 标答。"""
        wid = str(work.get("id") or "")
        qs = self.work_questions(course, wid)
        if not qs:
            self.log("  作业 %s 无题目，跳过" % work.get("title"), "gray")
            return False
        answers = []
        for q in qs:
            qid = str(q.get("questionId") or "")
            sol = q.get("solution") or ""
            # 逐题暂存
            self._post("/quiz/question/answer",
                       {"questionAnswers": [{"answer": sol, "questionId": qid}],
                        "quizId": wid, "schoolId": int(course.get("schoolId") or 0)})
            answers.append({"answer": sol, "questionId": qid,
                            "score": q.get("score") or 0, "timeSpend": 0})
        body = {
            "action": 1 if submit else 0,
            "classId": int(course.get("classId") or 0),
            "courseId": course["id"],
            "issForceSubmit": False,
            "quizId": wid,
            "schoolId": course.get("schoolId"),
            "timeSpend": int(work.get("totalTime") or 0) // 5,
            "studentAnswers": answers,
        }
        self._post("/quiz/submit", body)
        self.log("  作业 %s %s（%d题）" % (work.get("title"), "已提交" if submit else "已暂存", len(qs)))
        return True

    def do_work_all(self, course, submit=None):
        submit = (submit if submit is not None else bool(getattr(self, "exam_auto_submit", 0)))
        works = self.work_list(course)
        self.log("  课程含 %d 个作业" % len(works))
        todo = [w for w in works if str(w.get("answerStatus")) not in ("2", "3")]
        def do_one(w):
            worker = self.spawn()
            return worker.do_work(course, w, submit=submit)
        results = parallel_map(todo, do_one, self.cxnode, log_fn=self.log)
        return sum(1 for r in results if r)

    def study(self, course):
        name, cid = course["name"], course["id"]
        if self.include and name not in self.include and cid not in self.include:
            self.log("跳过未指定课程：%s" % name, "gray")
            return
        self.log("开始课程：%s" % name, "cyan")
        try:
            r = self._get("/course/getCourseDetail",
                          {"periodId": course.get("periodId"),
                           "classId": course.get("classId"),
                           "schoolId": course.get("schoolId"),
                           "source": 1, "userClassId": 0, "courseId": cid})
            data = r.json().get("data") or {}
            tree_url = data.get("coursewareUrl")
            if tree_url:
                nodes = self.session.get(tree_url, headers=self._hdr()).json()
                root = nodes.get("data") or {}
                self.log("  课件树节点数: %d" % len(root.get("nodes") or []))
            self.log("  课程资料 %d 项，电子书 %d 项" %
                     (len(data.get("materials") or []), len(data.get("ebooks") or [])))
        except Exception as e:
            self.log("  拉取课件树失败: %s" % e, "yellow")
        # 自动答题
        try:
            self.do_work_all(course)
        except Exception as e:
            self.log("  作业处理异常: %s" % e, "yellow")
