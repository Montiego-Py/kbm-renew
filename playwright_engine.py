#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""X11 系统键鼠过登录页 Turnstile，登录后通过 CDP 接管同一 Chrome 实例完成续期。"""

import asyncio
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time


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


class PlaywrightSession:
    """CDP 接管已登录的 Chrome 默认上下文（不关闭浏览器，生命周期由 close_login_browser 管理）。"""

    def __init__(self, cdp_port):
        self._cdp_port = cdp_port
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def __enter__(self):
        from playwright.async_api import async_playwright
        _bypass_local_proxy()
        self._playwright = self._call(async_playwright().start())
        self._browser = self._call(
            self._playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{self._cdp_port}")
        )
        self._context = self._browser.contexts[0]
        self._page = self._context.pages[0] if self._context.pages else self._call(self._context.new_page())
        return self

    def __exit__(self, *args):
        if self._playwright:
            try:
                self._call(self._playwright.stop())
            except Exception:
                pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)
        except Exception:
            pass

    def open(self, url):
        return self._call(self._page.goto(url))

    def execute_script(self, expression):
        return self._call(self._page.evaluate(expression))

    def get_current_url(self):
        return self._page.url or ""

    def get_title(self):
        return self._call(self._page.title()) or ""

    def save_screenshot(self, path):
        return self._call(self._page.screenshot(path=str(path), full_page=True))

    def find_elements(self, selector):
        locs = self._call(self._page.locator(selector).all())
        return [_Element(self, loc) for loc in locs]

    def find_element(self, selector, timeout=10):
        loc = self._page.locator(selector).first
        self._call(loc.wait_for(state="attached", timeout=timeout * 1000))
        return _Element(self, loc)


# ===== X11 图像定位与键鼠输入 =====

def _x11_run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception:
        return None


def _x11_shot(path):
    from PIL import Image
    subprocess.run(["scrot", "-o", str(path)], capture_output=True, timeout=15)
    return Image.open(path).convert("RGB")


_BRIGHT_RUN_RE = re.compile(rb"[\xd2-\xff]+")


def _find_widget_box(im):
    """定位 Turnstile 控件外框 (x, y, w, h)，兼容深色线框和浅色白底块（字节级扫描避免白屏卡死）。"""
    w, h = im.size
    buf = im.convert("L").tobytes()
    x0, x1 = int(w * 0.15), int(w * 0.85)
    for y in range(int(h * 0.2), int(h * 0.85)):
        row = buf[y * w + x0:y * w + x1]
        for m in _BRIGHT_RUN_RE.finditer(row):
            x = x0 + m.start()
            run = m.end() - m.start()
            if run < 280 or run > 400 or x + 8 >= w:
                continue
            edge_l = buf[(y + 4) * w + x + 5] if y + 4 < h else 0
            bh = None
            if edge_l < 120:
                for dy in range(56, 78):
                    if y + dy < h and buf[(y + dy) * w + x + 5] >= 205:
                        bh = dy
                        break
            else:
                for dy in range(56, 78):
                    if y + dy + 2 < h and buf[(y + dy) * w + x + 5] < 130 and buf[(y + dy + 1) * w + x + 5] < 130:
                        bh = dy
                        break
            if bh:
                return (x, y, run, bh)
    return None


def _viewport_white_ratio(im):
    """采样浏览器内容区（避开工具栏/滚动条/屏幕黑边），占比越高说明越接近纯白未绘制。"""
    buf = im.convert("L").tobytes()
    w, h = im.size
    x0, x1 = max(0, int(w * 0.15)), min(w, int(w * 0.75))
    y0, y1 = max(0, int(h * 0.2)), min(h, int(h * 0.78))
    samples = 0
    white = 0
    for y in range(y0, y1, 16):
        row = buf[y * w + x0:y * w + x1:16]
        samples += len(row)
        white += sum(1 for b in row if b > 240)
    return white / samples if samples else 0.0


def _checkbox_center_in_box(im, box):
    if not box:
        return None
    bx, by, bw, bh = box
    cy_est = by + bh // 2
    for cy in range(cy_est - 4, cy_est + 5):
        for cx in range(bx + 14, bx + 24):
            if _checkbox_border_at(im, cx, cy):
                return (cx, cy)
    return None


def _is_cb_border(p):
    r, g, b = p
    return max(r, g, b) - min(r, g, b) < 32 and 40 <= (r + g + b) / 3 <= 235


def _checkbox_border_at(im, cx, cy):
    h = 11
    if cx - h < 0 or cy - h < 0 or cx + h >= im.width or cy + h >= im.height:
        return False
    top = sum(1 for dx in range(-h, h + 1) if _is_cb_border(im.getpixel((cx + dx, cy - h))))
    bot = sum(1 for dx in range(-h, h + 1) if _is_cb_border(im.getpixel((cx + dx, cy + h))))
    lef = sum(1 for dy in range(-h, h + 1) if _is_cb_border(im.getpixel((cx - h, cy + dy))))
    rig = sum(1 for dy in range(-h, h + 1) if _is_cb_border(im.getpixel((cx + h, cy + dy))))
    if min(top, bot, lef, rig) < 18:
        return False
    border_pts = ([im.getpixel((cx + dx, cy - h)) for dx in range(-h, h + 1)]
                  + [im.getpixel((cx + dx, cy + h)) for dx in range(-h, h + 1)])
    inner_pts = [im.getpixel((cx + dx, cy + dy)) for dx in (-5, 0, 5) for dy in (-5, 0, 5)]
    avg_b = sum(sum(c) / 3 for c in border_pts) / len(border_pts)
    avg_i = sum(sum(c) / 3 for c in inner_pts) / len(inner_pts)
    # 复选框边框与内部必须有明显明暗对比，排除转圈点或纯色块误匹配
    return abs(avg_b - avg_i) >= 40


def _field_positions(box):
    bx, by, bw, bh = box
    cx_mid = bx + bw // 2
    return (cx_mid, by - 121), (cx_mid, by - 35), (cx_mid, by + 148)


def _inner_green_ratio(im, cx, cy):
    pts = []
    for dx in range(-6, 7, 2):
        for dy in range(-6, 7, 2):
            if 0 <= cx + dx < im.width and 0 <= cy + dy < im.height:
                pts.append(im.getpixel((cx + dx, cy + dy)))
    if not pts:
        return 0.0
    hit = sum(1 for r, g, b in pts if g > 120 and g - r > 25 and g - b > 10)
    return hit / len(pts)


def _field_has_text(im, cx, cy):
    lums = []
    for dy in (-7, 0, 7):
        for dx in range(-130, 131, 3):
            x, y = cx + dx, cy + dy
            if 0 <= x < im.width and 0 <= y < im.height:
                r, g, b = im.getpixel((x, y))
                lums.append((r + g + b) / 3)
    return bool(lums) and (max(lums) - min(lums) > 70)


def _x11_click(sx, sy):
    sx, sy = int(round(sx)), int(round(sy))
    _x11_run(["xdotool", "mousemove", str(sx + 110), str(sy + 75)])
    time.sleep(0.12)
    for i in range(1, 21):
        t = i / 20
        e = 1 - (1 - t) ** 2
        x = (sx + 110) - 110 * e + math.sin(t * math.pi) * 3
        y = (sy + 75) - 75 * e - math.sin(t * math.pi) * 4
        _x11_run(["xdotool", "mousemove", str(int(round(x))), str(int(round(y)))])
        time.sleep(0.014)
    time.sleep(0.2)
    _x11_run(["xdotool", "mousedown", "1"])
    time.sleep(0.085)
    _x11_run(["xdotool", "mouseup", "1"])


def _x11_paste(text):
    p = subprocess.Popen(["xclip", "-selection", "clipboard"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
        p.wait(timeout=5)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    time.sleep(0.2)
    _x11_run(["xdotool", "key", "--clearmodifiers", "ctrl+v"])
    time.sleep(0.5)


def _clear_clipboard():
    # xclip 会 fork 后台进程持有剪贴板，stdout/stderr 必须重定向到 DEVNULL，否则管道不关闭会卡到超时
    try:
        subprocess.run(["xclip", "-selection", "clipboard"], input=b"",
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except Exception:
        pass


def _x11_fill_field(pos, text):
    _x11_click(*pos)
    _x11_run(["xdotool", "key", "--clearmodifiers", "ctrl+a"])
    _x11_paste(text)


def _x11_window_titles():
    r = _x11_run(["xdotool", "search", "--onlyvisible", "--name", "KataBump", "getwindowname", "%@"])
    if not r:
        return ""
    return (r.stdout.decode("utf-8", "ignore") if isinstance(r.stdout, bytes) else str(r.stdout or ""))


def _x11_focus_chrome(timeout=10):
    """CF 托管挑战只在页面有焦点时渲染交互挂件，新窗口必须显式激活/聚焦。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        wids = []
        for pattern in (["--name", "KataBump"], ["--class", "[Cc]hrom"]):
            r = _x11_run(["xdotool", "search", "--onlyvisible", *pattern])
            if r and r.stdout:
                out = r.stdout.decode("utf-8", "ignore") if isinstance(r.stdout, bytes) else str(r.stdout or "")
                wids = [w for w in out.split() if w.strip()]
                if wids:
                    break
        if wids:
            wid = wids[-1]
            _x11_run(["xdotool", "windowfocus", "--sync", wid], timeout=5)
            _x11_run(["xdotool", "windowactivate", "--sync", wid], timeout=5)
            return True
        time.sleep(0.5)
    return False


def _stop_proc_tree(proc):
    if not proc:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            return
    try:
        proc.wait(timeout=8)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    time.sleep(2)


_LOGIN_HANDLES = {}


def close_login_browser(user_data_dir):
    handles = _LOGIN_HANDLES.pop(user_data_dir, None)
    if not handles:
        return
    proc, wm_proc = handles
    _stop_proc_tree(proc)
    if wm_proc is not None:
        try:
            wm_proc.terminate()
        except Exception:
            pass


def _fill_login_fields(user_data_dir, email_xy, pass_xy, email, password, verify=True):
    for label, pos, val in (("邮箱", email_xy, email), ("密码", pass_xy, password)):
        filled = False
        for _ in range(2 if verify else 1):
            _x11_fill_field(pos, val)
            if not verify:
                time.sleep(0.3)
                filled = True
                break
            im_check = _x11_shot(os.path.join(user_data_dir, "screen_fill.png"))
            if _field_has_text(im_check, int(pos[0]), int(pos[1])):
                filled = True
                break
        if verify:
            print(f"  {'✅' if filled else '⚠️'} 填写{label}{'成功' if filled else '后未检测到字符（继续提交）'}", flush=True)
    _clear_clipboard()


def os_x11_login(email, password, proxy=None, user_data_dir=None, timezone_id=None, base_url="https://dashboard.katabump.com"):
    """用 X11 系统键鼠过 Turnstile 登录；成功后保留浏览器并返回 (True, "", user_data_dir, cdp_port) 供 CDP 接管。"""
    user_data_dir = user_data_dir or tempfile.mkdtemp(prefix="kb_os_login_")
    port = _free_port()
    env = os.environ.copy()
    env["TZ"] = timezone_id or env.get("TZ", "UTC")
    env["no_proxy"] = env["NO_PROXY"] = "127.0.0.1,localhost"

    args = [
        _find_chrome(),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run", "--no-default-browser-check",
        "--disable-dev-shm-usage",
        "--disable-quic",
        "--ignore-gpu-blocklist", "--use-gl=angle", "--use-angle=gl-egl",
        "--disable-gpu-compositing",
        "--window-size=1366,768", "--window-position=120,80",
        "--lang=en-US",
    ]
    if not os.path.exists("/opt/google/chrome/chrome-sandbox"):
        args.append("--no-sandbox")
    if proxy:
        args.append(f"--proxy-server={proxy}")
    args.append(base_url + "/auth/login")

    wm_proc = None
    if shutil.which("openbox"):
        wm_proc = subprocess.Popen(["openbox"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
    proc = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    keep_alive = False
    try:
        print(f"🧭 [阶段1] 启动 Chrome 进行 X11 过盾登录 (TZ={env['TZ']})", flush=True)
        if _x11_focus_chrome():
            print("🪟 已激活 Chrome 窗口焦点", flush=True)
        cb_pos = None
        wbox = None
        im = None
        deadline = time.time() + 75
        reloaded = False
        white_hits = 0
        white_reloads = 0
        waited = 0.0
        while time.time() < deadline:
            time.sleep(2)
            waited += 2
            im = _x11_shot(os.path.join(user_data_dir, "screen_poll.png"))
            white_hits = white_hits + 1 if _viewport_white_ratio(im) > 0.95 else 0
            if white_hits >= 6:
                if white_reloads < 1:
                    white_reloads += 1
                    white_hits = 0
                    print("⚠️ 页面持续白屏超 12s，刷新一次...", flush=True)
                    _x11_run(["xdotool", "key", "--clearmodifiers", "ctrl+r"])
                    continue
                if waited >= 36:
                    im.save("login_ts_notfound.png")
                    return False, "页面持续白屏未绘制（刷新后仍空白），提前退出", user_data_dir, None
            wbox = _find_widget_box(im)
            if wbox:
                cx0, cy0 = wbox[0] + 18, wbox[1] + wbox[3] // 2
                if _inner_green_ratio(im, cx0, cy0) > 0.2:
                    print("✅ Turnstile 非交互自动通过", flush=True)
                    cb_pos = (cx0, cy0)
                    break
                cb_pos = _checkbox_center_in_box(im, wbox)
                if cb_pos:
                    print(f"✅ 检测到可点击复选框位置: {cb_pos} (等待 {waited:.0f}s, 外框={wbox})", flush=True)
                    break
            if waited >= 30 and not reloaded and wbox is None:
                reloaded = True
                print("⏳ 30s 未出现挂件外框，刷新页面重试...", flush=True)
                _x11_run(["xdotool", "key", "--clearmodifiers", "ctrl+r"])
        if not wbox or not cb_pos:
            if im is not None:
                im.save("login_ts_notfound.png")
            return False, f"未等到可点击的 Turnstile 复选框（外框={wbox}, 超时）", user_data_dir, None

        email_xy, pass_xy, btn_xy = _field_positions(wbox)
        _fill_login_fields(user_data_dir, email_xy, pass_xy, email, password, verify=True)

        solved = False
        for attempt in range(3):
            if attempt > 0:
                print(f"↻ 第 {attempt + 1} 轮前刷新页面并重新填写表单...", flush=True)
                _x11_run(["xdotool", "key", "--clearmodifiers", "ctrl+r"])
                time.sleep(10)
            im_now = _x11_shot(os.path.join(user_data_dir, "screen_ts.png"))
            wbox_now = _find_widget_box(im_now) or wbox
            email_xy, pass_xy, btn_xy = _field_positions(wbox_now)
            if attempt > 0:
                _fill_login_fields(user_data_dir, email_xy, pass_xy, email, password, verify=False)
                im_now = _x11_shot(os.path.join(user_data_dir, "screen_ts2.png"))
            pos_now = _checkbox_center_in_box(im_now, wbox_now)
            gx, gy = pos_now if pos_now else (wbox_now[0] + 18, wbox_now[1] + wbox_now[3] // 2)

            # 先被动后点击：出口信誉好时 CF 会静默签发，不点击也能出绿勾
            passive_solved = False
            for _ in range(4):
                if _inner_green_ratio(im_now, int(gx), int(gy)) > 0.2:
                    passive_solved = True
                    break
                time.sleep(1)
                im_now = _x11_shot(os.path.join(user_data_dir, "screen_ts_passive.png"))
            if passive_solved:
                solved = True
                print("✅ Turnstile 静默签发通过（无需点击）", flush=True)
                break

            for mx, my in ((gx + 260, gy - 120), (gx + 140, gy - 60), (gx + 40, gy - 20), (gx + 8, gy - 4)):
                _x11_run(["xdotool", "mousemove", str(int(mx)), str(int(my))])
                time.sleep(0.25)
            if _inner_green_ratio(im_now, int(gx), int(gy)) > 0.2:
                solved = True
                break

            target = (int(pos_now[0]), int(pos_now[1])) if pos_now else (int(gx), int(gy))
            print(f"Turnstile 第 {attempt + 1} 轮 X11 点击，目标={target}", flush=True)
            _x11_click(*target)
            for _ in range(16):
                time.sleep(0.8)
                im_after = _x11_shot(os.path.join(user_data_dir, "screen_ts_after.png"))
                if _inner_green_ratio(im_after, target[0], target[1]) > 0.2:
                    solved = True
                    break
            if solved:
                print("✅ Turnstile 验证通过", flush=True)
                break
            print(f"⚠️ 登录页 Turnstile 第 {attempt + 1} 轮未通过，重试", flush=True)
            time.sleep(1.5)

        if not solved:
            _x11_shot(os.path.join(user_data_dir, "screen_ts_fail.png")).save("login_turnstile_fail.png")
            return False, "Turnstile 3 轮后仍未通过", user_data_dir, None

        print("🖱️ 提交登录表单...", flush=True)
        _x11_click(*btn_xy)

        deadline = time.time() + 25
        last_title = ""
        while time.time() < deadline:
            time.sleep(1.5)
            last_title = _x11_window_titles()
            if "Dashboard" in last_title:
                print(f"✅ 登录成功！(窗口标题: {last_title.strip().splitlines()[0][:80]})", flush=True)
                time.sleep(3)
                _LOGIN_HANDLES[user_data_dir] = (proc, wm_proc)
                keep_alive = True
                return True, "", user_data_dir, port

        _x11_shot(os.path.join(user_data_dir, "screen_login_fail.png")).save("login_failed.png")
        short_title = last_title.strip().splitlines()[0][:60] if last_title.strip() else "(未知)"
        return False, f"提交后 25s 未进入 Dashboard（当前标题: {short_title}）", user_data_dir, None
    finally:
        if not keep_alive:
            _stop_proc_tree(proc)
            if wm_proc is not None:
                try:
                    wm_proc.terminate()
                except Exception:
                    pass
