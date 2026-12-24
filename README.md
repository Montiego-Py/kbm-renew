## 🚀 katabump 自动续期（GitHub Actions）

基于 GitHub Actions 定时登录 [katabump](https://dashboard.katabump.com) 自动续期：
X11 系统键鼠过登录页 Cloudflare Turnstile，登录后通过 CDP 接管同一 Chrome 实例执行续期，支持多账号与 Telegram 通知。

默认 **GitHub Runner 直连**即可过 Turnstile；仅在出口 IP 被 CF 风控时才需要额外配置 `HTTP_PROXY`。

━━━━━━━━━━━━━━━━━━━━━

🔐 Secrets 配置说明

| Secret 名称        | 是否必填 | 说明                                               |
|--------------------|----------|----------------------------------------------------|
| USERS_JSON         | ❌ 可选  | 多账号 JSON（配置后优先于单账号，格式见下）          |
| KATABUMP_EMAIL     | ❌ 可选  | katabump 登录邮箱（未配置 USERS_JSON 时使用）        |
| KATABUMP_PASSWORD  | ❌ 可选  | katabump 登录密码（未配置 USERS_JSON 时使用）        |
| HTTP_PROXY         | ❌ 可选  | HTTP(S) 代理地址，如 `http://user:pass@host:port`（不配置则直连） |
| TG_BOT_TOKEN       | ❌ 可选  | Telegram Bot Token（用于发送通知）                  |
| TG_CHAT_ID         | ❌ 可选  | Telegram Chat ID（接收通知的用户或群组 ID）         |

━━━━━━━━━━━━━━━━━━━━━━
### 多账号（USERS_JSON）

配置 `USERS_JSON` 可一次续期多个账号（脚本按顺序独立登录续期）：

```json
[{"username": "your_email@example.com", "password": "your_password"}, {"username": "another@example.com", "password": "pwd"}]
```

未配置 `USERS_JSON` 时，使用 `KATABUMP_EMAIL` + `KATABUMP_PASSWORD` 单账号。

### 注意事项
- 默认每天北京时间 **09:28 / 21:28** 各运行一次（避开整点减少 Actions 排队），也可在 Actions 页面手动触发。
- 平台只支持到期前 1~2 天续期，未到窗口时会推送「未到续期时间」提示。

━━━━━━━━━━━━━━━━━━━━━━
## 🙏 鸣谢

- 续期业务流程（Dashboard → 服务器详情 → Renew 模态框 → 结果推送）与账号配置参考自 [eooce/katabump-renew](https://github.com/eooce/katabump-renew)。
- Turnstile 过盾环境与策略（llvmpipe WebGL 启动参数、窗口焦点、先被动后点击、减少反检测旗标）参考自 [kyuphoenix/cloudflare-solver](https://github.com/kyuphoenix/cloudflare-solver) 的实测结论。
- 浏览器与系统工具：[Playwright](https://github.com/microsoft/playwright)（阶段2 CDP 接管）、Xvfb + xdotool + Pillow（阶段1 X11 键鼠与画面定位）。
