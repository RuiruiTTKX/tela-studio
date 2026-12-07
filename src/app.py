# -*- coding: utf-8 -*-
"""tela 出片台 · 桌面应用（pywebview + WebView2）
后端同进程内启动，不依赖外部 python.exe。
"""
import os
import sys
import time
import threading
import traceback

import webview

PORT = 8770
BASE = "http://127.0.0.1:%d" % PORT
LOG = r"D:\my-project\logs\app.log"


def _root():
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "_internal")
    return os.path.dirname(os.path.abspath(__file__))


ROOT = _root()


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def start_backend():
    """在同进程线程里起 HTTP 服务。"""
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    import server

    threading.Thread(target=server.watcher, daemon=True).start()
    httpd = server.ThreadingHTTPServer(("127.0.0.1", PORT), server.H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def wait_up(timeout=25):
    import urllib.request
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def main():
    log("app start, root=%s" % ROOT)
    try:
        start_backend()
        log("backend thread started")
    except Exception:
        log("backend failed:\n" + traceback.format_exc())
        return 1

    up = wait_up()
    log("backend ready" if up else "backend NOT responding - opening window anyway")

    webview.create_window(
        "tela 出片台",
        BASE + "/",
        width=1800,
        height=1040,
        min_size=(1240, 720),
        background_color="#090b0f",
    )
    webview.start(debug=False, private_mode=False)
    log("app exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
