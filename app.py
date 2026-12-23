#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import subprocess
import requests
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

# 从环境变量获取账号密码和 TG 配置
EMAIL        = os.environ.get("KATABUMP_EMAIL") or ""    # 登录邮箱(单账号模式)
PASSWORD     = os.environ.get("KATABUMP_PASSWORD") or "" # 账号密码(单账号模式)
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID") or ""        # tg通知 chat id(可选)
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""      # tg通知bot token(可选)
USERS_JSON   = os.environ.get("USERS_JSON") or ""        # 多账号 JSON(可选)

BASE_URL = "https://dashboard.katabump.com"  # 网站链接

# 当前正在处理的账号(用于 TG 通知脱敏显示)
CURRENT_EMAIL = EMAIL


def load_accounts():
    """加载账号列表: 优先 USERS_JSON 多账号, 否则回退单账号环境变量。
    USERS_JSON 格式: [{"username": "xxx", "password": "xxx"}, ...]
    """
    import json as _json
    accounts = []
    if USERS_JSON:
        try:
            data = _json.loads(USERS_JSON)
            for item in data:
                if not isinstance(item, dict):
                    continue
                acct = {
                    "email": str(item.get("username") or item.get("email") or "").strip(),
                    "password": str(item.get("password") or "").strip(),
                }
                if acct["email"] and acct["password"]:
                    accounts.append(acct)
            print(f"✅ 从 USERS_JSON 加载 {len(accounts)} 个账号")
        except Exception as e:
            print(f"⚠️ USERS_JSON 解析失败: {e}")
    if not accounts and EMAIL and PASSWORD:
        accounts.append({"email": EMAIL, "password": PASSWORD})
        print("✅ 使用单账号环境变量 (KATABUMP_EMAIL/KATABUMP_PASSWORD)")
    return accounts

#  Telegram 推送模块
def send_tg_message(status_icon, status_text, time_left=""):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过 Telegram 推送。")
        return

    # 获取北京时间 (UTC+8)
    local_time = time.gmtime(time.time() + 8 * 3600)
    current_time_str = time.strftime("%Y-%m-%d %H:%M:%S", local_time)

    # 邮箱脱敏：保留用户名前2位和后2位，中间用****代替
    if '@' in CURRENT_EMAIL:
        name, domain = CURRENT_EMAIL.split('@', 1)
        if len(name) > 4:
            masked_email = f"{name[:2]}****{name[-2:]}@{domain}"
        else:
            masked_email = f"{name}@{domain}"
    else:
        masked_email = CURRENT_EMAIL[:2] + '****'

    text = (
        f"🇫🇷 katabump 续期通知\n\n"
        f"{status_icon} {status_text}\n"
        f"👤 续期账户: {masked_email}\n"
        f"⏱️ 续期时间: {current_time_str}"
    )

    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text
    }
    
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            print("📩 Telegram 通知发送成功！")
        else:
            print(f"⚠️ Telegram 通知发送失败: {r.text}")
    except Exception as e:
        print(f"⚠️ Telegram 通知发送异常: {e}")

def send_tg_photo(photo_path, caption=""):
    """通过 Telegram 发送截图，失败时降级为文字通知。"""
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过截图推送。")
        return
    if not os.path.isfile(photo_path):
        print(f"⚠️ 截图不存在，跳过推送: {photo_path}")
        return

    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto"
    try:
        with open(photo_path, "rb") as f:
            files = {"photo": (os.path.basename(photo_path), f)}
            data = {"chat_id": TG_CHAT_ID, "caption": caption}
            r = requests.post(url, data=data, files=files, timeout=20)
        if r.status_code == 200:
            print("📩 Telegram 截图推送成功！")
        else:
            print(f"⚠️ Telegram 截图推送失败: {r.text}")
            send_tg_message("⚠️", "截图推送失败，改用文字通知", caption)
    except Exception as e:
        print(f"⚠️ Telegram 截图推送异常: {e}")
        send_tg_message("⚠️", "截图推送异常，改用文字通知", caption)

#  页面注入脚本
_EXPAND_JS = """
(function() {
    var ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (!ts) return 'no-turnstile';
    var el = ts;
    for (var i = 0; i < 20; i++) {
        el = el.parentElement;
        if (!el) break;
        var s = window.getComputedStyle(el);
        if (s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflowY === 'hidden')
            el.style.overflow = 'visible';
    }
    document.querySelectorAll('iframe').forEach(function(f){
        if (f.src && f.src.includes('challenges.cloudflare.com')) {
            f.style.width = '300px'; f.style.height = '65px';
            f.style.minWidth = '300px';
            f.style.visibility = 'visible'; f.style.opacity = '1';
        }
    });
    return 'done';
})()
"""

_EXISTS_JS = """
(function(){
    return document.querySelector('input[name="cf-turnstile-response"]') !== null;
})()
"""

_SOLVED_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return !!(i && i.value && i.value.length > 20);
})()
"""

_TOKEN_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return i && i.value ? i.value.length : 0;
})()
"""

# 站点用 data-size="flexible"，widget 被拉成全宽条；取真实 rect 供坐标换算
_TS_RECT_JS = """
(function(){
    var el = document.querySelector('.cf-turnstile');
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return {x: r.x, y: r.y, w: r.width, h: r.height,
            ih: window.innerHeight, sy: window.pageYOffset};
})()
"""

# ===== Playwright 通用工具 =====

# 抹掉常见自动化指纹，贴近内置浏览器真实 Chrome 环境
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
window.chrome = window.chrome || { runtime: {} };
"""

# 视口坐标 -> 屏幕坐标换算所需的窗口几何
_WININFO_JS = """
(function(){
    return {
        sx: window.screenX || 0,
        sy: window.screenY || 0,
        oh: window.outerHeight,
        ih: window.innerHeight,
        px: window.pageXOffset || 0,
        py: window.pageYOffset || 0,
    };
})()
"""

# 记录真实点击落点，用于闭环校准屏幕坐标换算
_TRACE_INIT_JS = """
(function(){
    window.__clickTrace = [];
    document.addEventListener('mousedown', function(e){
        window.__clickTrace.push({x: Math.round(e.clientX), y: Math.round(e.clientY)});
    }, true);
})()
"""
_TRACE_CLEAR_JS = "window.__clickTrace = []"
_TRACE_READ_JS = "window.__clickTrace && window.__clickTrace.slice(-1)[0]"


def _find(page, selector, timeout=8000):
    """按选择器等待并返回第一个元素（locator）。"""
    loc = page.locator(selector).first
    loc.wait_for(state="attached", timeout=timeout)
    return loc


def _native_fill(page, selector, text):
    """用原生 setter 填写输入框，绕过前端框架的值绑定。"""
    safe = text.replace('\\', '\\\\').replace('"', '\\"')
    page.evaluate("""
    (function(){
        var el = document.querySelector('%s');
        if (!el) return;
        var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(el, "%s");
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
    })()
    """ % (selector, safe))


def _eval(page, expr, default=None):
    try:
        v = page.evaluate(expr)
        return default if v is None else v
    except Exception:
        return default


def _token_len(page):
    return _eval(page, _TOKEN_JS, 0) or 0


def _solved(page):
    return bool(_eval(page, _SOLVED_JS, False))


def _activate_chrome_window():
    """Xvfb 下激活 Chrome 窗口，确保 xdotool 点击落在浏览器上。"""
    for cls in ["chrome", "chromium", "google-chrome", "Chromium", "Chrome", "Google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls],
                               capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", wids[0]],
                               timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass


def _calibrate_offset(page):
    """点一次父页面已知元素（Email 输入框），用实际落点反推 viewport->screen 精确偏移。"""
    el = _eval(page, """
    (function(){
        var e = document.querySelector('input[type="email"]');
        if (!e) return null;
        var r = e.getBoundingClientRect();
        return {x: r.x + r.width / 2, y: r.y + r.height / 2};
    })()
    """)
    if not el:
        print("  ⚠️ 基准校准: 未找到 input[type=email]")
        return None

    wi = _eval(page, _WININFO_JS) or {"sx": 0, "sy": 0, "oh": 800, "ih": 720}
    off_x, off_y = wi["sx"], wi["sy"] + (wi["oh"] - wi["ih"])
    sx, sy = int(el["x"] + off_x), int(el["y"] + off_y)
    _eval(page, _TRACE_CLEAR_JS)
    _activate_chrome_window()
    try:
        subprocess.run(["xdotool", "mousemove", str(sx), str(sy)],
                       timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"],
                       timeout=2, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"  ⚠️ 基准点击异常: {e}")
        return None

    trace = None
    for _ in range(6):
        time.sleep(0.15)
        trace = _eval(page, _TRACE_READ_JS)
        if trace:
            break
    if not trace:
        print(f"  ⚠️ 基准点击未触发父页面 mousedown（screen={sx},{sy}）"
              "：窗口激活或坐标换算有问题")
        return None

    real_x, real_y = sx - trace["x"], sy - trace["y"]
    print(f"  🔧 基准校准: 目标视口({el['x']:.0f},{el['y']:.0f}) "
          f"实际落点{trace} -> offset=({real_x:.0f},{real_y:.0f})")
    return (real_x, real_y)


def _click_turnstile(page) -> bool:
    """用 xdotool 发 OS 级真实鼠标输入点击 Turnstile 复选框，复刻内置浏览器
    CUA 点击的输入层级（绕开 CDP 输入事件）。坐标由视口坐标换算为屏幕坐标，
    并通过 mousedown 落点追踪闭环校准。"""
    rect = _eval(page, _TS_RECT_JS)
    if not rect or not rect.get("w"):
        print("  ⚠️ 未定位到 .cf-turnstile widget")
        return False

    # 内置浏览器实测：widget 左上角偏移 (+25,+35) 可命中复选框
    vx, vy = rect["x"] + 25, rect["y"] + 35
    wi = _eval(page, _WININFO_JS) or {"sx": 0, "sy": 0, "oh": 800, "ih": 720, "px": 0, "py": 0}

    # 首次用窗口几何估算，之后用实测落点校准的偏移
    off = getattr(_click_turnstile, "_offset", None)
    if off:
        off_x, off_y = off
    else:
        off_x = wi["sx"]
        off_y = wi["sy"] + (wi["oh"] - wi["ih"])
    sx, sy = int(vx + off_x), int(vy + off_y)
    print(f"  🖱️ xdotool 点击 screen=({sx},{sy}) viewport=({vx:.0f},{vy:.0f}) "
          f"offset=({off_x:.0f},{off_y:.0f}) widget={rect['w']:.0f}x{rect['h']:.0f}")

    _eval(page, _TRACE_CLEAR_JS)
    _activate_chrome_window()
    try:
        # 不用 --sync：鼠标已在目标点时 Xvfb 不产生 motion 事件，--sync 会挂死超时
        subprocess.run(["xdotool", "mousemove", str(sx), str(sy)],
                       timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"],
                       timeout=2, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"  ⚠️ xdotool 点击异常: {e}")
        return False

    # 读取实际落点并校准偏移，供下次点击使用
    trace = None
    for _ in range(5):
        time.sleep(0.15)
        trace = _eval(page, _TRACE_READ_JS)
        if trace:
            break
    if trace:
        new_x, new_y = sx - trace["x"], sy - trace["y"]
        if (round(new_x), round(new_y)) != (round(off_x), round(off_y)):
            _click_turnstile._offset = (new_x, new_y)
            print(f"  🔧 校准偏移 -> ({new_x:.0f},{new_y:.0f}) 实际落点={trace}")
        else:
            print(f"  🎯 落点校准一致: {trace}")
    else:
        print("  🎯 父页面无落点记录（点击落在跨域 iframe 内属正常）")
    return True


def handle_turnstile(page) -> bool:
    print("🔍 处理 Cloudflare Turnstile 验证...")
    time.sleep(2)

    if _solved(page):
        print("✅ 已静默通过")
        return True

    # 尝试展开 Turnstile（防止被父容器 overflow:hidden 裁剪）
    for _ in range(3):
        try:
            page.evaluate(_EXPAND_JS)
        except Exception:
            pass
        time.sleep(0.5)

    # 注入点击落点监听，用于闭环校准 xdotool 屏幕坐标换算
    try:
        page.evaluate(_TRACE_INIT_JS)
    except Exception:
        pass

    print(f"  🔎 诊断: tokenLen={_token_len(page)} widget={_eval(page, _TS_RECT_JS)} "
          f"win={_eval(page, _WININFO_JS)}")

    # 用父页面已知元素做基准点击，反推精确偏移后再点复选框
    _click_turnstile._offset = _calibrate_offset(page)


    # 过盾有随机性，最多点 10 次，每次点击后轮询 token
    for attempt in range(10):
        if _solved(page):
            print(f"✅ Turnstile 通过（第 {attempt} 次尝试）")
            return True

        print(f"🖱️ 第 {attempt + 1} 次点击 Turnstile...")
        _click_turnstile(page)

        for _ in range(16):
            time.sleep(0.5)
            if _solved(page):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次尝试）")
                return True

        print(f"  🔎 第 {attempt + 1} 次后: tokenLen={_token_len(page)} url={page.url}")

    print("  ❌ Turnstile 10 次均失败")
    return False


def login(page, email=None, password=None) -> bool:
    email = email or EMAIL
    password = password or PASSWORD
    print(f"🌐 打开登录页面: {BASE_URL}/auth/login")
    page.goto(BASE_URL + "/auth/login", wait_until="domcontentloaded", timeout=60000)
    time.sleep(8)

    # 先等待 Cloudflare 验证通过（最多等 30 秒）
    print("⏳ 等待 Cloudflare 验证通过...")
    cf_passed = False
    for i in range(30):
        page_src = page.content() or ""
        if 'input[name="email"]' in page_src.lower() or 'name="email"' in page_src.lower():
            cf_passed = True
            print(f"✅ Cloudflare 验证已通过（{i+1}s）")
            break
        time.sleep(1)
    if not cf_passed:
        print("⚠️ Cloudflare 验证可能未通过，继续尝试...")

    try:
        page.wait_for_selector('input[type="email"]', timeout=15000)
    except Exception:
        try:
            page.wait_for_selector('input[type="Email"]', timeout=5000)
        except Exception:
            print("❌ 页面未加载出登录表单")
            cur_url = page.url
            page_title = page.title() or ""
            print(f"  当前 URL: {cur_url}")
            print(f"  当前标题: {page_title}")
            page.screenshot(path="login_load_fail.png")
            send_tg_photo("login_load_fail.png", f"❌ 登录页未加载出表单\nURL: {cur_url}\n标题: {page_title}")
            return False

    print("🍪 关闭可能的 Cookie 弹窗...")
    try:
        for btn in page.locator("button").all():
            if "Accept" in (btn.inner_text() or ""):
                btn.click()
                time.sleep(0.5)
                break
    except Exception:
        pass

    print("📧 填写邮箱...")
    _native_fill(page, 'input[type="email"]', email)
    time.sleep(1)

    print("🔑 填写密码...")
    _native_fill(page, 'input[type="password"]', password)
    time.sleep(3)

    # 等待 Turnstile 验证框出现（最多 10 秒）
    print("⏳ 等待 Turnstile 验证框出现...")
    ts_found = False
    for i in range(10):
        if _eval(page, _EXISTS_JS, False):
            ts_found = True
            print(f"✅ 检测到 Turnstile（{i+1}s）")
            break
        time.sleep(1)

    if ts_found:
        if not handle_turnstile(page):
            print("❌ 登录界面的 Turnstile 验证失败")
            page.screenshot(path="login_turnstile_fail.png")
            send_tg_photo("login_turnstile_fail.png", "❌ Turnstile 验证失败（登录页）")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")

    print("🖱️ 敲击回车提交表单...")
    page.locator('input[name="password"]').press("Enter")

    print("⏳ 等待登录跳转...")
    for _ in range(12):
        time.sleep(1)
        cur_url = page.url.split('?')[0].lower()
        page_title = page.title() or ""
        if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
            break

    cur_url = page.url.split('?')[0].lower()
    page_title = page.title() or ""
    if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
        print(f"✅ 登录成功！(URL: {page.url}, Title: {page_title})")
        return True

    print(f"❌ 登录失败，页面未跳转到账户页。(URL: {page.url}, Title: {page_title})")
    page.screenshot(path="login_failed.png")
    send_tg_photo("login_failed.png", f"❌ 登录失败，未跳转到账户页\nURL: {page.url}\n标题: {page_title}")
    return False


# ===== 自动续期流程 =====

def _read_alert(page):
    """读取页面第一个 Bootstrap alert 的文本，找不到返回空串"""
    try:
        loc = _find(page, "div.alert", timeout=4000)
        return (loc.inner_text() or "").strip()
    except Exception:
        return ""


def _goto_server_detail(page) -> bool:
    """在 Dashboard 首页查找并点击 See 进入服务器详情页"""
    print("\n🖥️  正在进入服务器续期页...")
    time.sleep(5)

    alert_text = _read_alert(page)
    if alert_text and "can't renew" in alert_text.lower():
        print(f"ℹ️  页面顶部提示: {alert_text}")
        send_tg_message("ℹ️", "⚠️ 未到续期时间", alert_text)
        return False

    selectors = [
        'a[href*="/servers/edit?id="]',
        'td a[href*="/servers/edit"]',
        'table a[href*="/servers/edit"]',
        'table td a',
    ]

    see_link = None
    for sel in selectors:
        try:
            see_link = _find(page, sel, timeout=8000)
            print(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    if see_link is None:
        print("⚠️ 选择器未命中，尝试文本匹配...")
        try:
            for a in page.locator("a").all():
                if (a.inner_text() or "").strip().lower() == "see":
                    see_link = a
                    print("✅ 通过文本 'See' 找到链接")
                    break
        except Exception:
            pass

    if see_link is None:
        cur_url = page.url
        title = page.title() or ""
        print("❌ 未找到 'See' 链接")
        print(f"当前 URL: {cur_url}")
        print(f"页面标题: {title}")
        try:
            links = page.locator("a").all()
            print(f"     页面共 {len(links)} 个链接:")
            for a in links[:20]:
                href = a.get_attribute("href") or ""
                txt = (a.inner_text() or "").strip()[:30]
                if href:
                    print(f"       - [{txt}] -> {href}")
        except Exception:
            pass
        page.screenshot(path="servers_page_fail.png")
        send_tg_photo("servers_page_fail.png", "❌ 未找到服务器详情页入口")
        return False

    print("🖱️  点击 'See' 进入服务器详情页...")
    see_link.click()
    time.sleep(5)
    print(f"📄 当前页面: {page.url}")
    return True


def _open_renew_modal(page) -> bool:
    """滚动到 Renew 按钮并点击，打开模态框"""
    print("\n🔄 查找 Renew 按钮...")
    renew_btn = None
    try:
        renew_btn = _find(page, 'button[data-bs-target="#renew-modal"]', timeout=10000)
    except Exception:
        try:
            renew_btn = _find(page, 'button.btn.btn-outline-primary', timeout=5000)
        except Exception:
            print("  ❌ 未找到 Renew 按钮")
            return False

    page.evaluate("""
        (function(){
            var btn = document.querySelector('button[data-bs-target="#renew-modal"]')
                     || document.querySelector('button.btn.btn-outline-primary');
            if (btn) btn.scrollIntoView({behavior:'smooth',block:'center'});
        })()
    """)
    time.sleep(0.8)
    renew_btn.click()
    print("🖱️ 已点击 Renew 按钮，等待确认框...")
    time.sleep(3)

    try:
        _find(page, 'div.modal.show', timeout=5000)
        print("✅ Renew 模态框已弹出")
        return True
    except Exception:
        print("⚠️ 模态框未弹出")
        return False


def _submit_renew(page):
    """点击模态框内的 Renew 提交按钮"""
    print("🖱️  点击模态框中的 Renew 按钮...")
    try:
        submit = _find(page, 'div.modal-footer button.btn.btn-primary', timeout=10000)
        submit.click()
    except Exception:
        page.evaluate("""
            (function(){
                var m = document.querySelector('button.btn.btn-primary');
                if (!m) return;
                var bs = m.querySelectorAll('button');
                for (var i = 0; i < bs.length; i++)
                    if (/renew/i.test(bs[i].textContent)) bs[i].click();
            })()
        """)
    time.sleep(8)


def _check_renew_result(page):
    """读取页面 alert 提示，判断续期结果并推送 TG 通知"""
    print("\n📋 检查续期结果...")
    alert_text = _read_alert(page)
    if not alert_text:
        time.sleep(3)
        alert_text = _read_alert(page)

    if alert_text:
        print(f"📩 页面提示: {alert_text}")
        low = alert_text.lower()
        if "can't renew" in low or "unable" in low:
            send_tg_message("⏳", "未到续期时间", alert_text)
        elif any(kw in low for kw in ("renewed", "success", "extended")):
            send_tg_message("✅", "续期成功", alert_text)
        else:
            send_tg_message("ℹ️", "续期操作已执行", alert_text)
    else:
        print("ℹ️ 未检测到明确的提示框，可能续期操作未生效")
        send_tg_message("ℹ️", "续期操作已执行", "未检测到明确提示")


def renew_server(page):
    """登录成功后调用：自动进入详情页 -> Renew -> 提交"""
    print("\n" + "#" * 25)
    print("  开始自动续期流程")
    print("#" * 25)

    if not _goto_server_detail(page):
        return
    if not _open_renew_modal(page):
        return
    _submit_renew(page)
    _check_renew_result(page)


def _parse_proxy(proxy_str):
    """把 http://user:pass@host:port 解析成 Playwright proxy 配置。"""
    try:
        p = urlparse(proxy_str)
        if not p.hostname:
            return None
        host = f"{p.hostname}:{p.port}" if p.port else p.hostname
        cfg = {"server": f"{p.scheme}://{host}"}
        if p.username:
            cfg["username"] = p.username
        if p.password:
            cfg["password"] = p.password
        return cfg
    except Exception:
        return None


#  脚本执行入口 (可选代理)
def main():
    print("#" * 25)
    print("   katabump 自动登录续期 (Playwright)")
    print("#" * 25)

    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    http_proxy = (os.environ.get("HTTP_PROXY", "").strip()
                  or os.environ.get("http_proxy", "").strip())
    proxy_str = (os.environ.get("PROXY_SERVER", "").strip()
                 or http_proxy
                 or "http://127.0.0.1:1081")
    proxy_cfg = _parse_proxy(proxy_str) if (IS_PROXY or http_proxy) else None
    if proxy_cfg:
        print(f"🔗 挂载代理: {proxy_str}")
    else:
        print("🌐 未使用代理，直连访问")

    accounts = load_accounts()
    if not accounts:
        print("❌ 未配置任何账号: 请设置 USERS_JSON 或 KATABUMP_EMAIL/KATABUMP_PASSWORD")
        return

    print(f"📋 共 {len(accounts)} 个账号待续期")
    headless = os.environ.get("HEADLESS", "false").lower() == "true"
    # 优先用系统 Google Chrome（指纹比 Playwright 打包 Chromium 干净），失败则回退
    launch_kwargs = {
        "headless": headless,
        "proxy": proxy_cfg,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome", **launch_kwargs)
            print("🌐 使用系统 Google Chrome")
        except Exception:
            browser = pw.chromium.launch(**launch_kwargs)
            print("🌐 回退到 Playwright Chromium")
        try:
            for idx, acct in enumerate(accounts, 1):
                global CURRENT_EMAIL
                CURRENT_EMAIL = acct["email"]
                print("\n" + "=" * 30)
                print(f"📧 账号 {idx}/{len(accounts)}: {acct['email']}")
                print("=" * 30)

                ctx = browser.new_context(viewport={"width": 1280, "height": 720})
                ctx.add_init_script(_STEALTH_JS)
                try:
                    page = ctx.new_page()
                    try:
                        page.goto("https://api.ip.sb/ip", wait_until="domcontentloaded", timeout=30000)
                        print(f"📍  当前出口IP: {page.locator('body').inner_text()}")
                    except Exception:
                        pass

                    if login(page, acct["email"], acct["password"]):
                        renew_server(page)
                    else:
                        print(f"\n❌ 账号 {acct['email']} 登录失败，终止后续续期操作。")
                        send_tg_message("❌", "登录失败", "未知")
                finally:
                    ctx.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()
