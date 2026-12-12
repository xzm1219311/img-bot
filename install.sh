#!/bin/bash
# img-bot 一键安装（Debian/Ubuntu，root，幂等）。NeoHeberg 终端里粘贴运行。
# 可预先用环境变量传入: BOT_TOKEN=... KAGGLE_USERNAME=... KAGGLE_API_TOKEN=KGAT_... bash install.sh
set -e
APP_DIR=/opt/img-bot
ENV_FILE=/etc/img-bot.env
BASE="https://cdn.jsdelivr.net/gh/xzm1219311/img-bot@main"
RAW="https://raw.githubusercontent.com/xzm1219311/img-bot/main"
SCRIPT_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"

if [ "$(id -u)" != "0" ]; then echo "请用 root 运行"; exit 1; fi
command -v python3 >/dev/null 2>&1 || { apt-get update -y && apt-get install -y python3; }
command -v curl >/dev/null 2>&1 || { apt-get update -y && apt-get install -y curl ca-certificates; }

mkdir -p "$APP_DIR"
for f in bot.py kernel_template.py; do
  if [ -f "$SCRIPT_DIR/$f" ]; then
    cp "$SCRIPT_DIR/$f" "$APP_DIR/$f"
  else
    echo "下载 $f ..."
    # jsDelivr 优先: raw.githubusercontent.com 没有 IPv6，IPv6-only 机器拉不到
    # 注意: 仓库若为私有，jsDelivr 拉不到——先把仓库设为公开（代码里没有密钥），或把文件传到本目录再跑
    curl -fsSL --max-time 60 "$BASE/$f" -o "$APP_DIR/$f" || curl -fsSL --max-time 60 "$RAW/$f" -o "$APP_DIR/$f"
  fi
done
python3 -m py_compile "$APP_DIR/bot.py" "$APP_DIR/kernel_template.py"

# 读旧配置（重复运行不丢密钥/主人）
OLD_TOKEN=""; OLD_KUSER=""; OLD_KKEY=""; OLD_KTOKEN=""; OLD_OWNER=""
if [ -f "$ENV_FILE" ]; then
  OLD_TOKEN=$(sed -n 's/^BOT_TOKEN=//p' "$ENV_FILE" | head -1)
  OLD_KUSER=$(sed -n 's/^KAGGLE_USERNAME=//p' "$ENV_FILE" | head -1)
  OLD_KKEY=$(sed -n 's/^KAGGLE_KEY=//p' "$ENV_FILE" | head -1)
  OLD_KTOKEN=$(sed -n 's/^KAGGLE_API_TOKEN=//p' "$ENV_FILE" | head -1)
  OLD_OWNER=$(sed -n 's/^OWNER_ID=//p' "$ENV_FILE" | head -1)
fi
TOKEN="${BOT_TOKEN:-$OLD_TOKEN}"
KUSER="${KAGGLE_USERNAME:-$OLD_KUSER}"
KTOKEN="${KAGGLE_API_TOKEN:-${OLD_KTOKEN:-${KAGGLE_KEY:-$OLD_KKEY}}}"
OWNER="${OWNER_ID:-$OLD_OWNER}"

if [ -z "$TOKEN" ]; then
  echo "还没 BOT_TOKEN。先在 Telegram 里找 @BotFather 发 /newbot 建机器人，拿到 token。"
  printf "粘贴 BOT_TOKEN 后回车: "; read -r TOKEN < /dev/tty
fi
case "$TOKEN" in
  *:* ) ;;
  * ) echo "token 格式不对（应形如 123456:ABC-DEF...），已中止"; exit 1 ;;
esac
if [ -z "$KUSER" ]; then
  printf "Kaggle 用户名（kaggle.com/settings 里看）: "; read -r KUSER < /dev/tty
fi
if [ -z "$KTOKEN" ]; then
  echo "Kaggle API 令牌: kaggle.com/settings -> API -> Generate New Token，复制 KGAT_ 开头那串（只显示一次）。"
  printf "粘贴 Kaggle API 令牌（KGAT_...）后回车: "; read -r KTOKEN < /dev/tty
fi
case "$KTOKEN" in
  KGAT_* ) ;;
  * ) echo "提示: 不是 KGAT_ 开头，将按旧版 kaggle.json key（Basic Auth）处理" ;;
esac
[ -n "$KUSER" ] && [ -n "$KTOKEN" ] || { echo "Kaggle 用户名/令牌不能为空，已中止"; exit 1; }

{
  printf 'BOT_TOKEN=%s\n' "$TOKEN"
  printf 'KAGGLE_USERNAME=%s\n' "$KUSER"
  printf 'KAGGLE_API_TOKEN=%s\n' "$KTOKEN"
  [ -n "$OWNER" ] && printf 'OWNER_ID=%s\n' "$OWNER"
  printf 'OWNER_FILE=%s/owner.json\n' "$APP_DIR"
} > "$ENV_FILE"
chmod 600 "$ENV_FILE"

cat > /etc/systemd/system/img-bot.service <<'UNIT'
[Unit]
Description=img-bot telegram image generation (Kaggle GPU)
After=network-online.target
Wants=network-online.target
[Service]
EnvironmentFile=/etc/img-bot.env
WorkingDirectory=/opt/img-bot
ExecStart=/usr/bin/python3 /opt/img-bot/bot.py
Restart=always
RestartSec=3
MemoryMax=200M
NoNewPrivileges=true
PrivateTmp=true
[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable img-bot >/dev/null 2>&1 || true
systemctl restart img-bot
sleep 2
echo "========================================"
if systemctl is-active --quiet img-bot; then
  echo "img-bot 已启动（长轮询，开机自启、崩溃重启）"
  echo "去 Telegram 打开你的机器人，发 /start 绑定主人，然后发提示词试一张。"
else
  echo "img-bot 没起来，看日志: journalctl -u img-bot -n 50"
fi
