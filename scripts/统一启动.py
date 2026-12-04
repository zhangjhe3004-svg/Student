# -*- coding: utf-8 -*-
"""
统一启动入口（由 main.bat 调用）—— 一次刷所有非英华平台
============================================================
流程：
  1) 超星脚本：读 config.yaml，只处理 XUEXITONG（带实时进度条）
  2) 多平台引擎：读 config.yaml，按 accountType 分派到各平台模块
     （WELEARN/ICVE/CQIE/ENAAE/QSXT/TTCDW/KETANGX/HQKJ/WEIBAN/CELA/
      MOOC/ZHIHUISHU/GONGXUE/CANGHUI），全部为纯 Python 实现，参照原作者
      yatori-go-core 源码移植，不依赖 main.exe。
  英华课堂请用 start.bat 单独刷（修复版脚本，绕开 studyId 缺陷）。

可选：加 --use-exe 参数则第二步改回用 main.exe（旧行为）。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根
CONFIG = os.path.join(HERE, "config.yaml")
PY = sys.executable
XXT_SCRIPT = os.path.join(HERE, "scripts", "超星刷课脚本.py")
RUNNER = os.path.join(HERE, "scripts", "platforms", "runner.py")
EXE = os.path.join(HERE, "main.exe")


def line(msg):
    print("[统一启动] " + msg, flush=True)


def run_xxt():
    line("第一步：学习通（超星）—— 独立脚本，带实时进度条")
    if not os.path.exists(XXT_SCRIPT):
        line("找不到超星脚本，跳过")
        return
    try:
        subprocess.call([PY, "-X", "utf8", XXT_SCRIPT, "--config", CONFIG], cwd=HERE)
    except Exception as e:
        line("超星脚本启动失败：%s" % e)


def run_engine():
    """第二步：多平台 Python 引擎（替代 main.exe）。"""
    line("第二步：其他平台 —— 多平台 Python 引擎（原作者源码移植）")
    if not os.path.exists(RUNNER):
        line("找不到多平台引擎 runner.py，跳过")
        return
    try:
        subprocess.call([PY, "-X", "utf8", "-W", "ignore", RUNNER, "--config", CONFIG], cwd=HERE)
    except Exception as e:
        line("多平台引擎启动失败：%s" % e)


def run_exe_legacy():
    """备用：旧行为，用 main.exe 刷其他平台。"""
    line("第二步（备用）：main.exe 刷其他平台")
    if not os.path.exists(EXE):
        line("找不到 main.exe，跳过")
        return
    try:
        subprocess.call([EXE], cwd=HERE)
    except Exception as e:
        line("主程序启动失败：%s" % e)


def main():
    if not os.path.exists(CONFIG):
        print("找不到配置文件：%s" % CONFIG)
        sys.exit(1)
    line("启动（英华请用 start.bat）")
    run_xxt()
    if "--use-exe" in sys.argv:
        run_exe_legacy()
    else:
        run_engine()
    line("全部完成")


if __name__ == "__main__":
    main()
