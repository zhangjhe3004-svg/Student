# -*- coding: utf-8 -*-
"""
超星学习通（XUEXITONG）只读验证脚本
=====================================
用途：验证超星账号能否正常登录、拉取课程列表和章节，定位主程序卡死问题。
本脚本【只读】：仅登录 + 拉取 + 显示进度，不提交任何学习数据。

登录方式：与主程序（yatori-go-core）一致 —— AES-128-CBC 加密手机号和密码，
密钥 KEY = "u2oh6Vu^HWe4_AES"（16 字节，同时作为 key 和 IV）。

依赖：requests、yaml（纯标准库 + 这两个，无需 pycryptodome）。
AES-128 由本脚本用纯 Python 实现。

用法：
  python 超星验证脚本.py                 # 读同目录 config.yaml 的第一个 XUEXITONG 账号
  python 超星验证脚本.py --account 13800000000 --password xxx
"""
import argparse
import base64
import hashlib
import json
import re
import sys
import time
import urllib.parse

import requests
import yaml

sys.stdout.reconfigure(encoding="utf-8")

# ------------------------------------------------------------------ 纯 Python AES-128
# 超星登录只需 AES-128-CBC 加密（固定 key/iv），这里手写实现，避免依赖 pycryptodome。

SBOX = [
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
    0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
    0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
    0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
    0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
    0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
    0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
    0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
    0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
    0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
    0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16,
]

RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]


def _xtime(a):
    return ((a << 1) ^ 0x1b) & 0xff if (a & 0x80) else (a << 1) & 0xff


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xff
        if hi:
            a ^= 0x1b
        b >>= 1
    return p


def _sub_word(w):
    return [SBOX[b] for b in w]


def _rot_word(w):
    return w[1:] + w[:1]


def _key_expansion(key):
    nk, nb, nr = 4, 4, 10
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, nb * (nr + 1)):
        temp = w[i - 1][:]
        if i % nk == 0:
            temp = _sub_word(_rot_word(temp))
            temp[0] ^= RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = _sub_word(temp)
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return w


def _add_round_key(state, w, rnd):
    for c in range(4):
        for r in range(4):
            state[r][c] ^= w[rnd * 4 + c][r]


def _sub_bytes(state):
    for r in range(4):
        for c in range(4):
            state[r][c] = SBOX[state[r][c]]


def _shift_rows(state):
    state[1] = state[1][1:] + state[1][:1]
    state[2] = state[2][2:] + state[2][:2]
    state[3] = state[3][3:] + state[3][:3]


def _mix_columns(state):
    for c in range(4):
        a = [state[r][c] for r in range(4)]
        state[0][c] = _gmul(a[0], 2) ^ _gmul(a[1], 3) ^ a[2] ^ a[3]
        state[1][c] = a[0] ^ _gmul(a[1], 2) ^ _gmul(a[2], 3) ^ a[3]
        state[2][c] = a[0] ^ a[1] ^ _gmul(a[2], 2) ^ _gmul(a[3], 3)
        state[3][c] = _gmul(a[0], 3) ^ a[1] ^ a[2] ^ _gmul(a[3], 2)


def _aes_encrypt_block(block, key):
    w = _key_expansion(key)
    state = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
    _add_round_key(state, w, 0)
    for rnd in range(1, 10):
        _sub_bytes(state)
        _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, w, rnd)
    _sub_bytes(state)
    _shift_rows(state)
    _add_round_key(state, w, 10)
    out = [state[r][c] for c in range(4) for r in range(4)]
    return bytes(out)


def _pkcs7_pad(data, block_size=16):
    pad = block_size - len(data) % block_size
    return data + bytes([pad] * pad)


def aes128_cbc_encrypt(plaintext: str, key: bytes, iv: bytes) -> str:
    """超星登录加密：AES-128-CBC，PKCS7 padding，key==iv，输出 base64。"""
    data = _pkcs7_pad(plaintext.encode("utf-8"))
    prev = iv
    out = b""
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        xored = bytes([block[j] ^ prev[j] for j in range(16)])
        enc = _aes_encrypt_block(xored, key)
        out += enc
        prev = enc
    return base64.b64encode(out).decode()


# ------------------------------------------------------------------ 超星客户端
KEY = b"u2oh6Vu^HWe4_AES"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36 Edg/139.0.0.0")


class XXTClient:
    def __init__(self, account, password):
        self.account = str(account)
        self.password = str(password)
        self.s = requests.Session()
        self.s.verify = False
        self.s.headers.update({"User-Agent": UA})
        self.cookies = {}

    def login(self):
        phone = aes128_cbc_encrypt(self.account, KEY, KEY)
        pwd = aes128_cbc_encrypt(self.password, KEY, KEY)
        data = {
            "fid": "-1",
            "uname": phone,
            "password": pwd,
            "refer": "http%3A%2F%2Fi.mooc.chaoxing.com",
            "t": "true",
            "forbidotherlogin": "0",
            "validate": "",
            "doubleFactorLogin": "0",
            "independentId": "0",
            "independentNameId": "0",
        }
        r = self.s.post("https://passport2.chaoxing.com/fanyalogin", data=data, timeout=20)
        # 记录 cookie
        for k, v in r.cookies.items():
            self.cookies[k] = v
        body = r.text
        if "很抱歉" in body or "验证码" in body:
            return False, "触发验证码或风控：" + body[:120]
        # 判断登录是否成功（返回里 status 或包含姓名等）
        if r.status_code == 200 and ("true" in body.lower() or "登录成功" in body or "status" in body):
            return True, "登录成功（响应 %d 字节）" % len(body)
        return False, "登录失败：%s" % body[:200]

    def _get_json(self, url, params=None, retry=3):
        last = ""
        for _ in range(retry):
            try:
                r = self.s.get(url, params=params, timeout=30)
                if r.status_code != 200:
                    last = "HTTP %d" % r.status_code
                    time.sleep(1)
                    continue
                return r.json(), r.text
            except Exception as e:
                last = str(e)
                time.sleep(1)
        raise RuntimeError("请求失败 %s：%s" % (url, last[:200]))

    def courses(self):
        # 拉取我的课程列表
        url = "https://mooc1-api.chaoxing.com/mycourse/backclazzdata"
        params = {"view": "json", "rss": "1"}
        try:
            j, _ = self._get_json(url, params)
            return j
        except Exception as e:
            return None

    def chapters(self, cpi, key):
        """拉取课程章节（gas/clazz 接口），返回 JSON 文本。"""
        params = {
            "id": key,
            "personid": cpi,
            "fields": ("id,bbsid,classscore,isstart,allowdownload,chatid,name,state,isfiled,"
                       "visiblescore,hideclazz,begindate,forbidintoclazz,"
                       "coursesetting.fields(id,courseid,hiddencoursecover,coursefacecheck),"
                       "course.fields(id,belongschoolid,name,infocontent,objectid,app,bulletformat,"
                       "mappingcourseid,imageurl,teacherfactor,jobcount,"
                       "knowledge.fields(id,name,indexOrder,parentnodeid,status,isReview,layer,label,"
                       "jobcount,begintime,endtime,attachment.fields(id,type,objectid,extension).type(video)))"),
            "view": "json",
        }
        url = "https://mooc1-api.chaoxing.com/gas/clazz"
        j, txt = self._get_json(url, params)
        return j, txt


def main():
    requests.packages.urllib3.disable_warnings()
    ap = argparse.ArgumentParser(description="超星只读验证脚本")
    ap.add_argument("--account")
    ap.add_argument("--password")
    ap.add_argument("--config", default="config.yaml")
    args = ap.parse_args()

    account = args.account
    password = args.password
    if not account or not password:
        # 从 config.yaml 读第一个 XUEXITONG 账号
        try:
            cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
            for u in cfg.get("users") or []:
                if str(u.get("accountType", "")).upper() == "XUEXITONG":
                    account = str(u.get("account"))
                    password = str(u.get("password"))
                    break
        except Exception as e:
            print("读取配置失败：%s" % e)
            sys.exit(1)
    if not account or not password:
        print("未找到超星账号，请用 --account/--password 指定")
        sys.exit(1)

    print("=" * 60)
    print("  超星学习通 · 只读验证脚本（不提交任何数据）")
    print("=" * 60)
    print("[*] 账号：%s" % account)

    client = XXTClient(account, password)
    ok, msg = client.login()
    print("[*] 登录结果：%s" % msg)
    if not ok:
        print("[!] 登录失败，无法继续。")
        sys.exit(1)

    # 测试 AES 加密正确性（自检：加密后再解密无法验证，这里只打印加密串长度）
    print("[*] 测试 AES 加密：手机号密文长度 = %d" % len(aes128_cbc_encrypt(account, KEY, KEY)))

    print("[*] 拉取课程列表...")
    try:
        courses = client.courses()
        if courses is None:
            print("[!] 课程列表拉取失败")
            sys.exit(1)
        # 解析课程列表
        clist = courses.get("channelList") or []
        print("[*] 课程总数：%d" % len(clist))
        # 打印所有课程名（含 cpi/key），方便定位
        target = None
        for c in clist:
            content = c.get("content") or {}
            name = content.get("name") or ""
            cpi = c.get("cpi")
            key = c.get("key")
            print("    - %s  (cpi=%s, key=%s)" % (name, cpi, key))
            if "计算机组成原理" in name and "智慧" in name:
                target = c
        if target is None:
            print("[!] 未找到「计算机组成原理-智慧课程」，列出所有课程名：")
            for c in clist:
                print("    * %s" % ((c.get("content") or {}).get("name") or ""))
            sys.exit(1)
    except Exception as e:
        print("[!] 拉课程失败：%s" % e)
        sys.exit(1)

    # 拉取目标课程章节
    name = (target.get("content") or {}).get("name")
    cpi = target.get("cpi")
    key = target.get("key")
    print("\n[*] 目标课程：【%s】(cpi=%s, key=%s)" % (name, cpi, key))
    print("[*] 拉取章节...")
    try:
        j, txt = client.chapters(cpi, key)
        print("[*] 章节响应长度：%d 字节" % len(txt))
        # 打印章节结构摘要
        data = j.get("data") or []
        if isinstance(data, list):
            print("[*] 顶层章节数：%d" % len(data))
            for ch in data[:5]:
                chname = ch.get("name") or ""
                know = ch.get("knowledge") or {}
                klist = know.get("data") if isinstance(know, dict) else None
                kcnt = len(klist) if isinstance(klist, list) else 0
                print("    - 章节【%s】知识点数：%s" % (chname, kcnt))
        else:
            print("[*] 章节数据：%s" % json.dumps(j, ensure_ascii=False)[:500])
    except Exception as e:
        print("[!] 拉章节失败：%s" % e)
        # 打印原始响应帮助排障
        try:
            print("[!] 原始响应前 500 字符：%s" % txt[:500])
        except Exception:
            pass
        sys.exit(1)

    print("\n[完成] 只读验证结束，账号登录+课程+章节均正常")


if __name__ == "__main__":
    main()
