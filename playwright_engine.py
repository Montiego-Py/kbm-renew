#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Playwright + CDP 连接系统 Chrome，Turnstile 逻辑完全遵循 flankeling/katabump-renew-multi。"""

import asyncio
import os
import random
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

# 与 flankeling/katabump-renew-multi/src/renew.py 完全一致
TURNSTILE_HOOK = r"""
(() => {
  if (window.self === window.top) return;
  try {
    const sx = 800 + Math.floor(Math.random() * 400);
    const sy = 400 + Math.floor(Math.random() * 200);
    Object.defineProperty(MouseEvent.prototype, 'screenX', { value: sx });
    Object.defineProperty(MouseEvent.prototype, 'screenY', { value: sy });
  } catch (e) {}
  try {
    const original = Element.prototype.attachShadow;
    Element.prototype.attachShadow = function (init) {
      const root = original.call(this, init);
      if (root) {
        const probe = () => {
          const cb = root.querySelector('input[type="checkbox"]');
          if (!cb) return false;
          const r = cb.getBoundingClientRect();
          if (r.width > 0 && r.height > 0 && window.innerWidth > 0 && window.innerHeight > 0) {
            window.__turnstile_data = {
              xRatio: (r.left + r.width / 2) / window.innerWidth,
              yRatio: (r.top + r.height / 2) / window.innerHeight
            };
            return true;
          }
          return false;
        };
        if (!probe()) {
          const mo = new MutationObserver(() => { if (probe()) mo.disconnect(); });
          mo.observe(root, { childList: true, subtree: true });
        }
      }
      return root;
    };
  } catch (e) {}
})();
"""


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _find_chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError("未找到系统 Chrome，请在 workflow 中安装 google-chrome")


def launch_chrome(executable, port, user_data_dir, proxy=None):
    """与参考仓库 launch_chrome 一致，仅补充本地 CDP 探测绕过 HTTP_PROXY。"""
    args = [
        executable,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--window-size=1440,900",
        "--window-position=0,0",
        "--disable-blink-features=AutomationControlled",
        "--lang=en-US",
        "about:blank",
    ]
    if proxy:
        args.insert(1, f"--proxy-server={proxy}")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + 45
    while time.time() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=2) as resp:
                if resp.status == 200:
                    print(f"  🚀 Chrome CDP 已就绪 (port={port}, proxy={proxy or '直连'})")
                    return proc
        except Exception:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    raise RuntimeError("Chrome 未能启动远程调试端口（检查 xvfb-run / 依赖是否齐全）")


def _bypass_local_proxy():
    for key in ("no_proxy", "NO_PROXY"):
        cur = os.environ.get(key, "")
        if "127.0.0.1" not in cur:
            os.environ[key] = (cur + "," if cur else "") + "127.0.0.1,localhost"


class _Element:
    def __init__(self, session, locator):
        self._session = session
        self._locator = locator

    @property
    def text(self):
        return self._session._call(self._locator.inner_text()) or ""

    def click(self):
        return self._session._call(self._locator.click())

    def get_attribute(self, name):
        return self._session._call(self._locator.get_attribute(name))


class PlaywrightSession:
    """提供 app.py 所需 sb 接口，以及参考仓库的 Turnstile 方法。"""

    def __init__(self, proxy=None, headless=False, timezone_id=None):
        self._proxy = proxy
        self._headless = headless
        self._timezone_id = timezone_id
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._proc = None
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def __enter__(self):
        from playwright.async_api import async_playwright
        _bypass_local_proxy()
        port = _free_port()
        self._proc = launch_chrome(_find_chrome(), port, tempfile.mkdtemp(prefix="kb_pw_"), self._proxy)
        self._playwright = self._call(async_playwright().start())
        self._browser = self._call(self._playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}"))
        ctx_kwargs = {"viewport": {"width": 1440, "height": 900}, "locale": "en-US"}
        if self._timezone_id:
            ctx_kwargs["timezone_id"] = self._timezone_id
        try:
            self._context = self._call(self._browser.new_context(**ctx_kwargs))
        except Exception:
            ctx_kwargs.pop("timezone_id", None)
            self._context = self._call(self._browser.new_context(**ctx_kwargs))
        self._call(self._context.add_init_script(TURNSTILE_HOOK))
        self._page = self._call(self._context.new_page())
        return self

    def __exit__(self, *args):
        for coro in (
            self._context.close() if self._context else None,
            self._browser.close() if self._browser else None,
            self._playwright.stop() if self._playwright else None,
        ):
            if coro:
                try:
                    self._call(coro)
                except Exception:
                    pass
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                self._proc.wait(timeout=10)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
        except Exception:
            pass

    # ---- 参考仓库 Turnstile 实现（完全一致） ----
    async def _find_turnstile_target(self):
        for frame in self._page.frames:
            try:
                data = await frame.evaluate("() => window.__turnstile_data || null")
                if not data:
                    continue
                element = await frame.frame_element()
                if element is None:
                    continue
                box = await element.bounding_box()
                if not box:
                    continue
                x = box["x"] + box["width"] * float(data["xRatio"])
                y = box["y"] + box["height"] * float(data["yRatio"])
                return x, y
            except Exception:
                continue
        return None

    async def _cdp_click(self, x, y):
        session = await self._context.new_cdp_session(self._page)
        try:
            start_x = x + random.uniform(70, 150)
            start_y = y + random.uniform(45, 110)
            steps = random.randint(6, 12)
            for step in range(1, steps + 1):
                t = step / steps
                await session.send("Input.dispatchMouseEvent", {
                    "type": "mouseMoved",
                    "x": start_x + (x - start_x) * t + random.uniform(-1.5, 1.5),
                    "y": start_y + (y - start_y) * t + random.uniform(-1.5, 1.5),
                })
                await asyncio.sleep(random.uniform(0.012, 0.035))
            await asyncio.sleep(random.uniform(0.08, 0.22))
            await session.send("Input.dispatchMouseEvent", {
                "type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1,
            })
            await asyncio.sleep(random.uniform(0.05, 0.13))
            await session.send("Input.dispatchMouseEvent", {
                "type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1,
            })
        finally:
            await session.detach()

    async def _solve_turnstile(self, max_wait=15):
        deadline = time.time() + max_wait
        while time.time() < deadline:
            target = await self._find_turnstile_target()
            if target:
                print("检测到 Turnstile，发送真实鼠标点击")
                await self._cdp_click(*target)
                for _ in range(14):
                    try:
                        solved = await self._page.evaluate("""() => {
                          const el = document.querySelector('input[name="cf-turnstile-response"]');
                          return !!(el && el.value && el.value.length > 20);
                        }""")
                        if solved:
                            print("Turnstile 验证通过")
                            return True
                    except Exception:
                        pass
                    await asyncio.sleep(0.7)
                return False
            await asyncio.sleep(0.6)
        return None

    async def _turnstile_ready(self):
        try:
            return bool(await self._page.evaluate("""() => {
              const el = document.querySelector('input[name="cf-turnstile-response"]');
              return !el || !!(el.value && el.value.length > 20);
            }"""))
        except Exception:
            return True

    def find_turnstile_target(self):
        return self._call(self._find_turnstile_target())

    def solve_turnstile(self, max_wait=15):
        return self._call(self._solve_turnstile(max_wait))

    def turnstile_ready(self):
        return self._call(self._turnstile_ready())

    # ---- sb 风格接口 ----
    async def _cdp(self, cmd, params=None):
        session = await self._context.new_cdp_session(self._page)
        try:
            return await session.send(cmd, params or {})
        finally:
            await session.detach()

    def execute_cdp_cmd(self, cmd, params=None):
        return self._call(self._cdp(cmd, params))

    def execute_script(self, expression):
        return self._call(self._page.evaluate(expression))

    def open(self, url):
        return self._call(self._page.goto(url))

    def uc_open_with_reconnect(self, url, reconnect_time=0):
        self.open(url)
        if reconnect_time:
            time.sleep(reconnect_time)

    def get_current_url(self):
        return self._page.url or ""

    def get_title(self):
        return self._call(self._page.title()) or ""

    def get_page_source(self):
        return self._call(self._page.content())

    def get_text(self, selector):
        return self._call(self._page.locator(selector).first.inner_text()) or ""

    def save_screenshot(self, path):
        return self._call(self._page.screenshot(path=str(path), full_page=True))

    def find_elements(self, selector):
        locs = self._call(self._page.locator(selector).all())
        return [_Element(self, loc) for loc in locs]

    def find_element(self, selector, timeout=10):
        loc = self._page.locator(selector).first
        self._call(loc.wait_for(state="attached", timeout=timeout * 1000))
        return _Element(self, loc)

    def wait_for_element(self, selector, timeout=10):
        return self.find_element(selector, timeout=timeout)

    def press_keys(self, selector, keys):
        if keys == "\n":
            self._call(self._page.locator(selector).first.press("Enter"))
