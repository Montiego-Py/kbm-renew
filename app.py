#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import subprocess
import requests
from seleniumbase import SB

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

# 优先取 iframe；closed shadow DOM 不可递归时，从隐藏 input 的父容器反推 widget 位置
_LOCATE_WIDGET_JS = """
    function findFrame(root) {
        var fs = root.querySelectorAll('iframe');
        var best = null;
        for (var k = 0; k < fs.length; k++) {
            var b = fs[k].getBoundingClientRect();
            if (b.width < 180 || b.width > 500 || b.height < 40 || b.height > 120) continue;
            if ((fs[k].src || '').indexOf('challenge') >= 0) return fs[k];
            if (!best) best = fs[k];
        }
        if (best) return best;
        var all = root.querySelectorAll('*');
        for (var n = 0; n < all.length; n++) {
            if (all[n].shadowRoot) {
                var r = findFrame(all[n].shadowRoot);
                if (r) return r;
            }
        }
        return null;
    }
    function locateWidget() {
        var f = findFrame(document);
        if (f) {
            var b = f.getBoundingClientRect();
            if (b.width >= 180 && b.width <= 500 && b.height >= 40 && b.height <= 120)
                return {x: b.x, y: b.y, w: b.width, h: b.height, src: (f.src || '').slice(0, 80), via: 'iframe'};
        }
        var el = document.querySelector('input[name="cf-turnstile-response"]');
        for (var k = 0; k < 12 && el; k++) {
            el = el.parentElement;
            if (!el) break;
            var r = el.getBoundingClientRect();
            if (r.width >= 180 && r.width <= 500 && r.height >= 40 && r.height <= 120)
                return {x: r.x, y: r.y, w: r.width, h: r.height, src: '-', via: 'parent'};
        }
        return null;
    }
"""

_DIAG_JS = """
(function(){""" + _LOCATE_WIDGET_JS + """
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    var w = locateWidget();
    var html = document.documentElement.outerHTML || '';
    var chain = [];
    var el = i;
    for (var k = 0; k < 8 && el; k++) {
        var cr = el.getBoundingClientRect();
        chain.push((el.tagName || '').toLowerCase() + ':' + Math.round(cr.width) + 'x' + Math.round(cr.height));
        el = el.parentElement;
    }
    var allF = document.querySelectorAll('iframe');
    var frames = [];
    for (var f = 0; f < Math.min(allF.length, 5); f++) {
        var fr = allF[f].getBoundingClientRect();
        frames.push(Math.round(fr.width) + 'x' + Math.round(fr.height) + ':' + (allF[f].src || '').slice(0, 40));
    }
    return {
        tokenLen: i && i.value ? i.value.length : 0,
        hasWidget: !!w,
        widgetSize: w ? Math.round(w.w) + 'x' + Math.round(w.h) : '-',
        widgetSrc: w ? w.src : '-',
        via: w ? w.via : '-',
        iframeCount: allF.length,
        iframes: frames,
        parentChain: chain,
        successIcon: !!document.querySelector('#success-icon'),
        interactive: /ray-id|cf-challenge|challenge-platform|challenge-widget/i.test(html),
        url: location.href
    };
})()
"""

_TS_RECT_JS = """
(function(){""" + _LOCATE_WIDGET_JS + """
    return locateWidget();
})()
"""

_SIMPLE_DIAG_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return {
        tokenLen: i && i.value ? i.value.length : 0,
        title: document.title,
        url: location.href,
        bodyLen: document.body ? document.body.innerText.length : 0
    };
})()
"""

_WININFO_JS = """
(function(){
    return {
        sx: window.screenX || 0,
        sy: window.screenY || 0,
        oh: window.outerHeight,
        ih: window.innerHeight
    };
})()
"""

# ===== 自动续期相关 =====

# 在模态框内查找 iframe 并展开，返回点击坐标
_ALTCHA_EXPAND_JS = """
(function() {
    var modal = document.querySelector('div.modal.show') || document;
    var iframes = modal.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var r = iframes[i].getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
            iframes[i].style.width  = '300px';
            iframes[i].style.height = '150px';
            iframes[i].style.minWidth  = '300px';
            iframes[i].style.minHeight = '150px';
            iframes[i].style.visibility = 'visible';
            iframes[i].style.opacity = '1';
            var el = iframes[i];
            for (var j = 0; j < 10; j++) {
                el = el.parentElement;
                if (!el) break;
                el.style.overflow = 'visible';
            }
            var r2 = iframes[i].getBoundingClientRect();
            return { cx: Math.round(r2.x + 30), cy: Math.round(r2.y + r2.height / 2) };
        }
    }
    return null;
})()
"""

# 检测 ALTCHA 是否已验证通过
_ALTCHA_SOLVED_JS = """
(function(){
    var modal = document.querySelector('div.modal.show') || document;
    // hidden input 有值
    var inputs = modal.querySelectorAll('input[type="hidden"]');
    for (var i = 0; i < inputs.length; i++) {
        var n = (inputs[i].name || '').toLowerCase();
        if ((n.includes('altcha') || n.includes('captcha')) &&
            inputs[i].value && inputs[i].value.length > 20) return true;
    }
    // checkbox 变为 disabled
    var cbs = modal.querySelectorAll('input[type="checkbox"]');
    for (var j = 0; j < cbs.length; j++) {
        if (cbs[j].disabled) return true;
    }
    // widget data-state 属性
    var w = modal.querySelector('[data-state="verified"],.altcha--verified,.altcha-verified');
    if (w) return true;
    return false;
})()
"""

#  底层输入工具
def js_fill_input(sb, selector: str, text: str):
    safe_text = text.replace('\\', '\\\\').replace('"', '\\"')
    sb.execute_script(f"""
    (function(){{
        var el = document.querySelector('{selector}');
        if (!el) return;
        var nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        if (nativeInputValueSetter) {{
            nativeInputValueSetter.call(el, "{safe_text}");
        }} else {{
            el.value = "{safe_text}";
        }}
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }})()
    """)

def _activate_window():
    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"], timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass

# def _xdotool_click(x: int, y: int):
#     _activate_window()
#     try:
#         subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y)], timeout=3, stderr=subprocess.DEVNULL)
#         time.sleep(0.15)
#         subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
#     except Exception:
#         os.system(f"xdotool mousemove {x} {y} click 1 2>/dev/null")

#  CDP 点击 Turnstile：按视口坐标派发输入事件，不依赖屏幕坐标与窗口焦点
def _cdp_eval(sb, expression):
    """经 CDP Runtime.evaluate 取 JS 结果，避免 execute_script 在 CDP 点击后失效。"""
    try:
        res = sb.execute_cdp_cmd("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
        })
        if res.get("exceptionDetails"):
            return None
        return res.get("result", {}).get("value")
    except Exception:
        return None

def _cdp_hit_test(sb, x, y):
    """返回 (x, y) 处命中的 DOM 元素，用于确认点击目标是否为复选框。"""
    try:
        sb.execute_cdp_cmd("DOM.enable", {})
        res = sb.execute_cdp_cmd("DOM.getNodeForLocation", {
            "x": int(x), "y": int(y),
            "includeUserAgentShadowDOM": True,
        })
        nid = res.get("nodeId")
        if not nid:
            return f"none(raw={res})"
        d = sb.execute_cdp_cmd("DOM.describeNode", {"nodeId": nid})
        node = d.get("node", {})
        attrs = dict(zip(node.get("attributes", [])[::2], node.get("attributes", [])[1::2]))
        extra = f" src={attrs.get('src', '')[:80]!r}" if node.get("nodeName") == "IFRAME" else ""
        return f"{node.get('nodeName')} class={attrs.get('class', '')!r} shadowDepth={node.get('shadowRootDepth', 0)}{extra}"
    except Exception as e:
        return f"err: {str(e).splitlines()[0]}"

def _cdp_find_widget(sb):
    """用 CDP DOM pierce 穿透所有 shadow DOM 定位 Turnstile iframe。"""
    try:
        sb.execute_cdp_cmd("DOM.enable", {})
        doc = sb.execute_cdp_cmd("DOM.getDocument", {"depth": -1, "pierce": True})
        root = doc["root"]["nodeId"]
        res = sb.execute_cdp_cmd("DOM.querySelectorAll", {
            "nodeId": root, "selector": "iframe", "pierce": True,
        })
        for nid in res.get("nodeIds", []):
            d = sb.execute_cdp_cmd("DOM.describeNode", {"nodeId": nid})
            node = d.get("node", {})
            attrs = node.get("attributes", [])
            src = dict(zip(attrs[::2], attrs[1::2])).get("src", "")
            if "challenge" not in src and "turnstile" not in src:
                continue
            val = _cdp_node_rect(sb, nid)
            if val and val.get("w", 0) >= 180 and 40 <= val.get("h", 0) <= 120:
                val["src"] = src[:80]
                val["via"] = "cdp-iframe"
                return val
    except Exception as e:
        print(f"  ⚠️ CDP DOM 穿透定位异常: {e}")
    return None

def _cdp_node_rect(sb, node_id):
    obj = sb.execute_cdp_cmd("DOM.resolveNode", {"nodeId": node_id})
    oid = obj.get("object", {}).get("objectId")
    if not oid:
        return None
    r = sb.execute_cdp_cmd("Runtime.callFunctionOn", {
        "objectId": oid,
        "functionDeclaration": "function(){var r=this.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};}",
        "returnByValue": True,
    })
    return r.get("result", {}).get("value")

def _all_child_frames(tree):
    frames = []
    for child in tree.get("childFrames", []):
        frames.append(child["frame"])
        frames.extend(_all_child_frames(child))
    return frames

def _cdp_checkbox_rect(sb):
    """遍历所有子 frame 查找 Turnstile 复选框，返回相对于 iframe 视口的 rect。"""
    try:
        sb.execute_cdp_cmd("DOM.enable", {})
        tree = sb.execute_cdp_cmd("Page.getFrameTree", {})
        frames = _all_child_frames(tree.get("frameTree", {}))
        print(f"  🧩 子 frame: {[(f.get('id'), (f.get('url') or '')[:60]) for f in frames]}")
        for f in frames:
            doc = sb.execute_cdp_cmd("DOM.getDocument", {
                "frameId": f["id"], "depth": -1, "pierce": True,
            })
            root = doc["root"]["nodeId"]
            for sel in ('input[type="checkbox"]', '[role="checkbox"]', '.cb', '#checkbox', 'span'):
                res = sb.execute_cdp_cmd("DOM.querySelectorAll", {
                    "nodeId": root, "selector": sel, "pierce": True,
                })
                for nid in res.get("nodeIds", [])[:5]:
                    r = _cdp_node_rect(sb, nid)
                    if r and 8 <= r["w"] <= 60 and 8 <= r["h"] <= 60:
                        return r
    except Exception as e:
        print(f"  ⚠️ iframe 内复选框定位异常: {e}")
    return None

def _cdp_click_turnstile(sb) -> bool:
    rect = _cdp_find_widget(sb) or _cdp_eval(sb, _TS_RECT_JS)
    if not rect or not rect.get("w") or not rect.get("h"):
        print("  ⚠️ 未定位到 Turnstile widget（iframe 与父容器回退均失败）")
        return False

    cb = _cdp_checkbox_rect(sb)
    if cb:
        x = cb["x"] + cb["w"] / 2.0
        y = cb["y"] + cb["h"] / 2.0
        cb_abs = (rect["x"] - 30 <= cb["x"] <= rect["x"] + rect["w"] + 30
                  and rect["y"] - 30 <= cb["y"] <= rect["y"] + rect["h"] + 30)
        if not cb_abs:
            x += rect["x"]
            y += rect["y"]
        print(f"  🎯 iframe 内复选框: {cb} abs={cb_abs}")
    else:
        x = rect["x"] + min(28, rect["w"] * 0.085)
        y = rect["y"] + rect["h"] / 2.0
    print(f"  🖱️ CDP 点击 Turnstile ({x:.0f}, {y:.0f}) widget={rect['w']:.0f}x{rect['h']:.0f} via={rect.get('via', '-')}")
    print(f"  🎯 命中元素: {_cdp_hit_test(sb, x, y)}")
    try:
        sb.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": x - 40, "y": y - 20,
            "button": "none", "buttons": 0,
        })
        sb.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": x, "y": y,
            "button": "none", "buttons": 0,
        })
        sb.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": x, "y": y,
            "button": "left", "buttons": 1, "clickCount": 1,
        })
        sb.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": x, "y": y,
            "button": "left", "buttons": 0, "clickCount": 1,
        })
        return True
    except Exception as e:
        print(f"  ⚠️ CDP 点击异常: {e}")
        return False

#  人机验证处理（CDP 视口坐标点击）
def handle_turnstile(sb) -> bool:
    print("🔍 处理 Cloudflare Turnstile 验证...")
    print(f"  🧪 CDP eval 探针: {_cdp_eval(sb, '1+1')}")
    time.sleep(2)

    # 检查是否已静默通过
    if _cdp_eval(sb, _SOLVED_JS):
        print("✅ 已静默通过")
        return True

    # 尝试展开 Turnstile（防止被父容器 overflow:hidden 裁剪）
    for _ in range(3):
        try: sb.execute_script(_EXPAND_JS)
        except Exception: pass
        time.sleep(0.5)

    # 用 CDP 在视口坐标点击复选框：Xvfb 下 PyAutoGUI 的屏幕坐标与窗口焦点均不可靠
    for attempt in range(6):
        if _cdp_eval(sb, _SOLVED_JS):
            print(f"✅ Turnstile 通过（第 {attempt} 次尝试）")
            return True

        print(f"🖱️ 第 {attempt + 1} 次 CDP 点击 Turnstile...")
        _cdp_click_turnstile(sb)

        # 等待验证结果（最多 8 秒）
        for _ in range(16):
            time.sleep(0.5)
            if _cdp_eval(sb, _SOLVED_JS):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次尝试）")
                return True

        # 记录点击后的即时状态，区分「未点中」与「点了但被拒/页面跳转」
        try:
            d = _cdp_eval(sb, _SIMPLE_DIAG_JS)
            print(f"  🔎 第 {attempt + 1} 次后: url={sb.get_current_url()} diag={d}")
        except Exception as e:
            print(f"  🔎 第 {attempt + 1} 次后诊断异常: {e} url={sb.get_current_url()}")

        print(f"⚠️ 第 {attempt + 1} 次未通过，重试...")

    print("  ❌ Turnstile 6 次均失败")
    try:
        print(f"  🔎 诊断信息: {_cdp_eval(sb, _DIAG_JS)}")
    except Exception as e:
        print(f"  🔎 诊断信息获取失败: {e}")
    cur_url = sb.get_current_url().split('?')[0].lower()
    if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in (sb.get_title() or "").lower():
        print("✅ Turnstile 实际已通过（页面已跳转至 dashboard）")
        return True
    return False

#  账户登录
def login(sb, email=None, password=None) -> bool:
    email = email or EMAIL
    password = password or PASSWORD
    print(f"🌐 打开登录页面: {BASE_URL}/auth/login")
    sb.uc_open_with_reconnect(BASE_URL + "/auth/login", reconnect_time=8)
    time.sleep(8)

    # 先等待 Cloudflare 验证通过（最多等 30 秒）
    print("⏳ 等待 Cloudflare 验证通过...")
    cf_passed = False
    for i in range(30):
        page_src = sb.get_page_source() or ""
        if 'input[name="email"]' in page_src.lower() or 'name="email"' in page_src.lower():
            cf_passed = True
            print(f"✅ Cloudflare 验证已通过（{i+1}s）")
            break
        time.sleep(1)
    if not cf_passed:
        print("⚠️ Cloudflare 验证可能未通过，继续尝试...")

    try:
        sb.wait_for_element('input[type="email"]', timeout=15)
    except Exception:
        # 尝试大写选择器作为后备
        try:
            sb.wait_for_element('input[type="Email"]', timeout=5)
        except Exception:
            print("❌ 页面未加载出登录表单")
            cur_url = sb.get_current_url()
            page_title = sb.get_title() or ""
            print(f"  当前 URL: {cur_url}")
            print(f"  当前标题: {page_title}")
            sb.save_screenshot("login_load_fail.png")
            return False

    print("🍪 关闭可能的 Cookie 弹窗...")
    try:
        for btn in sb.find_elements("button"):
            if "Accept" in (btn.text or ""):
                btn.click()
                time.sleep(0.5)
                break
    except Exception:
        pass

    print(f"📧 填写邮箱...")
    js_fill_input(sb, 'input[type="email"]', email)
    time.sleep(1)
    
    print("🔑 填写密码...")
    js_fill_input(sb, 'input[type="password"]', password)
    time.sleep(3)

    # 等待 Turnstile 验证框出现（最多 10 秒）
    print("⏳ 等待 Turnstile 验证框出现...")
    ts_found = False
    for i in range(10):
        if sb.execute_script(_EXISTS_JS):
            ts_found = True
            print(f"✅ 检测到 Turnstile（{i+1}s）")
            break
        time.sleep(1)

    if ts_found:
        if not handle_turnstile(sb):
            print("❌ 登录界面的 Turnstile 验证失败")
            sb.save_screenshot("login_turnstile_fail.png")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")

    print("🖱️ 敲击回车提交表单...")
    sb.press_keys('input[name="password"]', '\n')

    print("⏳ 等待登录跳转...")
    for _ in range(12):
        time.sleep(1)
        cur_url = sb.get_current_url().split('?')[0].lower()
        page_title = sb.get_title() or ""
        if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
            break

    cur_url = sb.get_current_url().split('?')[0].lower()
    page_title = sb.get_title() or ""
    if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
        print(f"✅ 登录成功！(URL: {sb.get_current_url()}, Title: {page_title})")
        return True
        
    print(f"❌ 登录失败，页面未跳转到账户页。(URL: {sb.get_current_url()}, Title: {page_title})")
    sb.save_screenshot("login_failed.png")
    return False

# ===== 自动续期流程 =====

def _read_alert(sb):
    """读取页面第一个 Bootstrap alert 的文本，找不到返回空串"""
    try:
        el = sb.find_element("div.alert", timeout=4)
        return (el.text or "").strip()
    except Exception:
        return ""


def _goto_server_detail(sb) -> bool:
    """在 Dashboard 首页查找并点击 See 进入服务器详情页"""
    print("\n🖥️  正在进入服务器续期页...")
    time.sleep(5)

    # 检查页面顶部是否已有"还无法续期"全局提示
    alert_text = _read_alert(sb)
    if alert_text and "can't renew" in alert_text.lower():
        print(f"ℹ️  页面顶部提示: {alert_text}")
        send_tg_message("ℹ️", "⚠️ 未到续期时间", alert_text)
        return False

    # 多种选择器尝试查找 See 链接
    selectors = [
        'a[href*="/servers/edit?id="]',
        'td a[href*="/servers/edit"]',
        'table a[href*="/servers/edit"]',
        'table td a',
    ]

    see_link = None
    for sel in selectors:
        try:
            see_link = sb.find_element(sel, timeout=8)
            print(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    # 选择器全部失败，尝试通过文本内容查找
    if see_link is None:
        print("⚠️ 选择器未命中，尝试文本匹配...")
        try:
            for a in sb.find_elements("a"):
                if (a.text or "").strip().lower() == "see":
                    see_link = a
                    print("✅ 通过文本 'See' 找到链接")
                    break
        except Exception:
            pass

    if see_link is None:
        # 打印调试信息帮助排查
        cur_url = sb.get_current_url()
        title = sb.get_title() or ""
        print(f"❌ 未找到 'See' 链接")
        print(f"当前 URL: {cur_url}")
        print(f"页面标题: {title}")
        try:
            links = sb.find_elements("a")
            print(f"     页面共 {len(links)} 个链接:")
            for a in links[:20]:
                href = a.get_attribute("href") or ""
                txt  = (a.text or "").strip()[:30]
                if href:
                    print(f"       - [{txt}] -> {href}")
        except Exception:
            pass
        sb.save_screenshot("servers_page_fail.png")
        return False

    print("🖱️  点击 'See' 进入服务器详情页...")
    see_link.click()
    time.sleep(5)
    print(f"📄 当前页面: {sb.get_current_url()}")
    return True


def _open_renew_modal(sb) -> bool:
    """滚动到 Renew 按钮并点击，打开模态框"""
    print("\n🔄 查找 Renew 按钮...")
    try:
        renew_btn = sb.find_element('button[data-bs-target="#renew-modal"]', timeout=10)
    except Exception:
        try:
            renew_btn = sb.find_element('button.btn.btn-outline-primary', timeout=5)
        except Exception:
            print("  ❌ 未找到 Renew 按钮")
            return False

    sb.execute_script("""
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
        sb.find_element('div.modal.show', timeout=5)
        print("✅ Renew 模态框已弹出")
        return True
    except Exception:
        print("⚠️ 模态框未弹出")
        return False


# def _solve_altcha(sb) -> bool:
#     """处理 ALTCHA 人机验证"""
#     print("\n🔐 处理 ALTCHA 人机验证...")
#     time.sleep(2)
#
#     # 先检查是否已自动通过
#     if sb.execute_script(_ALTCHA_SOLVED_JS):
#         print("✅ ALTCHA 已自动通过")
#         return True
#
#     # 展开模态框内 iframe 并获取坐标
#     coords = None
#     try:
#         coords = sb.execute_script(_ALTCHA_EXPAND_JS)
#     except Exception:
#         pass
#
#     if coords:
#         print(f"  📍 找到模态框内 iframe 坐标: ({coords['cx']}, {coords['cy']})")
#
#     # 最多尝试 3 轮
#     for attempt in range(3):
#         if sb.execute_script(_ALTCHA_SOLVED_JS):
#             print(f"✅ ALTCHA 验证通过（第 {attempt + 1} 轮）")
#             return True
#
#         # 策略 1: xdotool 物理点击 iframe 坐标
#         if coords:
#             try:
#                 wi = sb.execute_script(_WININFO_JS)
#             except Exception:
#                 wi = {"sx": 0, "sy": 0, "oh": 800, "ih": 768}
#             bar = wi["oh"] - wi["ih"]
#             ax  = coords["cx"] + wi["sx"]
#             ay  = coords["cy"] + wi["sy"] + bar
#             print(f"🖱️  ALTCHA点击复选框  ({ax}, {ay})")
#             _xdotool_click(ax, ay)
#
#         # 策略 2: SeleniumBase 原生点击模态框内 iframe 元素
#         try:
#             iframes = sb.find_elements('div.modal.show iframe')
#             for iframe in iframes:
#                 try:
#                     iframe.click()
#                     print("🖱️  SeleniumBase 点击模态框 iframe")
#                 except Exception:
#                     pass
#         except Exception:
#             pass
#
#         # 策略 3: JS 遍历模态框内所有可点击元素
#         sb.execute_script("""
#             (function(){
#                 var modal = document.querySelector('div.modal.show');
#                 if (!modal) return;
#                 // 点击 iframe
#                 var iframes = modal.querySelectorAll('iframe');
#                 for (var i = 0; i < iframes.length; i++) {
#                     iframes[i].click();
#                     iframes[i].dispatchEvent(new MouseEvent('click', {bubbles:true}));
#                 }
#                 // 点击含 checkbox 的 label
#                 var labels = modal.querySelectorAll('label');
#                 for (var j = 0; j < labels.length; j++) {
#                     var txt = (labels[j].textContent || '').toLowerCase();
#                     if (txt.includes('robot') || txt.includes('captcha') || txt.includes('verify'))
#                         labels[j].click();
#                 }
#                 // 点击 checkbox
#                 var cbs = modal.querySelectorAll('input[type="checkbox"]');
#                 for (var k = 0; k < cbs.length; k++) {
#                     if (!cbs[k].disabled) {
#                         cbs[k].click();
#                         cbs[k].dispatchEvent(new MouseEvent('click', {bubbles:true}));
#                     }
#                 }
#             })()
#         """)
#
#         # 等待验证结果
#         for _ in range(6):
#             time.sleep(1)
#             if sb.execute_script(_ALTCHA_SOLVED_JS):
#                 print(f"✅ ALTCHA 验证通过（第 {attempt + 1} 轮）")
#                 return True
#
#         print(f"  ⚠️ 第 {attempt + 1} 轮未通过，重试...")
#         # 重新获取坐标（iframe 可能已重新渲染）
#         try:
#             new_coords = sb.execute_script(_ALTCHA_EXPAND_JS)
#             if new_coords:
#                 coords = new_coords
#         except Exception:
#             pass
#
#     print("  ❌ ALTCHA 3 轮均失败")
#     return False


def _submit_renew(sb):
    """点击模态框内的 Renew 提交按钮"""
    print("🖱️  点击模态框中的 Renew 按钮...")
    try:
        submit = sb.find_element('div.modal-footer button.btn.btn-primary', timeout=10)
        submit.click()
    except Exception:
        sb.execute_script("""
            (function(){
                var m = document.querySelector('button.btn.btn-primary');
                if (!m) return;
                var bs = m.querySelectorAll('button');
                for (var i = 0; i < bs.length; i++)
                    if (/renew/i.test(bs[i].textContent)) bs[i].click();
            })()
        """)
    time.sleep(8)


def _check_renew_result(sb):
    """读取页面 alert 提示，判断续期结果并推送 TG 通知"""
    print("\n📋 检查续期结果...")
    alert_text = _read_alert(sb)
    if not alert_text:
        time.sleep(3)
        alert_text = _read_alert(sb)

    if alert_text:
        print(f"📩 页面提示: {alert_text}")
        low = alert_text.lower()
        if "can't renew" in low or "unable" in low:
            send_tg_message("⏳", "未到续期时间", alert_text)
        elif any(kw in low for kw in ( "renewed", "success", "extended")):
            send_tg_message("✅", "续期成功", alert_text)
        else:
            send_tg_message("ℹ️", "续期操作已执行", alert_text)
    else:
        print("ℹ️ 未检测到明确的提示框，可能续期操作未生效")
        send_tg_message("ℹ️", "续期操作已执行", "未检测到明确提示")


def renew_server(sb):
    """登录成功后调用：自动进入详情页 -> Renew -> ALTCHA -> 提交"""
    print("\n" + "#" * 25)
    print("  开始自动续期流程")
    print("#" * 25)

    if not _goto_server_detail(sb):
        return

    if not _open_renew_modal(sb):
        return

    # altcha_ok = _solve_altcha(sb)
    # if not altcha_ok:
    #     print("⚠️ ALTCHA 验证未通过，仍尝试提交 Renew...")

    _submit_renew(sb)
    _check_renew_result(sb)


#  脚本执行入口 (可选代理)
def main():
    print("#" * 25)
    print("   katabump 自动登录续期")
    print("#" * 25)

    # 过盾代理配置: HTTP_PROXY(兼容旧版 secret) > PROXY_SERVER(本地) > sing-box 默认
    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    http_proxy = (os.environ.get("HTTP_PROXY", "").strip()
                  or os.environ.get("http_proxy", "").strip())
    proxy_str = (os.environ.get("PROXY_SERVER", "").strip()
                 or http_proxy
                 or "http://127.0.0.1:1081")
    sb_kwargs = {"uc": True, "headless": False}

    if IS_PROXY or http_proxy:
        print(f"🔗 挂载代理: {proxy_str}")
        sb_kwargs["proxy"] = proxy_str
    else:
        print("🌐 未使用代理，直连访问")

    accounts = load_accounts()
    if not accounts:
        print("❌ 未配置任何账号: 请设置 USERS_JSON 或 KATABUMP_EMAIL/KATABUMP_PASSWORD")
        return

    print(f"📋 共 {len(accounts)} 个账号待续期")
    for idx, acct in enumerate(accounts, 1):
        global CURRENT_EMAIL
        CURRENT_EMAIL = acct["email"]
        print("\n" + "=" * 30)
        print(f"📧 账号 {idx}/{len(accounts)}: {acct['email']}")
        print("=" * 30)

        with SB(**sb_kwargs) as sb:
            try:
                sb.open("https://api.ip.sb/ip")
                print(f"📍  当前出口IP: {sb.get_text('body')}")
            except Exception:
                pass

            if login(sb, acct["email"], acct["password"]):
                renew_server(sb)   # 登录成功后自动续期
            else:
                print(f"\n❌ 账号 {acct['email']} 登录失败，终止后续续期操作。")
                send_tg_message("❌", "登录失败", "未知")

if __name__ == "__main__":
    main()
