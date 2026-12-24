#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import re
import shutil
import sys
import time

import requests

EMAIL        = os.environ.get("KATABUMP_EMAIL") or ""
PASSWORD     = os.environ.get("KATABUMP_PASSWORD") or ""
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID") or ""
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""
USERS_JSON   = os.environ.get("USERS_JSON") or ""

BASE_URL = "https://dashboard.katabump.com"

# 当前正在处理的账号(用于 TG 通知脱敏显示)
CURRENT_EMAIL = EMAIL


def load_accounts():
    """优先 USERS_JSON 多账号: [{"username": "...", "password": "..."}]，否则回退单账号环境变量。"""
    accounts = []
    if USERS_JSON:
        try:
            for item in json.loads(USERS_JSON):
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


def send_tg_message(status_icon, status_text, time_left=""):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过 Telegram 推送。")
        return

    local_time = time.gmtime(time.time() + 8 * 3600)
    current_time_str = time.strftime("%Y-%m-%d %H:%M:%S", local_time)

    if '@' in CURRENT_EMAIL:
        name, domain = CURRENT_EMAIL.split('@', 1)
        masked_email = f"{name[:2]}****{name[-2:]}@{domain}" if len(name) > 4 else f"{name}@{domain}"
    else:
        masked_email = CURRENT_EMAIL[:2] + '****'

    text = (
        f"🇫🇷 katabump 续期通知\n\n"
        f"{status_icon} {status_text}\n"
        f"👤 续期账户: {masked_email}\n"
        f"⏱️ 续期时间: {current_time_str}"
    )
    if time_left:
        text += f"\n📝 详情: {str(time_left)[:300]}"

    for attempt in range(3):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                json={"chat_id": TG_CHAT_ID, "text": text},
                timeout=10,
            )
            if r.status_code == 200:
                print("📩 Telegram 通知发送成功！")
                return
            print(f"⚠️ Telegram 通知发送失败: {r.text}")
        except Exception as e:
            print(f"⚠️ Telegram 通知发送异常: {e}")
        if attempt < 2:
            time.sleep(2)


# ===== 自动续期 =====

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

    alert_text = _read_alert(sb)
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
            see_link = sb.find_element(sel, timeout=8)
            print(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    if see_link is None:
        try:
            for a in sb.find_elements("a"):
                if (a.text or "").strip().lower() == "see":
                    see_link = a
                    print("✅ 通过文本 'See' 找到链接")
                    break
        except Exception:
            pass

    if see_link is None:
        print(f"❌ 未找到 'See' 链接（当前 URL: {sb.get_current_url()}）")
        sb.save_screenshot("login_dashboard_fail.png")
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


def _submit_renew(sb):
    """点击模态框内的 Renew 提交按钮"""
    print("🖱️  点击模态框中的 Renew 按钮...")
    try:
        submit = sb.find_element('div.modal-footer button.btn.btn-primary', timeout=10)
        submit.click()
    except Exception:
        sb.execute_script("""
            (function(){
                var m = document.querySelector('div.modal.show .modal-footer button.btn.btn-primary')
                     || document.querySelector('div.modal.show button.btn.btn-primary');
                if (m) m.click();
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
        elif any(kw in low for kw in ("renewed", "success", "extended")):
            send_tg_message("✅", "续期成功", alert_text)
        else:
            send_tg_message("ℹ️", "续期操作已执行", alert_text)
    else:
        print("ℹ️ 未检测到明确的提示框，可能续期操作未生效")
        send_tg_message("ℹ️", "续期操作已执行", "未检测到明确提示")


def renew_server(sb):
    """进入详情页 -> 打开 Renew 模态框 -> 提交 -> 读取结果"""
    print("\n" + "#" * 25)
    print("  开始自动续期流程")
    print("#" * 25)

    if not _goto_server_detail(sb):
        return
    if not _open_renew_modal(sb):
        return
    _submit_renew(sb)
    _check_renew_result(sb)


def _detect_exit_timezone(proxy_str=None):
    """查询出口 IP 的 IANA 时区，供浏览器 TZ 对齐。"""
    s = requests.Session()
    s.trust_env = False
    if proxy_str:
        s.proxies.update({"http": proxy_str, "https": proxy_str})
    try:
        r = s.get("https://ipinfo.io/json", timeout=8)
        tz = (r.json() or {}).get("timezone")
        if isinstance(tz, str) and re.match(r'^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$', tz):
            return tz
    except Exception as e:
        print(f"⚠️ 出口时区探测失败（不设置浏览器时区）: {e}")
    return None


def main():
    print("#" * 25)
    print("   katabump 自动登录续期")
    print("#" * 25)

    proxy_str = os.environ.get("HTTP_PROXY", "").strip() or None
    print(f"🔗 使用 HTTP_PROXY 代理: {proxy_str}" if proxy_str else "🌐 直连访问（未设置 HTTP_PROXY）")

    timezone_id = _detect_exit_timezone(proxy_str)
    if timezone_id:
        print(f"🕒 浏览器时区跟随出口 IP: {timezone_id}")

    from playwright_engine import PlaywrightSession, close_login_browser, os_x11_login

    accounts = load_accounts()
    if not accounts:
        print("❌ 未配置任何账号: 请设置 USERS_JSON 或 KATABUMP_EMAIL/KATABUMP_PASSWORD")
        sys.exit(1)

    print(f"📋 共 {len(accounts)} 个账号待续期")
    failed_logins = 0
    for idx, acct in enumerate(accounts, 1):
        global CURRENT_EMAIL
        CURRENT_EMAIL = acct["email"]
        print("\n" + "=" * 30)
        print(f"📧 账号 {idx}/{len(accounts)}: {acct['email']}")
        print("=" * 30)

        profile_dir = None
        try:
            ok, reason, profile_dir, cdp_port = os_x11_login(
                acct["email"], acct["password"],
                proxy=proxy_str, timezone_id=timezone_id, base_url=BASE_URL,
            )
            if ok:
                print("🧭 通过 CDP 接管登录后的 Chrome 续期...", flush=True)
                with PlaywrightSession(cdp_port) as sb:
                    sb.open(BASE_URL + "/dashboard")
                    time.sleep(6)
                    page_title = sb.get_title() or ""
                    cur_url = (sb.get_current_url() or "").lower()
                    print(f"📍 当前 URL: {sb.get_current_url()} | 标题: {page_title}", flush=True)
                    if "dashboard" in page_title.lower() or f"{BASE_URL}/dashboard" in cur_url:
                        renew_server(sb)
                    else:
                        ok = False
                        reason = f"接管会话未进入 Dashboard（当前页面: {page_title} / {cur_url}）"
        except Exception as e:
            ok = False
            reason = f"运行异常: {type(e).__name__}: {e}"[:200]
        finally:
            if profile_dir:
                close_login_browser(profile_dir)
                shutil.rmtree(profile_dir, ignore_errors=True)

        if not ok:
            failed_logins += 1
            print(f"\n❌ 账号 {acct['email']} 失败。原因: {reason}", flush=True)
            send_tg_message("❌", "登录/续期失败", reason)

    if failed_logins:
        print(f"❌ {failed_logins}/{len(accounts)} 个账号失败")
        sys.exit(1)


if __name__ == "__main__":
    main()
