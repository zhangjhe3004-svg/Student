# -*- coding: utf-8 -*-
"""多平台刷课框架 - 公共基础库
参照 yatori-go-core 移植，零第三方依赖也能运行（requests/yaml 除外）。
提供：彩色日志、带 Cookie 会话、纯 Python SM4/AES、工具函数、平台基类。
"""
import io
import os
import sys
import time
import json
import base64
import copy
import hashlib
import random
import threading
import concurrent.futures
import urllib.parse

import requests

try:
    import yaml
except Exception:
    yaml = None

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 项目根

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0")

# ---------------- 日志 ----------------
_COLORS = {
    "reset": "\033[0m", "red": "\033[91m", "green": "\033[92m",
    "yellow": "\033[93m", "blue": "\033[94m", "magenta": "\033[95m",
    "cyan": "\033[96m", "gray": "\033[90m", "bold": "\033[1m",
}


def c(text, color=None):
    if not color or not sys.stdout.isatty():
        return str(text)
    return _COLORS.get(color, "") + str(text) + _COLORS["reset"]


def log(msg, color=None):
    print(c(msg, color), flush=True)


# ---------------- 加密：MD5 ----------------
def md5_hex(s, upper=False):
    h = hashlib.md5(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()
    return h.upper() if upper else h


# ---------------- 并发/快速模式配置解析（对齐原作者 cxNode / fast）----------------
def parse_fast(v):
    """fast 快速提交（秒刷）开关：1/true/yes/on → True，默认 False。"""
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "y", "on")


def parse_cxnode(v, default=1):
    """同时任务点数量：>=1 整数；<=1 表示串行（默认，安全）。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if n >= 1 else default


def parallel_map(items, worker, cxnode, log_fn=None):
    """通用并发调度：把 items 按 cxnode 并发交给 worker(item) 处理。

    - cxnode<=1 或 items 为空 → 串行执行（保持原有行为）。
    - 返回各 worker 结果列表（顺序与 items 对应）。
    - worker 内部若抛异常，捕获后记录 None，避免一个任务点拖垮整门课。
    线程安全由调用方保证：worker 应使用独立 Session（见 BasePlatform.spawn）。
    """
    items = list(items)
    if not items:
        return []
    if cxnode <= 1 or len(items) == 1:
        out = []
        for it in items:
            try:
                out.append(worker(it))
            except Exception as e:
                if log_fn:
                    log_fn("任务点串行处理异常：%s" % e, "red")
                out.append(None)
        return out
    workers = min(int(cxnode), len(items))
    if log_fn:
        log_fn("多任务点并发：%d 个任务点，同时 %d 个" % (len(items), workers), "cyan")

    def run_slot(slot):
        """每个 worker 用独立平台实例（独立 Session），按 slot 跨步取任务。"""
        out = []
        for i in range(slot, len(items), workers):
            try:
                out.append((i, worker(items[i])))
            except Exception as e:
                if log_fn:
                    log_fn("任务点并发处理异常：%s" % e, "red")
                out.append((i, None))
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        grouped = list(ex.map(run_slot, range(workers)))
    results = [None] * len(items)
    for grp in grouped:
        for i, val in grp:
            results[i] = val
    return results


# ---------------- 加密：SM4（纯 Python，对齐 gmsm/sm4 ECB+PKCS7）----------------
def _make_sm4_sbox():
    """按 GM/T 0002-2012 算法生成 SM4 S 盒：S(x)=A(Inv(x))。"""
    def gf_mul(a, b):
        r = 0
        for _ in range(8):
            if b & 1:
                r ^= a
            b >>= 1
            a = ((a << 1) ^ (0x1b if a & 0x80 else 0)) & 0xff
        return r

    def gf_inv(a):
        if a == 0:
            return 0
        # 费马小定理 a^254
        r, base, e = 1, a, 254
        while e:
            if e & 1:
                r = gf_mul(r, base)
            base = gf_mul(base, base)
            e >>= 1
        return r

    def rol8(x, n):
        n %= 8
        return ((x << n) | (x >> (8 - n))) & 0xff

    box = []
    for i in range(256):
        a = gf_inv(i)
        s = a ^ rol8(a, 2) ^ rol8(a, 3) ^ rol8(a, 4) ^ rol8(a, 5) ^ 0x63
        box.append(s & 0xff)
    return box


_SM4_SBOX = _make_sm4_sbox()


def _rotl32(x, n):
    n %= 32
    return ((x << n) | (x >> (32 - n))) & 0xffffffff


def _sm4_ks(key):
    """SM4 轮密钥生成。CK_i = byte(4i,4i+1,4i+2,4i+3) 大端。"""
    MK = [int.from_bytes(key[i:i+4], "big") for i in range(0, 16, 4)]
    CK = []
    for i in range(32):
        ck = 0
        for j in range(4):
            ck |= ((7 * (4 * i + j)) & 0xff) << (24 - 8 * j)
        CK.append(ck)
    K = list(MK)
    for i in range(32):
        tmp = K[i+1] ^ K[i+2] ^ K[i+3] ^ CK[i]
        b = tmp.to_bytes(4, "big")
        sb = bytes(_SM4_SBOX[x] for x in b)
        v = int.from_bytes(sb, "big")
        rk = K[i] ^ v ^ _rotl32(v, 13) ^ _rotl32(v, 23)
        K.append(rk & 0xffffffff)
    return K[4:36]


def _sm4_t(x):
    b = x.to_bytes(4, "big")
    sb = bytes(_SM4_SBOX[v] for v in b)
    y = int.from_bytes(sb, "big")
    return y ^ _rotl32(y, 2) ^ _rotl32(y, 10) ^ _rotl32(y, 18) ^ _rotl32(y, 24)


def sm4_ecb_encrypt(data, key):
    """SM4 ECB 加密 + PKCS7 填充，返回 bytes。对齐 gmsm/sm4 的 crypt_ecb。
    优先用 gmssl（已验证正确），否则用纯 Python 兜底。"""
    if isinstance(key, str):
        key = key.encode()
    if isinstance(data, str):
        data = data.encode()
    try:
        from gmssl import sm4 as _gmssl_sm4
        cipher = _gmssl_sm4.CryptSM4()
        cipher.set_key(key, _gmssl_sm4.SM4_ENCRYPT)
        # gmssl crypt_ecb 内部自带 PKCS7，直接传原始数据
        return cipher.crypt_ecb(data)
    except Exception:
        pad = 16 - len(data) % 16
        data = data + bytes([pad]) * pad
        rk = _sm4_ks(key)
        out = bytearray()
        for off in range(0, len(data), 16):
            block = data[off:off+16]
            x = [int.from_bytes(block[i:i+4], "big") for i in range(0, 16, 4)]
            for i in range(32):
                x[0], x[1], x[2], x[3] = x[1], x[2], x[3], x[0] ^ _sm4_t(x[1] ^ x[2] ^ x[3] ^ rk[i])
            r = x[3], x[2], x[1], x[0]
            out += b"".join(v.to_bytes(4, "big") for v in r)
        return bytes(out)


CQIE_KEY = bytes([8, 5, 4, 1, 2, 7, 6, 8, 9, 4, 5, 1, 2, 4, 1, 4])


def cqie_encrypt_hex(s):
    """对齐 utils.CqieEncrypt：SM4-ECB+PKCS7 后 hex 小写"""
    return sm4_ecb_encrypt(s, CQIE_KEY).hex()


# ---------------- 加密：AES（优先 Crypto，纯 Python 兜底 ECB）----------------
try:
    from Crypto.Cipher import AES as _AES
    from Crypto.Util.Padding import pad as _pad
    def aes_ecb_b64(data, key, urlsafe=False):
        if isinstance(data, str):
            data = data.encode()
        if isinstance(key, str):
            key = key.encode()
        ct = _AES.new(key, _AES.MODE_ECB).encrypt(_pad(data, 16))
        return base64.urlsafe_b64encode(ct).decode() if urlsafe else base64.b64encode(ct).decode()
    AES_OK = True
except Exception:
    AES_OK = False
    def aes_ecb_b64(data, key, urlsafe=False):
        raise RuntimeError("AES 需要 pycryptodome：pip install pycryptodome")


# ---------------- HTTP 会话 ----------------
class Session(object):
    """带 cookie 持久化、SSL 跳过、统一 UA 的 requests 封装。"""

    def __init__(self, ua=DEFAULT_UA, verify=False):
        self.s = requests.Session()
        self.s.verify = verify
        # 忽略系统 HTTP(S)_PROXY 环境变量，避免请求被本地代理劫持到 127.0.0.1
        self.s.trust_env = False
        self.s.headers.update({"User-Agent": ua, "Accept": "*/*"})
        self.cookies = {}  # name -> value（跨域名汇总，对齐 Go 的 cache.Cookies）

    def _sync_cookies(self, resp):
        for k, v in resp.cookies.get_dict().items():
            self.cookies[k] = v

    def request(self, method, url, **kw):
        kw.setdefault("timeout", 25)
        if self.cookies:
            jar = kw.pop("cookies", None)
            ck = dict(self.cookies)
            if jar:
                if isinstance(jar, dict):
                    ck.update(jar)
                else:
                    for c in jar:
                        ck[c.name] = c.value
            kw["cookies"] = ck
        resp = self.s.request(method, url, **kw)
        self._sync_cookies(resp)
        return resp

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def set_cookie(self, name, value):
        self.cookies[name] = value
        self.s.cookies.set(name, value)

    def clone(self):
        """派生一个共享 cookie/UA 但独立底层 Session 的会话，供并发任务点使用。
        requests.Session 非线程安全，多任务点并发必须各自持有独立 Session。"""
        c = Session(ua=self.s.headers.get("User-Agent", DEFAULT_UA), verify=self.s.verify)
        c.cookies = dict(self.cookies)
        c.s.headers.update(dict(self.s.headers))
        return c

    def get_json(self, resp):
        try:
            return resp.json()
        except Exception:
            try:
                return json.loads(resp.text)
            except Exception:
                return None


def cookies_to_dict(cookie_str):
    """把 'a=1; b=2' 解析为 dict"""
    d = {}
    if not cookie_str:
        return d
    for part in cookie_str.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def rand_nocache():
    return "%.8f" % random.random()


def ms():
    return int(time.time() * 1000)


# ---------------- 平台基类 ----------------
class BasePlatform(object):
    NAME = "BASE"
    CODE = "BASE"
    # SUPPORTED=False 表示该平台 Python 接口尚未完整实现；EXE_FALLBACK=True
    # 表示 runner 在跑这类平台时改用原作者 main.exe（支持全平台），保证可运行。
    SUPPORTED = True
    EXE_FALLBACK = False

    def __init__(self, user, session=None):
        self.user = user
        self.account = str(user.get("account") or "")
        self.password = str(user.get("password") or "")
        self.url = str(user.get("url") or "").strip()
        self.session = session or Session()
        self.speed = float(user.get("speed") or 1)
        # coursesCustom 里的 fast / cxNode（对齐原作者），默认串行+普通模式
        custom = user.get("coursesCustom") or {}
        self.fast = parse_fast(custom.get("fast", 0))
        self.cxnode = parse_cxnode(custom.get("cxNode", 1), default=1)
        self.include = custom.get("includeCourses") or user.get("includeCourses") or []

    def spawn(self):
        """派生一个共享登录态但独立 Session 的本平台实例，供并发任务点使用。
        用浅拷贝复制全部实例属性（token/uid/school_id 等登录态），仅把 session
        换成克隆的独立 Session，避免多线程共享 requests.Session 造成状态串扰。"""
        import copy as _copy
        child = _copy.copy(self)
        child.session = self.session.clone()
        return child

    def log(self, msg, color=None):
        log("[%s] %s" % (self.CODE, msg), color)

    def login(self):
        raise NotImplementedError

    def courses(self):
        raise NotImplementedError

    def run(self):
        """默认流程：登录 -> 拉课程 -> 逐课刷"""
        if not self.login():
            self.log("登录失败", "red")
            return False
        self.log("登录成功", "green")
        cs = self.courses()
        self.log("共 %d 门课程" % len(cs), "cyan")
        for course in cs:
            try:
                self.study(course)
            except Exception as e:
                self.log("课程处理异常：%s" % e, "red")
        return True

    def study(self, course):
        raise NotImplementedError


def load_config(path=None):
    path = path or os.path.join(HERE, "config.yaml")
    if not yaml:
        raise RuntimeError("需要 PyYAML：pip install pyyaml")
    with io.open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)
