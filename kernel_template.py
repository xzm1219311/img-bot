#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kaggle kernel 模板：Pony Diffusion V6 XL 生图。

bot 每次运行时把参数 JSON 用 base64 编码后替换下面的 __PARAMS_B64__ 占位符再 push。
提示词不直接拼进代码，避免引号/换行把代码弄坏。
输出：/kaggle/working/output.png（只放这一张图，模型下到 /tmp，避免 output 被 7GB 模型撑爆）
"""
import base64
import json
import os
import subprocess
import sys

PARAMS = json.loads(base64.b64decode("__PARAMS_B64__").decode("utf-8"))

MODEL_URL = ("https://huggingface.co/LyliaEngine/Pony_Diffusion_V6_XL/resolve/main/"
             "ponyDiffusionV6XL_v6StartWithThisOne.safetensors")
MODEL_PATH = "/tmp/ponyDiffusionV6XL.safetensors"
OUTPUT_PATH = "/kaggle/working/output.png"

QUALITY_PREFIX = "score_9, score_8_up, score_7_up, rating_explicit"
NEGATIVE = ("score_6, score_5, score_4, source_pony, source_furry, "
            "lowres, bad anatomy, bad hands, text, error, missing fingers, "
            "extra digit, fewer digits, cropped, worst quality, low quality, "
            "normal quality, jpeg artifacts, signature, watermark, username, blurry")


def ensure_deps():
    try:
        import diffusers  # noqa: F401
        import transformers  # noqa: F401
        import accelerate  # noqa: F401
    except ImportError:
        print("installing diffusers/transformers/accelerate ...", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q",
                               "diffusers", "transformers", "accelerate", "safetensors"])


def find_cached_model():
    """如果挂了 Dataset 且里面有模型文件，直接用，省下载。"""
    for root, _dirs, files in os.walk("/kaggle/input"):
        for name in files:
            if name.endswith(".safetensors") and os.path.getsize(os.path.join(root, name)) > 1_000_000_000:
                return os.path.join(root, name)
    return None


def ensure_model():
    cached = find_cached_model()
    if cached:
        print(f"using cached model: {cached}", flush=True)
        return cached
    if os.path.exists(MODEL_PATH) and os.path.getsize(MODEL_PATH) > 1_000_000_000:
        return MODEL_PATH
    print("downloading model (~6.9GB) ...", flush=True)
    # aria2 多线程更快，没有就退回 wget
    if subprocess.call(["which", "aria2c"], stdout=subprocess.DEVNULL) == 0:
        subprocess.check_call(["aria2c", "-x", "8", "-s", "8", "-o", os.path.basename(MODEL_PATH),
                               "-d", os.path.dirname(MODEL_PATH), MODEL_URL])
    else:
        subprocess.check_call(["wget", "-q", "-O", MODEL_PATH, MODEL_URL])
    return MODEL_PATH


def main():
    ensure_deps()
    import torch
    from diffusers import EulerAncestralDiscreteScheduler, StableDiffusionXLPipeline

    if not torch.cuda.is_available():
        raise RuntimeError("no GPU available (enable_gpu / machine_shape 没生效?)")
    print("GPU:", torch.cuda.get_device_name(0), flush=True)

    model_path = ensure_model()
    pipe = StableDiffusionXLPipeline.from_single_file(
        model_path, torch_dtype=torch.float16, use_safetensors=True)
    pipe.scheduler = EulerAncestralDiscreteScheduler.from_config(pipe.scheduler.config)
    pipe = pipe.to("cuda")
    pipe.set_progress_bar_config(disable=True)

    prompt = PARAMS["prompt"].strip()
    full_prompt = f"{QUALITY_PREFIX}, {prompt}" if prompt else QUALITY_PREFIX
    negative = PARAMS.get("negative") or NEGATIVE
    seed = int(PARAMS.get("seed") or 0)
    generator = torch.Generator(device="cuda").manual_seed(seed) if seed else None

    print(f"generating {PARAMS['width']}x{PARAMS['height']} steps={PARAMS['steps']} "
          f"cfg={PARAMS['cfg']} seed={seed}", flush=True)
    image = pipe(
        prompt=full_prompt,
        negative_prompt=negative,
        width=int(PARAMS["width"]),
        height=int(PARAMS["height"]),
        num_inference_steps=int(PARAMS["steps"]),
        guidance_scale=float(PARAMS["cfg"]),
        generator=generator,
    ).images[0]

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    image.save(OUTPUT_PATH)
    # 附带参数记录，方便 bot 回显 seed
    with open("/kaggle/working/params.json", "w", encoding="utf-8") as f:
        json.dump({**PARAMS, "full_prompt": full_prompt}, f, ensure_ascii=False)
    print("done:", OUTPUT_PATH, flush=True)


if __name__ == "__main__":
    main()
