#!/usr/bin/env python3
"""img-bot 自测：全 mock，不连 Telegram/Kaggle。运行: python3 test_bot.py"""
import base64
import json
import os
import sys
import tempfile

os.environ["BOT_TOKEN"] = "123456:TEST"
os.environ["KAGGLE_USERNAME"] = "testuser"
os.environ["KAGGLE_API_TOKEN"] = "KGAT_testtoken"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)

# 1. 参数解析
p = bot.parse_prompt("1girl, solo --size 832x1216 --seed 42 --steps 30 --cfg 6.5")
check("parse size/seed/steps/cfg", (p["width"], p["height"], p["seed"], p["steps"], p["cfg"]) == (832, 1216, 42, 30, 6.5))
check("parse prompt clean", p["prompt"] == "1girl, solo")
p2 = bot.parse_prompt("cat --neg blurry, lowres")
check("parse neg", p2["negative"] == "blurry, lowres" and p2["prompt"] == "cat")
check("random seed filled", bot.parse_prompt("cat")["seed"] > 0)
for bad in ("--size 100x100 cat", "cat --steps 5", "   "):
    try:
        bot.parse_prompt(bad); check(f"reject {bad!r}", False)
    except ValueError:
        check(f"reject {bad!r}", True)

# 2. 提示词注入转义：引号/换行/代码片段不能破坏 kernel 代码
evil = 'a "quoted" prompt\nimport os; os.system("id")\n__PARAMS_B64__ \u2028 end'
params = bot.parse_prompt(evil.replace("\n", " "))  # bot 层先压空白
params["prompt"] = evil  # 直接塞原始恶意串测注入层
code = bot.build_kernel_code(params)
compile(code, "kernel.py", "exec")  # 语法必须完好
check("kernel code compiles with evil prompt", True)
check("evil text not in code body", "os.system" not in code)
# 还原参数验证无损
import re
m = re.search(r'b64decode\("([A-Za-z0-9+/=]+)"\)', code)
restored = json.loads(base64.b64decode(m.group(1)).decode())
check("params round-trip lossless", restored["prompt"] == evil)

# 3. owner 锁定
with tempfile.TemporaryDirectory() as d:
    bot.OWNER_FILE = os.path.join(d, "owner.json")
    bot.owner["id"] = None
    sent = []
    bot.send = lambda chat, text: sent.append((chat, text)) or {"message_id": 1}
    bot.handle_message({"chat": {"id": 1}, "from": {"id": 111}, "text": "/start"})
    check("first /start binds owner", bot.owner["id"] == 111)
    bot.handle_message({"chat": {"id": 2}, "from": {"id": 222}, "text": "/start"})
    check("second user rejected", "已有主人" in sent[-1][1])
    before = len(sent)
    bot.handle_message({"chat": {"id": 2}, "from": {"id": 222}, "text": "1girl"})
    check("non-owner prompt ignored", len(sent) == before and bot.jobs.qsize() == 0)
    bot.owner["id"] = None
    bot.load_owner()
    check("owner persists to file", bot.owner["id"] == 111)

# 4. mock Kaggle 全流程 push -> status -> output -> photo
calls = []
status_seq = iter(["queued", "running", "complete"])
def fake_kaggle(method, path, params=None, body=None, timeout=60):
    calls.append((method, path, params, body))
    if path == "/kernels/push":
        assert body["enableGpu"] and body["enableInternet"] and body["isPrivate"]
        assert body["slug"] == "testuser/img-bot-gen" and body["newTitle"] == "img-bot-gen"
        assert body["machineShape"] == "NvidiaTeslaT4"
        return {"ref": "/testuser/img-bot-gen", "versionNumber": 1}
    if path == "/kernels/status":
        assert params == {"userName": "testuser", "kernelSlug": "img-bot-gen"}
        return {"status": next(status_seq), "failureMessage": ""}
    if path == "/kernels/output":
        return {"files": [{"name": "params.json", "url": "https://example.invalid/p"},
                          {"name": "output.png", "url": "https://example.invalid/o"}],
                "log": ""}
    raise AssertionError(path)
bot.kaggle_request = fake_kaggle
bot.POLL_SEC = 0
bot.download_output_png_orig = bot.download_output_png

class FakeResp:
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, n=-1): return b"\x89PNG-fake"
bot.urllib.request.urlopen = lambda req, timeout=0: FakeResp()
photos, edits = [], []
bot.send_photo = lambda chat, data, caption: photos.append((chat, data, caption))
bot.edit = lambda chat, mid, text: edits.append(text)
bot.run_job(999, bot.parse_prompt("1girl, solo --seed 7"), 55)
check("mock flow sends photo", len(photos) == 1 and photos[0][1].startswith(b"\x89PNG"))
check("caption has seed", "seed" in photos[0][2] and "7" in photos[0][2])
check("status updates sent", any("排队" in e or "生成中" in e for e in edits))

# 5. kernel error 状态 -> 友好报错
bot.kaggle_request = lambda m, p, params=None, body=None, timeout=60: (
    {"status": "error", "failureMessage": "GPU quota exceeded"} if p == "/kernels/status" else {})
try:
    bot.run_job(999, bot.parse_prompt("cat"), 56)
    check("error status raises", False)
except RuntimeError as e:
    check("error status raises with message", "GPU quota" in str(e))

# 6. Kaggle 鉴权: KGAT_ -> Bearer, 旧 key -> Basic
check("KGAT token uses Bearer", bot.kaggle_auth_header() == "Bearer KGAT_testtoken")
bot.KAGGLE_API_TOKEN = "legacykey"
check("legacy key uses Basic", bot.kaggle_auth_header() ==
      "Basic " + base64.b64encode(b"testuser:legacykey").decode())
bot.KAGGLE_API_TOKEN = "KGAT_testtoken"

print("\n" + ("ALL PASS" if not fails else f"FAILED: {fails}"))
sys.exit(1 if fails else 0)
