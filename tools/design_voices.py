"""Synthesize original Mandarin narrators offline. Never takes speaker recordings as input."""
from pathlib import Path
import argparse
import hashlib
import importlib.metadata
import json
import os
import random

# id, display name, gender, description, design instruction, script, seed
DESIGNS = [
    ("yuanshan", "远山", "男", "浑厚沉稳，适合历史与纪实旁白",
     "中年男性，低沉浑厚的男中音，纪录片旁白，标准普通话，语速舒缓，语气沉稳自然，录音棚干声",
     "清晨，山谷里还留着一层薄雾。远处的灯火渐渐熄灭，第一班渡船已经离开码头，向对岸驶去。", 73821),
    ("qinghe", "清禾", "女", "温柔自然，细腻讲述散文与故事",
     "青年女性，嗓音温柔清澈，娓娓道来，标准普通话，语速适中，有声书旁白，录音棚干声",
     "窗边的花开了，阳光落在摊开的书页上。我把刚刚写好的信折了起来，放进淡蓝色的信封里。", 14902),
    ("linxi", "林溪", "男", "清朗利落，适合科普与知识讲解",
     "青年男性，清亮有活力的男声，标准普通话，清晰利落，语速中等偏快，自然讲解科学知识，录音棚干声",
     "我们看到的星光，来自遥远的宇宙。每一颗星星都有自己的故事，有些故事在地球诞生以前就开始了。", 42963),
    ("mowan", "墨晚", "女", "沉静醇厚，适合人物传记与长篇小说",
     "女中音，成熟女性，嗓音中性偏低，语速慢，录音棚，舒缓自然，平静克制，标准普通话，讲述纪实故事",
     "多年以后，我又回到了这个小镇。街角的书店依旧开着，柜台上摆着一只旧时钟，指针还在走动。", 16712),
]


def render(model, design, folder, try_next=0):
    import numpy as np
    import soundfile as sf
    import torch

    slug, name, gender, description, instruction, text, seed = design
    seed += try_next * 104729
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    with torch.inference_mode():
        samples = model.generate(
            text=f"({instruction}){text}", inference_timesteps=10, cfg_value=2.0,
            normalize=False, denoise=False, max_len=len(text) * 8 + 64, retry_badcase=False,
        )
    sr = int(model.tts_model.sample_rate)
    if samples.ndim != 1 or not np.isfinite(samples).all() or max(abs(samples)) < 0.01:
        raise RuntimeError(f"{slug} invalid waveform")
    # Keep the source timing. A single gain prevents PCM clipping.
    samples = samples * (0.82 / np.max(np.abs(samples)))
    directory = folder / slug
    directory.mkdir(exist_ok=False)
    audio = directory / "ref.wav"
    sf.write(str(audio), samples, sr, subtype="PCM_16")
    (directory / "prompt.txt").write_text(text + "\n", encoding="utf-8")
    profile = dict(
        id=slug, name=name, gender=gender, description=description, source="synthetic",
        seed=seed, design=instruction, engine="VoxCPM2", sdk=importlib.metadata.version("voxcpm"),
        sample_rate=sr, seconds=round(len(samples)/sr, 3), sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
    )
    print(slug, profile["seconds"], "s", flush=True)
    (directory / "profile.json").write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", type=Path, required=True, help="Local VoxCPM2 weights folder")
    ap.add_argument("--output", type=Path, required=True, help="Empty directory for review candidates")
    ap.add_argument("--ids", nargs="+", choices=[r[0] for r in DESIGNS])
    ap.add_argument("--try-next", type=int, default=0)
    args = ap.parse_args()
    if not (args.model / "model.safetensors").is_file():
        ap.error("Local model.safetensors required")
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    import torch
    from voxcpm import VoxCPM
    from voxcpm.model import voxcpm2

    if not torch.cuda.is_available():
        ap.error("Reference rendering requires CUDA")
    # Set the inference dtype on this process only. Do not edit the model config.
    voxcpm2.pick_runtime_dtype = lambda device, dtype: "float16"
    torch.backends.cudnn.benchmark = True
    model = VoxCPM.from_pretrained(str(args.model.resolve()), load_denoiser=False,
                                   local_files_only=True, optimize=False, device="cuda")
    for design in DESIGNS:
        if not args.ids or design[0] in args.ids:
            render(model, design, args.output, args.try_next)


if __name__ == "__main__":
    main()
