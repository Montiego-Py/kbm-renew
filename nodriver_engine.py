#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""nodriver 纯 CDP 浏览器适配层，提供 app.py 所需的 sb 风格接口。"""

import asyncio
import json
import threading
import time

from nodriver import start as nd_start


def _cdp_gen(method, params):
    result = yield {"method": method, "params": params or {}}
    return result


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

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def __enter__(self):
        args = []
        if self._proxy:
            args.append(f"--proxy-server={self._proxy}")
        self._browser = self._call(
            nd_start(headless=self._headless, browser_args=args, sandbox=False)
        )
        self._tab = self._browser.main_tab
        return self

    def __exit__(self, *args):
        try:
            self._browser.stop()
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

    def uc_gui_click_captcha(self):
        """nodriver 内置 CF 复选框模板匹配点击。"""
        return self._call(self._tab.verify_cf())
