# Folio Studio 1.2.0 桌面交付

控制台使用 PySide6 原生 Qt 窗口，支持离线示例与四条合成声线。无需浏览器、本地网页服务或登录。桌面包内置安装工具，压缩包不含模型权重。

## 初次使用

- 打开应用即可导入、编辑、分段和校音。程序在后台检查本机常见安装位置、工作区、环境变量和模型缓存，仅补齐缺项。检测期间不联网，不执行候选程序，不导入其他工作区的书稿或声线。
- 顶部“环境已识别”表示发现所需文件。首次点击“开始制作”时，客户端会运行本机依赖检查和短音调 MP3 编码测试。通过后直接继续原操作。检查结果在本次启动期间复用。模型加载和实际推理仍以本次制作结果为准。
- “准备环境”显示缺少的项目。先使用找到的替代路径，或点击“安装缺失组件”。确认后仅下载缺失的部分。工具及模型放在当前数据目录下的 `runtime` 里，合成、质检、转码可以分别使用不同位置的现成工具。程序按需使用 uv、独立 Python 3.12 或本机兼容的 Python、PyPI 和 PyTorch 包。显卡驱动由系统管理。
- 首次完整下载 [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2/tree/7936080b41163874f38610f46f438e2c0757f9fd) 和 [Whisper large-v3](https://huggingface.co/Systran/faster-whisper-large-v3/tree/edaa852ec7e145841d8ffdb056a99866b5f0a478) 约需 8.05 GB，工具、缓存和制作空间另计。模型按固定版本逐个文件核验 SHA-256。点击“后台继续”后可以编辑书稿，重新打开本机设置可查看进度或停止。退出应用会中止安装，下次重试可续传模型。
- 断网或有自备环境时，在“高级设置”选择可信的程序和模型目录，再保存。也可在启动前指定 `FOLIO_PYTHON`、`FOLIO_QA_PYTHON`、`FFMPEG_BINARY`、`VOXCPM_MODEL`、`HF_HOME` 或 `FOLIO_ASR_MODEL` 的绝对路径。手动配置的失效路径会保留，用户确认后才切换。程序安装失败可检查数据目录的 `runtime/install.log`。

## 校音与续跑

读音页的“建议抽听”列出当前模型没有独立词元且尚未标音的汉字。可选字定位原文，选择完整词组后设置读音。质检页支持在本章中搜索原文或转写，找到对应录音。提示不计为错误。

只改本书读音后再次后台制作全书，程序会在同项目中匹配此前的版本。只有原稿、声线、语速与模型设置等仍匹配，且录音、拼音副本与质检记录通过校验时才会复用。新版重新核对音高、组装、解码和验收。旧版本保留，因此需要额外的磁盘空间。普通断点续跑仍优先使用当前版本。单章制作没有这一步跨版复用。

## 使用发布包

选择与机器架构匹配的文件，下载同名的 `.sha256` 校验文件，先对比完整性再解压。保留整个 FolioStudio 文件夹。独立复制启动程序会丢失 Qt 运行库、声线和生产脚本。

| 平台 | 产物后缀 | 启动位置 |
|---|---|---|
| Windows x64 | windows-x86_64.zip | FolioStudio/FolioStudio.exe |
| macOS Apple Silicon | macos-arm64.tar.gz | FolioStudio/FolioStudio.app |
| macOS Intel | macos-x86_64.tar.gz | FolioStudio/FolioStudio.app |
| Linux x64 | linux-x86_64.tar.gz | FolioStudio/FolioStudio |

Windows 用 PowerShell 的 `Get-FileHash 文件名 -Algorithm SHA256`，macOS 用 `shasum -a 256 -c 文件名.sha256`，Linux 用 `sha256sum -c 文件名.sha256`。macOS 和 Linux 用系统 tar 解包以保留框架符号链接和执行权限。Linux 目标基线为 Ubuntu 22.04 x64，图形、音频、中文字体等系统要求见工作流中的安装步骤。若系统限制未知来源应用，请先核实项目来源和摘要，并按组织的签名政策操作。

发布工作流没有配置开发者证书、Windows Authenticode 或 Apple 安全公证。操作系统可能提示或限制启动。系统兼容以实际通过并已发布的构建为准。

## 本机构建

在对应目标操作系统上使用干净的 64 位 CPython 3.12 虚拟环境。使用桌面依赖和打包器，避免混入模型运行环境。以下命令从仓库根目录执行。

```sh
python -m pip install -r requirements.txt pyinstaller==6.16.0 uv==0.9.18
python -m pip check
python -B -m unittest discover -s tests -v
python -B tools/package.py
```

在 macOS 打包前还需运行 `python -m pip install Pillow==11.3.0` 转换应用图标。无显示器的测试环境设置 `QT_QPA_PLATFORM=offscreen`。构建阶段在 `build` 下创建独立临时目录，已验证的归档与 SHA-256 摘要进入 `dist`。可传 `--build` 和 `--dist` 选择其他目录。检查依赖许可见 `THIRD_PARTY.md` 和二进制包中的 `licenses` 文件夹。

## 交付检查

- PyInstaller 使用 onedir，Qt 运行库和插件独立存放。macOS 额外生成 .app，归档时保留框架链接。
- 输入清单包含应用代码、两个图标、引擎脚本及依赖清单、两份词典、uv 和许可文件，以及通过文件摘要校验的四套合成声线。手稿、项目、成品和个人偏好均留在用户数据目录。
- 解压后重新比较数据文件摘要，核对声线目录和额外媒体文件，拒绝指向包外的符号链接。随后在新的临时 `FOLIO_HOME` 下设置 `QT_QPA_PLATFORM=offscreen`，运行解压出的桌面程序 `--self-test`。失败时不会发布该次构建。
- 离线检查无法覆盖硬件声卡、系统证书、显卡驱动和整书推理。发布前仍应在目标机器试播一条声音并检查实际输出。
- [GitHub Actions 运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)分别构建 Windows、Linux、Apple Silicon 和 Intel Mac。分支推送、拉取请求和默认的手工构建仅上传构建产物。在 wang1st/FolioStudio 推送版本标签，或在 main 分支手动运行并选择 Publish 后，所有检查和四个平台构建均通过才会发布。版本号从归档文件名提取。
