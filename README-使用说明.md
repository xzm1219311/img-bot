# img-bot 生图机器人 — 使用说明

自用。Telegram 发提示词 → NeoHeberg 上的 bot 排队 → Kaggle GPU（T4）跑 Pony Diffusion V6 XL → 图发回 Telegram。
不用再管隧道链接死活。每次生成几分钟（Kaggle 开机 + 下 6.9GB 模型 + 出图），GPU 额度 30 小时/周。

## 一、准备两样东西

### 1. Telegram 机器人 token
Telegram 里找 **@BotFather** → 发 `/newbot` → 起名字 → 拿到 token（形如 `123456:ABC-DEF...`）。记下机器人用户名。

### 2. Kaggle API 令牌
打开 https://www.kaggle.com/settings → 往下找 **API** → **Generate New Token** → 复制 `KGAT_` 开头那串令牌（只显示一次，丢了就重新生成）。
另外还要你的 Kaggle 用户名（个人主页地址 kaggle.com/你的用户名）。
注意：Kaggle 账号要先完成手机号验证才能用 GPU（你的已验证）。

## 二、安装（NeoHeberg 终端粘贴一行）

```bash
curl -fsSL https://cdn.jsdelivr.net/gh/xzm1219311/img-bot@main/install.sh | bash
```

脚本会依次问你粘贴 BOT_TOKEN、Kaggle 用户名、Kaggle API 令牌（KGAT_ 开头，手机终端粘贴即可）。
装完自动启动、开机自启。重复运行不丢配置。

> 前提：GitHub 仓库 `xzm1219311/img-bot` 需为**公开**，jsDelivr 才能拉（代码里没有密钥，密钥只在服务器 `/etc/img-bot.env`，权限 600）。
> 仓库私有的话，先把 `bot.py`、`kernel_template.py`、`install.sh` 三个文件放到同一目录再跑 `bash install.sh`，脚本会优先用本地文件。

## 三、使用

1. Telegram 打开你的机器人，发 `/start` —— 第一个发的人绑定为主人，之后只响应你。
2. 发英文标签提示词，例如：
   ```
   1girl, solo, long hair, school uniform, outdoors, smile
   ```
3. 可选参数写在后面：
   - `--size 832x1216` 竖图（默认 1024x1024，横图 1216x832）
   - `--seed 12345` 固定种子（不写随机，出图后会告诉你种子，复现用）
   - `--steps 30` 步数（默认 25）
   - `--cfg 7`（默认 7）
   - `--neg 标签` 自定义负面词
4. `/status` 看队列。生成中再发提示词会排队，一次只跑一个。

质量词 `score_9, score_8_up, score_7_up, rating_explicit` 和默认负面词会自动加，不用自己写。

## 四、常见问题

- **等很久没图**：第一次要下模型，5~10 分钟正常。超过 30 分钟 bot 会放弃并提示，多半是 GPU 额度用完（30 小时/周）或 Kaggle 排队，晚点再试。
- **Kaggle 运行失败**：去 kaggle.com 看你的 kernel `img-bot-gen` 的日志。常见：额度用完、模型下载失败（重发一次）。
- **bot 没反应**：NeoHeberg 终端 `systemctl status img-bot`，日志 `journalctl -u img-bot -n 50`。
- **换主人**：删服务器上 `/opt/img-bot/owner.json` 后重启服务，再发 /start。
- **改配置**：编辑 `/etc/img-bot.env` 后 `systemctl restart img-bot`。
- **加速下模型**（可选）：把模型文件做成 Kaggle Dataset 挂到 kernel 上可跳过下载，当前版本每次运行重新下载，这是主要等待时间。

## 文件

- `bot.py` — Telegram 长轮询 + 队列 + Kaggle API（纯标准库）
- `kernel_template.py` — Kaggle 上跑的生图代码（bot 每次注入参数后 push）
- `install.sh` — 一键安装（幂等，systemd，MemoryMax 200M）
