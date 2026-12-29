# Folio 生产引擎

桌面程序和命令行共用这套引擎。从本目录运行以下命令。使用独立、可写的项目目录保存底本、参考 WAV、模型路径、读音词典和产物，避免将项目目录放进源码、安装包或公开仓库。只导入自己有权使用的参考音频和文本。项目配置可指定解释器、处理程序与本地路径，请只使用可信的配置。

## 安装

建议使用 Python 3.11 或 3.12 的独立环境。先按目标设备安装匹配的 PyTorch 和 torchaudio，再安装 `python -m pip install -r requirements.txt`。完整生产还需要以下本机资源。

- 安装带有 `libmp3lame`、`loudnorm`、`atempo` 和 `afftdn` 的 FFmpeg，加入 PATH，或设置环境变量 `FFMPEG_BINARY` 为可执行文件的绝对路径。
- 准备包含配置、分词器和权重的本地 VoxCPM2 目录。用 `engine.model` 指定，也可设置 `VOXCPM_MODEL`。合成只加载本地模型。
- 准备 faster-whisper 可读取的 CTranslate2 模型目录，或预先填充 `HF_HOME` 下的缓存。质检子进程默认使用 `HF_HUB_OFFLINE=1`。首次启动不会自动下载语音模型。可单独指定安装有 faster-whisper、ctranslate2、soxr、pypinyin、numpy 和 soundfile 的 `qa_python`。
- 可选封面生成需要中文字体。自动检测系统常用字体，也可设置 `FOLIO_CJK_FONT` 指向本机 TTF、OTF 或 TTC。

仅运行分段、校音、拼装、标签、封面、状态和基础回归测试时，安装 `python -m pip install -r requirements-base.txt` 即可。测试命令为 `python -B -X utf8 -m unittest discover -s tests -v`。测试使用临时目录、合成波形和模型替身，无需显卡或模型。有 FFmpeg 时会实际执行双遍响度处理、编码、写标签、解码与中断恢复。

## 项目和命令

以下示例的项目放在引擎之外。将两篇 UTF-8 文本分别命名为 `text/01_开篇.txt`、`text/02_尾声.txt`。首行可用 `# 标题` 覆盖文件名标题，空行分段。文件名按字典序排列，序号请补零。项目根目录的 `book.json` 示例为

```json
{
  "slug": "demo",
  "title": "制作示例",
  "narrator": "旁白",
  "voice": {"ref": "voice.wav", "prompt_text": "voice.txt"},
  "engine": {"model": "models/VoxCPM2", "device": "auto", "steps": 10, "cfg": 2.0, "seed": "chunk"},
  "qa": {"model": "models/whisper", "device": "auto", "compute_type": "auto"},
  "assembly": {"profile": "warm", "tempo": 0.82},
  "f0fix": {"enabled": true, "tol": 0.08, "takes": 6, "min_dur": 4}
}
```

`voice.txt` 为参考音频的逐字转写，省略 `prompt_text` 可仅用参考音频。合成支持 `auto`、`cuda`、`mps`、`cpu`，CPU 和 MPS 使用 FP32。CUDA 下 `engine.dtype` 默认为 `float16`。质检支持 `auto`、`cuda`、`cpu`，自动精度默认在 CUDA 使用 FP16，在 CPU 使用 INT8。设备选项要求本机依赖、驱动和硬件支持。

`--book` 可用绝对路径。默认的 `text_dir`、`build`、`out`、`dest`、`cover` 为项目下的 `text`、`build`、`out`、`audio`、`cover.jpg`。这些路径与模型、参考声线和自定义词典路径相对项目配置文件解析，也可指定绝对路径。顶层 `ffmpeg`、`hf_home` 路径优先于环境变量。解释器 `python`、`qa_python` 建议指定绝对路径，默认沿用当前解释器。

```sh
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json build
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json pron
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json cover
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json all
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json status
```

先运行 `build`。底本、标题、声线或分段参数有变动时请重新分段。`pron` 输出校音报告。`cover` 可选，已有封面时直接使用。`all` 从分段结果开始，依次合成、按配置执行基频检查与重录、ASR 复核、拼装及写标签。例示的 `warm` 预设启用降噪、均衡、48 kHz 单声道和 320 kbps MP3。双遍响度目标为 −18 LUFS、真峰值上限目标为 −1.5 dBTP。指定发布渠道有单独要求时，请对成品另做测量和听审。

## 按片段恢复和复核

```sh
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json synth --ids 02_000_00000 --redo
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json qa --ids 02_000_00000 --redo
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json f0fix --chapters 2 --dry-run
python -B -X utf8 -m pipeline.cli --book ../../demo/book.json all --chapters 2
```

- `--ids` 用逗号分隔片段编号，仅供 `synth` 与 `qa` 使用。`synth --redo` 绕过命中缓存的片段，使用新种子生成，成功后替换 WAV。失败时保留原 WAV。`qa --redo` 强制重听选中片段。单独重录后需运行目标章节的 `all`，更新质检、MP3 和标签。
- `out/manifest.jsonl` 记录片段、文本和合成参数。`out/pron_audit.json` 列出规则命中、高风险未覆盖及建议试听点。`out/f0fix.json` 仅在执行基频检查后产生。`out/qa_flagged.jsonl` 记录缺失、过短或转写不匹配的片段。`out/tags.jsonl` 用于中断后补写标签。同一项目只允许一个写入进程。
- 默认按原文分段，数字、括号和外文原样保留。只对送给合成器的文本应用读音规则。`voice.pron`、`voice.pron_extra` 默认使用引擎目录的 `pron_xy.json`、`pron_voxcpm_extra.json`，相对路径也从引擎目录解析。`voice.overrides` 可指定项目专用词典，例如 `{"rules":[{"from":"银行","pinyin":"yin2 hang2"}]}`。长词优先，同长度项目规则优先。单处指定可写 `行{hang2}`。已经逐字替换成拼音的底本可设置 `voice.pron_input` 为 `encoded`，禁用自动替换。
- `all` 的默认合成重试轮数为 3。质检发现问题时最多进行两轮定点补录后复查。未通过会返回非零状态。退出码 2 常表示质量或完整性未达标。保留日志并解决问题后重跑即可。`--no-qa` 跳过 ASR，仅建议调试使用。`assemble` 和 `tag` 是独立维护命令，不含自动质检。
- 规则命中只证明给模型提供了读音提示。基频、ASR 文本相似度和覆盖率都无法证明多音字实际发音正确。请重点听审报告中的高风险词、专名、数字及重录片段。
