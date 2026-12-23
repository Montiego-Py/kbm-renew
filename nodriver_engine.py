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

    def uc_gui_click_captcha(self):
        """按 widget 容器坐标点击 Turnstile 复选框，默认模板仅适配浅色主题故不优先用 verify_cf。"""
        rect = self.execute_script("""
        (function(){
            var w = document.querySelector('.cf-turnstile');
            if (!w) return null;
            var r = w.getBoundingClientRect();
            return {x: r.x, y: r.y, w: r.width, h: r.height};
        })()
        """)
        if not rect or not rect.get("w") or not rect.get("h"):
            return False
        # 复选框位于 flexible 容器左侧约 (+24, 中心高)，与深色/浅色主题无关
        x = rect["x"] + 24
        y = rect["y"] + rect["h"] * 0.5
        print(f"      🖱️  CDP 点击复选框 ({x:.0f}, {y:.0f}) widget={rect['w']:.0f}x{rect['h']:.0f}")
        self._click_viewport(x, y)
        return True
