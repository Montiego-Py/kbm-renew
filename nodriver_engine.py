#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""nodriver 纯 CDP 浏览器适配层，提供 app.py 所需的 sb 风格接口。"""

import asyncio
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

from nodriver import start as nd_start
from nodriver.core.config import find_chrome_executable


def _cdp_gen(method, params):
    result = yield {"method": method, "params": params or {}}
    return result


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _bypass_local_proxy():
    """nodriver 内部用 urllib 访问 127.0.0.1，避免 HTTP_PROXY 把本地 CDP 请求代理走。"""
    for key in ("no_proxy", "NO_PROXY"):
        cur = os.environ.get(key, "")
        if "127.0.0.1" not in cur:
            os.environ[key] = (cur + "," if cur else "") + "127.0.0.1,localhost"


class _Element:
    """把 nodriver Element 包装成 Selenium 风格属性。"""

    def __init__(self, session, el):
        self._session = session
        self._el = el

    @property
    def text(self):
        return self._el.text or ""

    def click(self):
        return self._session._call(self._el.click())

    def get_attribute(self, name):
        return self._el.attrs.get(name)


class NodriverSession:
    """上下文管理器，实现 app.py 使用到的 sb 接口子集。"""

    def __init__(self, proxy=None, headless=False):
        self._proxy = proxy
        self._headless = headless
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._browser = None
        self._tab = None
        self._proc = None
        self._profile = None

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def _wait_devtools(self, port, timeout=30):
        """自行启动 Chrome 后等待 CDP 端口就绪，不受 nodriver 2.75s 超时限制。"""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f"http://127.0.0.1:{port}/json/version"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._proc.poll() is not None:
                out = ""
                try:
                    out = (self._proc.stdout.read() or "")[-2000:]
                except Exception:
                    pass
                raise RuntimeError(f"Chrome 启动即退出: {out}")
            try:
                with opener.open(url, timeout=1) as r:
                    json.loads(r.read())
                return
            except Exception:
                time.sleep(0.5)
        raise RuntimeError(f"Chrome {timeout}s 内未就绪 (CDP port={port})")

    def __enter__(self):
        _bypass_local_proxy()
        port = _free_port()
        exe = find_chrome_executable()
        self._profile = tempfile.mkdtemp(prefix="kb_nd_")
        cmd = [
            exe,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={self._profile}",
            "--remote-allow-origins=*",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--password-store=basic",
            "--disable-infobars",
        ]
        if self._proxy:
            cmd.append(f"--proxy-server={self._proxy}")
        if self._headless:
            cmd.append("--headless=new")
        print(f"  🚀 启动 Chrome (CDP port={port}, proxy={self._proxy or '直连'})")
        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        self._wait_devtools(port)
        self._browser = self._call(nd_start(host="127.0.0.1", port=port))
        self._tab = self._browser.main_tab
        return self

    def __exit__(self, *args):
        try:
            self._browser.stop()
        except Exception:
            pass
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                self._proc.wait(timeout=5)
        except Exception:
            pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
        except Exception:
            pass

    # ---- CDP 与 JS ----
    def execute_cdp_cmd(self, cmd, params=None):
        return self._call(self._tab.send(_cdp_gen(cmd, params)))

    def execute_script(self, expression):
        res = self.execute_cdp_cmd("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
        })
        return (res.get("result") or {}).get("value")

    # ---- 导航与页面信息 ----
    def open(self, url):
        return self._call(self._tab.get(url))

    def uc_open_with_reconnect(self, url, reconnect_time=0):
        self.open(url)
        if reconnect_time:
            time.sleep(reconnect_time)

    def get_current_url(self):
        return self.execute_script("return location.href") or ""

    def get_title(self):
        return self.execute_script("return document.title") or ""

    def get_page_source(self):
        return self._call(self._tab.get_content())

    def get_text(self, selector):
        expr = "var e=document.querySelector(%s); return e ? e.innerText : ''" % json.dumps(selector)
        return self.execute_script(expr) or ""

    def save_screenshot(self, path):
        fmt = "png" if str(path).lower().endswith(".png") else "jpeg"
        return self._call(self._tab.save_screenshot(str(path), format=fmt))

    # ---- 元素查找 ----
    def find_elements(self, selector):
        els = self._call(self._tab.query_selector_all(selector)) or []
        return [_Element(self, e) for e in els]

    def find_element(self, selector, timeout=10):
        deadline = time.time() + timeout
        while True:
            el = self._call(self._tab.query_selector(selector))
            if el:
                return _Element(self, el)
            if time.time() >= deadline:
                raise Exception(f"未找到元素: {selector}")
            time.sleep(0.3)

    def wait_for_element(self, selector, timeout=10):
        return self.find_element(selector, timeout=timeout)

    def press_keys(self, selector, keys):
        self.execute_script("document.querySelector(%s).focus()" % json.dumps(selector))
        if keys == "\n":
            for typ in ("keyDown", "keyUp"):
                self.execute_cdp_cmd("Input.dispatchKeyEvent", {
                    "type": typ,
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                })

    def _click_viewport(self, x, y):
        """CDP 真实鼠标事件（trusted），带平滑移动轨迹与按压时长。"""
        x0, y0 = x - 40, y - 30
        for i in range(5):
            self.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseMoved",
                "x": x0 + (x - x0) * i / 4,
                "y": y0 + (y - y0) * i / 4,
                "buttons": 0,
                "pointerType": "mouse",
            })
            time.sleep(0.04)
        self.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mousePressed",
            "x": x,
            "y": y,
            "button": "left",
            "buttons": 1,
            "clickCount": 1,
            "pointerType": "mouse",
        })
        time.sleep(0.08)
        self.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseReleased",
            "x": x,
            "y": y,
            "button": "left",
            "buttons": 0,
            "clickCount": 1,
            "pointerType": "mouse",
        })

    def _locate_checkbox(self):
        """经 CDP 截图 + 深色主题模板匹配定位复选框中心（不受 closed shadow DOM 影响）。"""
        import base64
        import cv2
        import numpy as np

        tpl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cf_template_dark.png")
        tpl = cv2.imread(tpl_path)
        res = self.execute_cdp_cmd("Page.captureScreenshot", {"format": "png"})
        raw = base64.b64decode(res["data"])
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None or tpl is None:
            return None
        match = cv2.matchTemplate(
            cv2.cvtColor(img, cv2.COLOR_BGR2GRAY),
            cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY),
            cv2.TM_CCOEFF_NORMED,
        )
        _, score, _, (x, y) = cv2.minMaxLoc(match)
        if score < 0.6:
            return None
        return x + tpl.shape[1] // 2, y + tpl.shape[0] // 2, score

    def _find_chrome_window(self):
        """按 Chrome PID 找窗口并取面积最大的主窗口，返回 (wid, abs_x, abs_y, w, h)。"""
        import subprocess
        candidates = []
        try:
            if self._proc and self._proc.pid:
                out = subprocess.check_output(
                    ["xdotool", "search", "--onlyvisible", "--pid", str(self._proc.pid)],
                    text=True, timeout=3,
                ).strip().splitlines()
                candidates.extend(out)
        except Exception:
            pass
        for args in (["--class", "chrome"], ["--class", "Google-chrome"],
                     ["--class", "chromium"], ["--name", "KataBump"]):
            try:
                out = subprocess.check_output(
                    ["xdotool", "search", "--onlyvisible"] + args,
                    text=True, timeout=3,
                ).strip().splitlines()
                candidates.extend(out)
            except Exception:
                pass

        best = None
        best_area = 0
        for wid in dict.fromkeys(candidates):
            try:
                info = subprocess.check_output(["xwininfo", "-id", wid], text=True, timeout=3)
                vals = {}
                for line in info.splitlines():
                    if "Absolute upper-left X:" in line:
                        vals["X"] = int(line.split(":", 1)[1])
                    elif "Absolute upper-left Y:" in line:
                        vals["Y"] = int(line.split(":", 1)[1])
                    elif "Width:" in line:
                        vals["W"] = int(line.split(":", 1)[1])
                    elif "Height:" in line:
                        vals["H"] = int(line.split(":", 1)[1])
                if not all(k in vals for k in ("X", "Y", "W", "H")):
                    continue
                area = vals["W"] * vals["H"]
                if area > best_area:
                    best_area = area
                    best = (wid, vals["X"], vals["Y"], vals["W"], vals["H"])
            except Exception:
                pass
        return best

    def _viewport_origin(self):
        """校准视口 (0,0) 对应的 X11 屏幕坐标，避开浏览器工具栏高度偏差。"""
        import subprocess
        try:
            self.execute_cdp_cmd("Input.dispatchMouseEvent", {
                "type": "mouseMoved", "x": 0, "y": 0,
            })
            time.sleep(0.1)
            out = subprocess.check_output(
                ["xdotool", "getmouselocation", "--shell"], text=True, timeout=3
            )
            vals = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
            return int(vals["X"]), int(vals["Y"])
        except Exception:
            pass
        try:
            info = self.execute_script(
                "({sx: window.screenX, sy: window.screenY, ow: window.outerWidth, "
                "oh: window.outerHeight, iw: window.innerWidth, ih: window.innerHeight})"
            )
            if info:
                return (int(info["sx"] + (info["ow"] - info["iw"]) / 2),
                        int(info["sy"] + (info["oh"] - info["ih"])))
        except Exception:
            pass
        return None

    def _click_x11(self, x, y):
        """Xvfb 下用 xdotool 真实点击，视口坐标经 CDP 校准换算为屏幕坐标。"""
        import subprocess
        try:
            origin = self._viewport_origin()
            if origin:
                ox, oy = origin
                src = "CDP校准"
            else:
                win = self._find_chrome_window()
                if not win:
                    raise RuntimeError("未找到 Chrome X11 主窗口")
                wid, ox, oy, ww, wh = win
                src = f"窗口原点 {ww}x{wh}"
            sx, sy = ox + int(x), oy + int(y)
            x0, y0 = sx - 40, sy - 30
            for i in range(5):
                subprocess.run(
                    ["xdotool", "mousemove", str(int(x0 + (sx - x0) * i / 4)),
                     str(int(y0 + (sy - y0) * i / 4))],
                    timeout=3, stderr=subprocess.DEVNULL,
                )
                time.sleep(0.04)
            subprocess.run(["xdotool", "mousemove", str(sx), str(sy)],
                           timeout=3, stderr=subprocess.DEVNULL)
            time.sleep(0.1)
            subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
            print(f"      🖱️  X11 真实点击 ({sx}, {sy}) 视口原点=({ox},{oy}) 来源={src}")
            return True
        except Exception as e:
            print(f"      ⚠️ X11 点击失败: {e}")
            return False

    def uc_gui_click_captcha(self):
        """模板匹配定位复选框后发真实鼠标事件，兼容深浅主题与 closed shadow DOM。"""
        # Xvfb 下窗口可能未激活，CF 会忽略无焦点页面的点击
        try:
            self.execute_cdp_cmd("Page.bringToFront", {})
            self.execute_script("window.focus()")
        except Exception:
            pass
        focus = self.execute_script("({hasFocus: document.hasFocus(), vis: document.visibilityState})") or {}
        print(f"      🪟 页面焦点: {focus}")
        loc = self._locate_checkbox()
        if loc:
            x, y, score = loc
            print(f"      🎯 模板匹配复选框 ({x}, {y}) score={score:.2f}")
            if not self._click_x11(x, y):
                print("      ⚠️ X11 点击不可用，回退 CDP 点击")
                self._click_viewport(x, y)
            return True
        print("      ⚠️ 深色模板未匹配到复选框，回退 nodriver verify_cf")
        try:
            self._call(self._tab.verify_cf())
            return True
        except Exception as e:
            print(f"      ⚠️ verify_cf 异常: {e}")
            return False
