#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import re
import time
import requests

# 浏览器引擎: seleniumbase (默认) 或 nodriver (纯 CDP 指纹更干净)
BROWSER_ENGINE = os.environ.get("BROWSER_ENGINE", "seleniumbase").strip().lower()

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
# 参考 flankeling/katabump-renew-multi：在页面脚本前注入，
# 捕获 closed shadow root 内 checkbox 相对 iframe 的比例，并伪造 MouseEvent.screenX/Y 规避 CDP 合成点击检测
_TURNSTILE_HOOK = r"""
(() => {
  const isTop = window.self === window.top;
  if (!isTop) {
    try {
      const sx = 800 + Math.floor(Math.random() * 400);
      const sy = 400 + Math.floor(Math.random() * 200);
      Object.defineProperty(MouseEvent.prototype, 'screenX', { value: sx });
      Object.defineProperty(MouseEvent.prototype, 'screenY', { value: sy });
    } catch (e) {}
  }
  const original = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (init) {
    const root = original.call(this, init);
    if (root) {
      const probe = () => {
        if (!isTop) {
          const cb = root.querySelector('input[type="checkbox"]');
          if (!cb) return false;
          const r = cb.getBoundingClientRect();
          if (r.width > 0 && r.height > 0 && window.innerWidth > 0 && window.innerHeight > 0) {
            window.parent.postMessage({
              __kbTurnstileRatio: {
                xRatio: (r.left + r.width / 2) / window.innerWidth,
                yRatio: (r.top + r.height / 2) / window.innerHeight
              }
            }, '*');
            return true;
          }
        } else {
          const f = root.querySelector('iframe');
          if (!f) return false;
          const r = f.getBoundingClientRect();
          if (r.width > 0 && r.height > 0) {
            window.__kbTurnstileBox = { x: r.left, y: r.top, w: r.width, h: r.height };
            return true;
          }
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
  if (isTop) {
    window.addEventListener('message', function (e) {
      const d = e.data;
      if (d && d.__kbTurnstileRatio && window.__kbTurnstileBox) {
        const b = window.__kbTurnstileBox;
        window.__kbTurnstileTarget = {
          x: b.x + b.w * d.__kbTurnstileRatio.xRatio,
          y: b.y + b.h * d.__kbTurnstileRatio.yRatio
        };
      }
    });
  }
})();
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

# Turnstile 客户端错误码族（参考 Cloudflare 官方文档，300*/600* 后几位为内部用）
_TS_ERROR_FAMILIES = {
    "100": "初始化失败（自动化设备可能被拒）",
    "102": "网络/挑战响应异常",
    "103": "浏览器兼容性或扩展干扰",
    "110": "站点配置/超时问题",
    "120": "挑战脚本加载或 CDN 不可用",
    "200": "widget 状态或时钟缓存问题",
    "300": "通用挑战失败：检测到机器人行为（IP/指纹）",
    "400": "客户端配置错误",
    "600": "通用挑战失败：检测到机器人行为（IP/指纹）",
}

_TS_ERROR_CODES = {
    "110420": "触发限流",
    "110600": "挑战超时",
    "110620": "交互超时（未及时点击）",
    "200100": "时钟或缓存问题",
    "200500": "挑战 iframe 加载失败",
}

_TS_STATE_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    var w = document.querySelector('.cf-turnstile');
    var iframes = [];
    document.querySelectorAll('iframe').forEach(function(f){
        iframes.push({
            src: (f.src || '').slice(0, 140),
            srcdoc: (f.getAttribute('srcdoc') || '').slice(0, 80),
            html: (f.outerHTML || '').slice(0, 220)
        });
    });
    var cfRes = performance.getEntriesByType('resource')
        .filter(function(e){ return e.name.indexOf('challenges.cloudflare.com') >= 0; })
        .map(function(e){
            return {url: e.name.slice(0, 140), status: e.responseStatus, size: e.transferSize, ms: Math.round(e.duration)};
        });
    return {
        tokenLen: i && i.value ? i.value.length : 0,
        hasInput: !!i,
        sitekey: w ? w.getAttribute('data-sitekey') : null,
        size: w ? w.getAttribute('data-size') : null,
        turnstileType: typeof window.turnstile,
        widgetHtml: w ? (w.outerHTML || '').slice(0, 300) : null,
        iframes: iframes,
        cfResources: cfRes,
        resErrors: window.__kbResErrors || [],
        tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
        lang: navigator.language,
        url: location.href
    };
})()
"""

# 导航前注入：记录 iframe/script 资源加载失败，CF 未发 Timing-Allow-Origin 时 status 恒为 0，需靠该事件判定
_TS_TRACE_INIT_JS = """
(function(){
    window.__kbResErrors = window.__kbResErrors || [];
    window.addEventListener('error', function(e){
        var t = e.target;
        if (t && (t.tagName === 'IFRAME' || t.tagName === 'SCRIPT')) {
            window.__kbResErrors.push(t.tagName + ':' + (t.src || '').slice(0, 160));
        }
    }, true);
})()
"""

_TS_IFRAME_DUMP_JS = """
JSON.stringify({
    text: document.body ? document.body.innerText.slice(0, 2000) : '',
    html: document.documentElement ? document.documentElement.outerHTML.slice(0, 20000) : ''
})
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

def _explain_ts_error(code):
    """把 Turnstile 客户端错误码解释成可读原因。"""
    hint = _TS_ERROR_CODES.get(code) or _TS_ERROR_FAMILIES.get(code[:3], "未收录的错误码族")
    return f"{code} → {hint}"


def _cdp_frames(sb):
    """经 CDP 取完整帧树（含 shadow DOM 与跨域子帧）。"""
    try:
        tree = sb.execute_cdp_cmd("Page.getFrameTree", {})
        frames = []

        def _walk(node):
            f = node.get("frame") or {}
            frames.append(f)
            for child in node.get("childFrames") or []:
                _walk(child)

        _walk(tree.get("frameTree", {}))
        return frames
    except Exception as e:
        print(f"  ⚠️ 获取 frameTree 失败: {e}")
        return []


def _child_frames_dump(sb):
    """经 CDP 隔离世界读取所有非主站子帧的 URL/文本/HTML（Turnstile 帧常为 about:blank）。"""
    out = []
    for frame in _cdp_frames(sb):
        furl = frame.get("url") or ""
        if furl.startswith("https://dashboard.katabump.com"):
            continue
        try:
            world = sb.execute_cdp_cmd("Page.createIsolatedWorld", {
                "frameId": frame.get("id"),
                "worldName": "kbTurnstileDiag",
            })
            res = sb.execute_cdp_cmd("Runtime.evaluate", {
                "expression": _TS_IFRAME_DUMP_JS,
                "contextId": world.get("executionContextId"),
                "returnByValue": True,
            })
            raw = res.get("result", {}).get("value")
            if not raw:
                continue
            data = json.loads(raw)
            out.append((furl, (data.get("text") or "").strip(), data.get("html") or ""))
        except Exception as e:
            print(f"  ⚠️ 读取子帧失败: {e}")
    return out


def _has_challenge_frame(sb):
    """Turnstile 子帧为 about:blank + closed shadow DOM，文本读不到，以子帧存在为准。"""
    return len(_cdp_frames(sb)) > 1


def _wait_turnstile_checkbox(sb, timeout=30):
    """等待 Turnstile 子帧出现并留出短暂渲染时间，不能久等以免触发 CF auto_timeout。"""
    for i in range(timeout):
        if _eval_js(sb, _SOLVED_JS):
            print(f"✅ Turnstile 已静默通过（{i+1}s）")
            return True
        if _has_challenge_frame(sb):
            time.sleep(1.5)  # 等待复选框像素渲染完成
            print(f"✅ 挑战子帧已出现（{i+1}s），开始点击")
            return True
        time.sleep(1)
    return False


_EVAL_JS_ERR = {}


def _eval_js(sb, expression):
    """优先 WebDriver execute_script，失效时回退 CDP Runtime.evaluate。"""
    try:
        val = sb.execute_script(expression)
        if val is not None:
            return val
        err = "execute_script 返回 None"
    except Exception as e:
        err = str(e)
    try:
        res = sb.execute_cdp_cmd("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
        })
        if res.get("exceptionDetails"):
            _EVAL_JS_ERR["last"] = f"{err}; CDP: {res['exceptionDetails']}"
            return None
        val = res.get("result", {}).get("value")
        if not _EVAL_JS_ERR.get("warned"):
            print(f"  ⚠️ execute_script 失效，改用 CDP Runtime.evaluate: {err}")
            _EVAL_JS_ERR["warned"] = True
        _EVAL_JS_ERR["last"] = err
        return val
    except Exception as e:
        _EVAL_JS_ERR["last"] = f"{err}; CDP: {e}"
        return None


def _diag_turnstile(sb, tag=""):
    """读取父页面状态与 challenge iframe 内的 Turnstile 错误码，输出诊断结论。"""
    prefix = f"[{tag}] " if tag else ""
    state = _eval_js(sb, _TS_STATE_JS) or {}
    if "error" in state or not state:
        print(f"  ⚠️ {prefix}JS 执行异常: {state.get('error') or _EVAL_JS_ERR.get('last')}")
    print(
        f"  🔎 {prefix}父页面: tokenLen={state.get('tokenLen')} "
        f"sitekey={state.get('sitekey')} turnstile={state.get('turnstileType')} "
        f"tz={state.get('tz')} lang={state.get('lang')}"
    )
    print(f"  🔎 {prefix}widget: {state.get('widgetHtml')}")
    print(f"  🔎 {prefix}DOM iframes: {state.get('iframes')}")
    print(f"  🔎 {prefix}CF资源加载(status=0 为跨域无 TAO 限制): {state.get('cfResources')}")
    print(f"  🔎 {prefix}资源加载错误: {state.get('resErrors')}")
    if any("auto_timeout" in (r.get("url") or "") for r in (state.get("cfResources") or [])):
        print(f"  🚨 {prefix}CF 挑战交互超时（auto_timeout）：未及时点击复选框")

    # 父页面 JS 跨域无法读 challenge iframe，借 CDP 隔离世界读取错误码
    codes = set()
    snippets = []
    frames = _cdp_frames(sb)
    all_frame_urls = [(f.get("id"), (f.get("url") or "")[:120]) for f in frames]
    for furl, text, html in _child_frames_dump(sb):
        snippets.append((furl[:100], text[:300]))
        found = re.findall(r"\b(?:1|2|3|4|6)\d{5}\b", text) or re.findall(r"\b(?:1|2|3|4|6)\d{5}\b", html)
        for code in found:
            if code[:3] in _TS_ERROR_FAMILIES:
                codes.add(code)

    print(f"  🔎 {prefix}CDP frames: {all_frame_urls}")
    for url, text in snippets:
        print(f"  🔎 {prefix}子帧: {url} text={text!r}")
    if codes:
        for code in sorted(codes):
            print(f"  🚨 {prefix}Turnstile 错误码: {_explain_ts_error(code)}")
    elif _has_challenge_frame(sb):
        print(f"  ✅ {prefix}检测到挑战子帧（复选框可能位于 closed shadow DOM，innerText 为空属正常）")
    else:
        print(f"  ⏳ {prefix}挑战子帧尚未出现")
    return sorted(codes)


#  人机验证处理（使用 SeleniumBase 内置 uc_gui_click_captcha）
def handle_turnstile(sb) -> bool:
    print("🔍 处理 Cloudflare Turnstile 验证...")
    time.sleep(2)

    # 检查是否已静默通过
    if _eval_js(sb, _SOLVED_JS):
        print("✅ 已静默通过")
        return True

    # 输出初始状态与错误码，便于定位是配置/指纹/网络哪一类失败
    _diag_turnstile(sb, "初始")

    # 保存点击前截图，便于核对复选框是否已渲染及坐标是否命中
    try:
        sb.save_screenshot("login_before_click.png")
    except Exception:
        pass

    # 注入 mousedown 监听，核对真实点击是否落在视口坐标 (343,507) 附近
    _eval_js(sb, """
    (function(){
        if (window.__kbClickReady) return;
        window.__kbClickReady = true;
        window.__kbClickTrace = [];
        document.addEventListener('mousedown', function(e){
            window.__kbClickTrace.push({x: Math.round(e.clientX), y: Math.round(e.clientY)});
        }, true);
    })()
    """)

    # 不再注入 _EXPAND_JS：min-width:max-content 会把页面横向撑爆并错位 Turnstile iframe 命中区域
    # 使用 SeleniumBase 内置 uc_gui_click_captcha（nodriver 下为 CDP 模板匹配点击）
    for attempt in range(6):
        if _eval_js(sb, _SOLVED_JS):
            print(f"✅ Turnstile 通过（第 {attempt} 次尝试）")
            return True

        # 子帧出现即尽快点击，避免 CF auto_timeout；仅在子帧缺失时短暂等待
        if not _has_challenge_frame(sb):
            print(f"  ⏳ 第 {attempt + 1} 次点击前挑战子帧缺失，短暂等待...")
            _wait_turnstile_checkbox(sb, timeout=10)

        _eval_js(sb, "window.__kbClickTrace = []")
        print(f"🖱️ 第 {attempt + 1} 次调用 uc_gui_click_captcha...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"⚠️ uc_gui_click_captcha 调用异常: {e}")
        time.sleep(0.5)
        trace = _eval_js(sb, "window.__kbClickTrace && window.__kbClickTrace.slice(-1)[0]")
        print(f"  🎯 父页面 mousedown 落点: {trace}")

        # 等待验证结果（最多 8 秒）
        for _ in range(16):
            time.sleep(0.5)
            if _eval_js(sb, _SOLVED_JS):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次尝试）")
                return True

        _diag_turnstile(sb, f"第 {attempt + 1} 次失败")
        print(f"⚠️ 第 {attempt + 1} 次未通过，重试...")

    print("  ❌ Turnstile 6 次均失败")
    return False

#  登录服务端反馈与账户登录
def _login_feedback(sb):
    """读取提交后的服务端提示，区分 token 被拒与账号密码错误。"""
    try:
        texts = [(a.text or "").strip() for a in sb.find_elements("div.alert")]
        texts = [t for t in texts if t]
        if texts:
            return " | ".join(texts)[:400]
    except Exception:
        pass
    try:
        return (sb.execute_script(
            "return (document.body && document.body.innerText || '').slice(0, 400)"
        ) or "").strip()
    except Exception:
        return ""


def login(sb, email=None, password=None) -> bool:
    email = email or EMAIL
    password = password or PASSWORD
    print(f"🌐 打开登录页面: {BASE_URL}/auth/login")
    try:
        sb.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": _TS_TRACE_INIT_JS})
    except Exception as e:
        print(f"  ⚠️ 注入资源错误监听失败: {e}")
    # reconnect_time 留足时间让 challenges.cloudflare.com 的挑战请求完成，避免 UC 重连将其打断
    sb.uc_open_with_reconnect(BASE_URL + "/auth/login", reconnect_time=15)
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
        if _eval_js(sb, _EXISTS_JS):
            ts_found = True
            print(f"✅ 检测到 Turnstile（{i+1}s）")
            break
        time.sleep(1)

    if ts_found:
        # 子帧出现后需尽快点击，避免 CF 触发 auto_timeout（约 90s）
        print("⏳ 等待 Turnstile 挑战子帧出现...")
        if not _wait_turnstile_checkbox(sb, timeout=30):
            print("⚠️ 30s 内挑战子帧未出现，输出资源加载诊断")
            _diag_turnstile(sb, "挑战帧超时")

        if not handle_turnstile(sb):
            print("❌ 登录界面的 Turnstile 验证失败")
            sb.save_screenshot("login_turnstile_fail.png")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")
        _diag_turnstile(sb, "无 widget")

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
    print(f"  🔎 服务端反馈: {_login_feedback(sb) or '(无)'}")
    _diag_turnstile(sb, "提交后")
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


def _probe_cf_network(proxy_str):
    """探测实际代理能否访问 Turnstile 资源，区分网络层与 CF 风控。"""
    url = "https://challenges.cloudflare.com/turnstile/v0/api.js"
    proxies = {"http": proxy_str, "https": proxy_str} if proxy_str else None
    t0 = time.time()
    try:
        r = requests.get(url, proxies=proxies, timeout=15)
        print(f"  🌐 CF api.js 探测: HTTP {r.status_code}, {len(r.content)} bytes, {time.time()-t0:.1f}s")
    except Exception as e:
        print(f"  ❌ CF api.js 探测失败 ({time.time()-t0:.1f}s): {e}")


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
    _probe_cf_network(sb_kwargs.get("proxy"))

    if BROWSER_ENGINE == "nodriver":
        from nodriver_engine import NodriverSession
        def make_session():
            return NodriverSession(proxy=sb_kwargs.get("proxy"))
        print("🧭 浏览器引擎: nodriver (纯 CDP)")
    else:
        from seleniumbase import SB
        def make_session():
            return SB(**sb_kwargs)
        print("🧭 浏览器引擎: seleniumbase (UC 模式)")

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

        with make_session() as sb:
            try:
                sb.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": _TURNSTILE_HOOK})
            except Exception as e:
                print(f"  ⚠️ 注入 Turnstile hook 失败: {e}")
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
