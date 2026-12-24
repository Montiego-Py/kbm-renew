#!/bin/bash
# 在 setup_proxy.sh 生成的 proxy outbound 之上，启用 sing-box TUN 全隧道
set -e
export LC_ALL=C

bash <(wget -qO- https://main.ssss.nyc.mn/setup_proxy.sh)

# 注意：setup_proxy.sh 写的是 $GITHUB_ENV，当前 shell 读不到，直接按 NODE_LINK 判断
if [ -z "${NODE_LINK:-}" ]; then
  echo "[INFO] 未配置 NODE_LINK，跳过 TUN，直连模式"
  exit 0
fi

if ! grep -q '"tag": *"proxy"' sing-box-config.json; then
  echo "[ERROR] setup_proxy.sh 未生成 proxy outbound"
  exit 1
fi

sudo modprobe tun || true
if [ ! -e /dev/net/tun ]; then
  sudo mkdir -p /dev/net
  sudo mknod /dev/net/tun c 10 200
  sudo chmod 600 /dev/net/tun
fi

orig_ip=$(curl -s --max-time 10 https://api.ip.sb/ip || true)
echo "🌐 原始出口IP: ${orig_ip:-unknown}"

# 节点自身域名须由 local-dns 直连解析（remote-dns 依赖 proxy 出站，自举解析会死循环）
# TUN 仅分配 IPv4，ipv4_only 防止返回 AAAA 后客户端尝试 IPv6 绕过隧道
jq '{
  log: {level: "warn"},
  inbounds: [{
    type: "tun", tag: "tun-in", interface_name: "tun0",
    address: ["172.19.0.1/30"],
    auto_route: true, strict_route: true, stack: "system"
  }],
  outbounds: ([.outbounds[] | select(.tag == "proxy")] + [
    {type: "direct", tag: "direct"}
  ]),
  dns: {
    servers: [
      {type: "local", tag: "local-dns", detour: "direct"},
      {type: "udp", tag: "remote-dns", server: "1.1.1.1", detour: "proxy"}
    ],
    final: "remote-dns",
    strategy: "ipv4_only"
  },
  route: {
    rules: [
      {action: "sniff"},
      {protocol: "dns", action: "hijack-dns"},
      {ip_is_private: true, outbound: "direct"}
    ],
    default_domain_resolver: "local-dns",
    auto_detect_interface: true,
    final: "proxy"
  }
}' sing-box-config.json > /tmp/sing-box-tun.json

if ! sudo ./sing-box check -c /tmp/sing-box-tun.json; then
  echo "❌ sing-box TUN 配置校验失败"
  exit 1
fi

pkill -f './sing-box run' 2>/dev/null || true
sleep 2
sudo ./sing-box run -c /tmp/sing-box-tun.json > /tmp/sing-box-tun.log 2>&1 &
sleep 5

# 不带 -x 验证全局路由已生效，避免 WebRTC/DNS 走本地机房
for i in 1 2 3; do
  new_ip=$(curl -s --max-time 10 https://api.ip.sb/ip || true)
  if [ -n "$new_ip" ] && [ "$new_ip" != "$orig_ip" ]; then
    echo "✅ TUN 全隧道已生效，出口IP: $new_ip"
    echo "🏢 ASN: $(curl -s --max-time 10 https://ipinfo.io/org || true)"
    echo "IS_PROXY=false" >> "$GITHUB_ENV"
    echo "PROXY_SERVER=" >> "$GITHUB_ENV"
    echo "TUN_MODE=true" >> "$GITHUB_ENV"
    exit 0
  fi
  sleep 3
done

echo "❌ TUN 全隧道未生效，sing-box 日志："
cat /tmp/sing-box-tun.log
exit 1
