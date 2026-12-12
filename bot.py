#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""img-bot: Telegram 生图机器人（自用，owner 锁定）。

流程：用户发提示词 -> 本机排队（一次一个）-> Kaggle API push kernel（GPU T4 + 联网）
-> 轮询状态 -> 下载 output.png -> 发回 Telegram。
纯标准库。环境变量：BOT_TOKEN / KAGGLE_USERNAME / KAGGLE_API_TOKEN（必填，KGAT_ 新令牌；旧 KAGGLE_KEY 亦可）
可选：OWNER_ID / OWNER_FILE / KERNEL_SLUG / KERNEL_TITLE / JOB_TIMEOUT_SEC / POLL_SEC
"""
import base64
import html
import json
import os
import queue
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
KAGGLE_USERNAME = os.environ.get("KAGGLE_USERNAME", "").strip()
KAGGLE_KEY = os.environ.get("KAGGLE_KEY", "").strip()
KAGGLE_API_TOKEN = os.environ.get("KAGGLE_API_TOKEN", "").strip() or KAGGLE_KEY
OWNER_ID = os.environ.get("OWNER_ID", "").strip()
_HERE = os.path.dirname(os.path.abspath(__file__))
OWNER_FILE = os.environ.get("OWNER_FILE", os.path.join(_HERE, "owner.json"))
KERNEL_TITLE = os.environ.get("KERNEL_TITLE", "img-bot-gen")
# Kaggle 的 slug 由 title 派生（小写、空格变连字符），id 里的 slug 必须与之一致
KERNEL_SLUG = os.environ.get("KERNEL_SLUG", KERNEL_TITLE.lower().replace(" ", "-"))
JOB_TIMEOUT_SEC = int(os.environ.get("JOB_TIMEOUT_SEC", "1800"))   # 含下模型，默认 30 分钟
POLL_SEC = int(os.environ.get("POLL_SEC", "20"))
API = f"https://api.telegram.org/bot{TOKEN}"
KAGGLE_API = "https://www.kaggle.com/api/v1"

owner = {"id": int(OWNER_ID) if OWNER_ID.isdigit() else None}
jobs = queue.Queue()
job_lock = threading.Lock()
active = {"running": False}

HELP = ("🎨 <b>生图机器人</b>\n\n"
        "直接发英文提示词（Pony 标签风），例如：\n"
        "<code>1girl, solo, long hair, school uniform, outdoors, smile</code>\n\n"
        "可选参数（写在提示词后面）：\n"
        "• <code>--size 832x1216</code> 尺寸（默认 1024x1024，竖图 832x1216，横图 1216x832）\n"
        "• <code>--seed 12345</code> 种子（不写随机，生成完会告诉你种子）\n"
        "• <code>--steps 30</code> 步数（默认 25）\n"
        "• <code>--cfg 7</code> CFG（默认 7）\n"
        "• <code>--neg 标签</code> 自定义负面词（不写用默认）\n\n"
        "质量词 score_9 等会自动加，不用自己写。\n"
        "每次生成要等几分钟（Kaggle 开机+下模型+出图），排队时发新提示词会排在后面。\n"
        "/status 看队列 · /help 帮助")

# ---------------- owner binding（同 sub-bot 模式） ----------------
def load_owner():
    if owner["id"] is not None:
        return
    try:
        with open(OWNER_FILE, encoding="utf-8") as f:
            owner["id"] = int(json.load(f)["owner_id"])
    except Exception:
        pass

def bind_owner(uid):
    owner["id"] = uid
    try:
        with open(OWNER_FILE, "w", encoding="utf-8") as f:
            json.dump({"owner_id": uid}, f)
        os.chmod(OWNER_FILE, 0o600)
    except Exception as e:
        print(f"保存主人绑定失败: {e}", flush=True)

def is_owner(uid):
    return owner["id"] is not None and uid == owner["id"]

# ---------------- Telegram API ----------------
def tg(method, params=None, timeout=30):
    data = json.dumps(params or {}).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode())
    if not j.get("ok"):
        raise RuntimeError(f"{method}: {j.get('description')}")
    return j.get("result")

def send(chat, text):
    return tg("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                              "disable_web_page_preview": True})

def edit(chat, message_id, text):
    try:
        tg("editMessageText", {"chat_id": chat, "message_id": message_id,
                               "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

def send_photo(chat, png_bytes, caption):
    boundary = "----imgbot" + uuid.uuid4().hex
    body = b""
    for name, val in (("chat_id", str(chat)), ("caption", caption[:1024]),
                      ("parse_mode", "HTML")):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                 f"{val}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
             f"filename=\"output.png\"\r\nContent-Type: image/png\r\n\r\n").encode()
    body += png_bytes + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{API}/sendPhoto", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        j = json.loads(r.read().decode())
    if not j.get("ok"):
        raise RuntimeError(f"sendPhoto: {j.get('description')}")
    return j.get("result")

# ---------------- 提示词解析 ----------------
def parse_prompt(text):
    """解析 'prompt --size 832x1216 --seed 1 --steps 30 --cfg 7 --neg ...'，返回 params dict。
    解析失败抛 ValueError（中文消息）。"""
    params = {"width": 1024, "height": 1024, "seed": 0, "steps": 25, "cfg": 7.0, "negative": ""}
    m = re.search(r"--neg\s+(.+)$", text, re.S)
    if m:
        params["negative"] = m.group(1).strip()
        text = text[:m.start()]
    m = re.search(r"--size\s+(\d{3,4})\s*[xX×]\s*(\d{3,4})", text)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        if not (512 <= w <= 1536 and 512 <= h <= 1536):
            raise ValueError("尺寸要在 512~1536 之间")
        params["width"] = w // 64 * 64
        params["height"] = h // 64 * 64
        text = text[:m.start()] + text[m.end():]
    for key, pat, conv in (("seed", r"--seed\s+(\d+)", int),
                           ("steps", r"--steps\s+(\d+)", int),
                           ("cfg", r"--cfg\s+([\d.]+)", float)):
        m = re.search(pat, text)
        if m:
            params[key] = conv(m.group(1))
            text = text[:m.start()] + text[m.end():]
    if not (10 <= params["steps"] <= 60):
        raise ValueError("步数要在 10~60 之间")
    if not (1 <= params["cfg"] <= 15):
        raise ValueError("CFG 要在 1~15 之间")
    prompt = re.sub(r"\s+", " ", text).strip(" ,")
    if not prompt:
        raise ValueError("提示词是空的，发点标签给我")
    if len(prompt) > 1500:
        raise ValueError("提示词太长了（上限 1500 字）")
    if not params["seed"]:
        params["seed"] = random.randint(1, 2**31 - 1)
    params["prompt"] = prompt
    return params

# ---------------- Kaggle API（纯标准库） ----------------
def kaggle_auth_header():
    """新令牌 KGAT_... 走 Bearer；旧 kaggle.json 的 key 走 Basic Auth。"""
    if KAGGLE_API_TOKEN.startswith("KGAT_"):
        return f"Bearer {KAGGLE_API_TOKEN}"
    auth = base64.b64encode(f"{KAGGLE_USERNAME}:{KAGGLE_API_TOKEN}".encode()).decode()
    return f"Basic {auth}"

def kaggle_request(method, path, params=None, body=None, timeout=60):
    url = KAGGLE_API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": kaggle_auth_header(),
        "Content-Type": "application/json",
        "User-Agent": "img-bot/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"Kaggle API HTTP {e.code}: {detail}")
    return json.loads(raw) if raw.strip() else {}

def build_kernel_code(params, template=None):
    """把参数 base64 注入 kernel 模板。提示词不进代码正文，引号/换行都安全。"""
    if template is None:
        with open(os.path.join(_HERE, "kernel_template.py"), encoding="utf-8") as f:
            template = f.read()
    payload = base64.b64encode(json.dumps(params, ensure_ascii=False).encode()).decode()
    assert "__PARAMS_B64__" in template, "kernel 模板缺少占位符"
    return template.replace("__PARAMS_B64__", payload)

def push_kernel(code):
    body = {
        "slug": f"{KAGGLE_USERNAME}/{KERNEL_SLUG}",
        "newTitle": KERNEL_TITLE,
        "text": code,
        "language": "python",
        "kernelType": "script",
        "isPrivate": True,
        "enableGpu": True,
        "enableInternet": True,
        "machineShape": "NvidiaTeslaT4",
        "datasetDataSources": [],
        "competitionDataSources": [],
        "kernelDataSources": [],
        "categoryIds": [],
    }
    resp = kaggle_request("POST", "/kernels/push", body=body)
    if isinstance(resp, dict) and resp.get("error"):
        raise RuntimeError(f"Kaggle push 失败: {resp['error']}")
    return resp

def kernel_status():
    resp = kaggle_request("GET", "/kernels/status",
                          params={"userName": KAGGLE_USERNAME, "kernelSlug": KERNEL_SLUG})
    status = str(resp.get("status", "")).lower()
    return status, resp.get("failureMessage") or ""

def download_output_png():
    resp = kaggle_request("GET", "/kernels/output",
                          params={"userName": KAGGLE_USERNAME, "kernelSlug": KERNEL_SLUG})
    files = resp.get("files") or []
    target = None
    for f in files:
        if str(f.get("name", "")).endswith("output.png"):
            target = f
            break
    if not target or not target.get("url"):
        names = ", ".join(str(f.get("name")) for f in files) or "（无文件）"
        raise RuntimeError(f"kernel 完成了但没找到 output.png，输出文件：{names}")
    req = urllib.request.Request(target["url"], headers={"User-Agent": "img-bot/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise RuntimeError("图片文件异常过大，已放弃下载")
    return data

# ---------------- 任务执行 ----------------
def run_job(chat, params, status_msg_id):
    started = time.time()
    code = build_kernel_code(params)
    edit(chat, status_msg_id, "🚀 已提交 Kaggle，排队开机中…（下模型+出图，几分钟）")
    push_kernel(code)
    last_note = ""
    while True:
        elapsed = int(time.time() - started)
        if elapsed > JOB_TIMEOUT_SEC:
            raise TimeoutError(f"等了 {elapsed // 60} 分钟还没出图，已放弃。"
                               "可能是 Kaggle GPU 额度用完或排队太久，晚点再试。")
        time.sleep(POLL_SEC)
        try:
            status, failure = kernel_status()
        except Exception as e:
            print(f"status 查询失败（继续等）: {e}", flush=True)
            continue
        if status in ("complete", "completed", "success"):
            break
        if status in ("error", "failed", "cancelled", "canceled"):
            raise RuntimeError(f"Kaggle 运行失败：{failure or status}")
        note = {"queued": "⏳ Kaggle 排队中", "running": "🎨 生成中（下模型/出图）"}.get(
            status, f"⏳ 状态 {status or '未知'}")
        note += f"…已等 {elapsed // 60} 分 {elapsed % 60} 秒"
        if note != last_note:
            edit(chat, status_msg_id, note)
            last_note = note
    edit(chat, status_msg_id, "⬇️ 出图完成，下载中…")
    png = download_output_png()
    caption = (f"✅ seed <code>{params['seed']}</code> · {params['width']}x{params['height']}"
               f" · steps {params['steps']} · cfg {params['cfg']}\n"
               f"<code>{html.escape(params['prompt'][:300])}</code>")
    send_photo(chat, png, caption)
    edit(chat, status_msg_id, f"✅ 完成（用时 {int(time.time() - started) // 60} 分钟）")

def worker():
    while True:
        chat, params, status_msg_id = jobs.get()
        with job_lock:
            active["running"] = True
        try:
            run_job(chat, params, status_msg_id)
        except Exception as e:
            print(f"job error: {e}", flush=True)
            try:
                edit(chat, status_msg_id, f"❌ {html.escape(str(e))}")
            except Exception:
                pass
        finally:
            with job_lock:
                active["running"] = False
            jobs.task_done()

# ---------------- 消息处理 ----------------
def handle_message(msg):
    chat = msg["chat"]["id"]
    uid = (msg.get("from") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if text.startswith("/start"):
        if owner["id"] is None and uid:
            bind_owner(uid)
            send(chat, "✅ 已绑定你为主人，之后只响应你。\n\n" + HELP)
        elif is_owner(uid):
            send(chat, HELP)
        else:
            send(chat, "这个机器人已有主人，不对外开放。")
        return
    if not is_owner(uid):
        return
    try:
        if text.startswith("/help"):
            send(chat, HELP)
        elif text.startswith("/status"):
            with job_lock:
                running = active["running"]
            send(chat, f"当前：{'有任务生成中' if running else '空闲'}，排队 {jobs.qsize()} 个。")
        elif text:
            try:
                params = parse_prompt(text)
            except ValueError as e:
                send(chat, f"❌ {html.escape(str(e))}")
                return
            ahead = jobs.qsize() + (1 if active["running"] else 0)
            note = "⏳ 已收到，排队中…" if ahead else "⏳ 已收到，准备提交…"
            if ahead:
                note += f"（前面还有 {ahead} 个）"
            sent = send(chat, note)
            jobs.put((chat, params, sent["message_id"]))
    except Exception as e:
        print(f"handle_message error: {e}", flush=True)
        try:
            send(chat, f"❌ 出错：{html.escape(str(e))}")
        except Exception:
            pass

def main():
    missing = [n for n, v in (("BOT_TOKEN", TOKEN), ("KAGGLE_USERNAME", KAGGLE_USERNAME),
                              ("KAGGLE_API_TOKEN", KAGGLE_API_TOKEN)) if not v]
    if missing:
        print(f"缺少环境变量: {', '.join(missing)}", flush=True)
        sys.exit(1)
    load_owner()
    me = tg("getMe")
    print(f"img-bot 启动: @{me.get('username')} owner={'已绑定' if owner['id'] else '未绑定(等第一个/start)'}"
          f" kernel={KAGGLE_USERNAME}/{KERNEL_SLUG}", flush=True)
    threading.Thread(target=worker, daemon=True).start()
    offset = None
    while True:
        try:
            params = {"timeout": 50, "allowed_updates": ["message"]}
            if offset is not None:
                params["offset"] = offset
            updates = tg("getUpdates", params, timeout=70) or []
            for u in updates:
                offset = u["update_id"] + 1
                if "message" in u:
                    threading.Thread(target=handle_message, args=(u["message"],), daemon=True).start()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                print("BOT_TOKEN 无效(401)，退出", flush=True)
                sys.exit(1)
            print(f"getUpdates HTTP {e.code}，5秒后重试", flush=True)
            time.sleep(5)
        except Exception as e:
            print(f"getUpdates error: {e}，5秒后重试", flush=True)
            time.sleep(5)

if __name__ == "__main__":
    main()
