# 原创合成旁白

四个显示名称代表软件中的声音预设。每条参考音频都使用 [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2) 的 Voice Design 模式和原创中文短句在本机生成。生成时只提供声音描述和台词，没有传入参考录音、真人名字、声纹或历史有声书成品。四条都可直接试听，续读时使用各自的合成参考音频和同目录的准确转写。

## 首页试听

[远山](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/yuanshan.mp3) · [清禾](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/qinghe.mp3) · [墨晚](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/mowan.mp3) · [林溪](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/linxi.mp3)

四段成品朗读同一段内置示例《潮汐来信》。原文取自第一章第二段，制作时采用 0.90 倍速、温暖音色预设，按 48 kHz、320 kbps 导出单声道 MP3。每段均通过引擎质检，转写与原文的 36 个汉字逐字一致。此结果只适用于这四个短片段。

林溪的原始参考音语速较快，直接续读本段多次触发时长报警。制作本次样片时，仅将它的临时参考音用 FFmpeg 的 `atempo=0.72` 放慢，再按相同流程合成。客户端内置的参考音和质检阈值保持原样。在客户端直接制作时，节奏可能与此样片不同。

## 内置参考音

| 声线 | 建议用途 | 候选种子 | 时长 | 中位基频 | 首尾静音 | 最长句间静音 |
|---|---|---:|---:|---:|---:|---:|
| 远山 · 男 | 历史与纪实，沉稳浑厚 | 73821 | 9.28 秒 | 102.08 Hz | 320 / 360 毫秒 | 670 毫秒 |
| 清禾 · 女 | 散文与故事，温柔清澈 | 14902 | 8.96 秒 | 260.21 Hz | 280 / 310 毫秒 | 860 毫秒 |
| 林溪 · 男 | 知识讲解，语速较快 | 42963 | 7.04 秒 | 141.88 Hz | 40 / 260 毫秒 | 230 毫秒 |
| 墨晚 · 女 | 传记与小说，节奏舒缓 | 16712 | 11.04 秒 | 191.04 Hz | 40 / 250 毫秒 | 830 毫秒 |

## 验证记录

- 参考音频为 48 kHz、单声道、PCM 16 位 WAV。保留原语速和自然气口，只做统一峰值增益。四条峰值均为 −1.72 dBFS，削波采样数均为 0。静音按 10 毫秒帧、−45 dBFS 的均方电平计算。基频由 16 kHz 重采样后的 pYIN 估算，范围 60 到 400 Hz。
- 对四条参考音频进行了 AI 听辨与本机 faster-whisper large-v3 识别，去掉标点后所有汉字均与台词一致。
- 每条声线另做一次延续模式测试，种子 75308。测试句为“风从河面吹过，桥边的柳树轻轻摇动。”四份转写同样逐字一致。远山、清禾、林溪、墨晚的测试句中位基频依次为 117.26、263.24、184.00、194.94 Hz。林溪在这句中的基频较参考值高约 30%，长书应检查跨段变化。单句结果不能保证整本书的音色稳定性和多音字正确率。
- 此包不含模型权重、声学模型缓存和个人录音。声音由通用模型采样，无法保证与任何现存声音完全不相似。请按计划使用的模型条款和发布场景评估适用性。

## 文件和复验

`folio/voices/<id>/profile.json` 包含生成指令、种子、声学指标和 WAV 文件的 SHA-256。台词见 `prompt.txt`，原始参考音频见 `ref.wav`。实际测试环境使用 VoxCPM SDK 2.0.3、PyTorch 2.6.0、CUDA 12.4、FP16、10 步、CFG 2.0。生成和识别分别需要本机推理环境，日常试听无需重新生成。

在源码根目录执行。参数中的模型路径应改为本机预先准备的权重目录。生成脚本仅接受文本设计与本地模型，写到尚未包含同名声线的候选目录，避免覆盖已验收文件。即使种子相同，硬件与推理环境变化也可能影响样本。

```sh
python tools/design_voices.py --model /path/to/VoxCPM2 --output /path/to/candidates
python tools/verify_voices.py folio/voices --whisper /path/to/faster-whisper-large-v3
```

复验脚本需要 NumPy、librosa、soundfile、soxr。省略 `--whisper` 时只输出声学指标。提供该参数时需额外安装 faster-whisper 及可用的 CUDA 运行环境。转写只用于检查内容完整性。
