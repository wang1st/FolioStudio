<h1 align="center">
  <img src="docs/cover.svg" width="100%" alt="Folio Studio · 中文有声书桌面制作台">
</h1>

<p align="center"><strong>保留原文，在本机校准读音、逐段复听，按章导出 MP3。</strong></p>

<p align="center">
  <a href="https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-windows-x86_64.zip"><strong>Windows x64</strong></a>　·　
  <a href="https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-macos-arm64.tar.gz"><strong>macOS Apple Silicon</strong></a>　·　
  <a href="https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-macos-x86_64.tar.gz"><strong>macOS Intel</strong></a>　·　
  <a href="https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-linux-x86_64.tar.gz"><strong>Linux x64</strong></a>
</p>

<p align="center">
  <a href="https://github.com/wang1st/FolioStudio/releases/tag/v1.2.0">v1.2.0 发布说明与校验文件</a>　 / 　
  <a href="docs/packaging.md">安装指南</a>　 / 　
  <a href="#四种声音">听听声线</a>　 / 　
  <a href="#从一章到全书">制作流程</a>
</p>

![《潮汐来信》的工作区，左侧是章节，中间标出原文读音，右侧调整声线与语速，底部可试听](docs/workspace.png)

## 打开第一本书

**完整解压**下载包，保留同目录下的工具与资源。Windows 打开 `FolioStudio.exe`，macOS 打开 `FolioStudio.app`，Linux 运行 `FolioStudio`。应用尚未签名或公证，下载后请先[核对 SHA-256](docs/packaging.md#使用发布包)。

打开内置的《潮汐来信》，在第一章找到这句话。

> 小时候，我以为那盏灯是给晚归的人留的。长大以后才知道，它也在为离开的人指明方向。

点一下编辑区下方的 **长大**，就能查看或指定这本书里的读音。要听到区别，可以把“长大衣”也放进试读稿。

| 原文里的词 | 应当怎么读 | 输入本书词典 |
| :--- | :--- | :--- |
| **长大**以后 | zhǎng dà | `zhang3 da4` |
| 一件**长大衣** | cháng dà yī | `chang2 da4 yi1` |

程序优先匹配较长的词组，长度相同时优先采用本书词典。选中原文后右键即可添加读音。进入 **多音字** 查看朗读副本，再点 **运行全书读音审计**。注音只影响朗读副本，原稿保持不变。

<details>
<summary>查看实际送入合成引擎的拼音标注</summary>

![多音字页的本书词典和朗读副本，标出了“长大”和“重新”的拼音](docs/readings.png)

</details>

## 四种声音

四条参考音都由 VoxCPM2 根据文字描述合成。点击波形下载 WAV，也可以在客户端的 **声线库** 里直接试听。试听和读音审计都无需下载模型。

| 声线 | 适合的书稿 | 下载试听 |
| :--- | :--- | :--- |
| **远山** · 男声 | 浑厚沉稳，历史与纪实 | [![远山，9.28 秒，WAV](docs/yuanshan.svg)](https://raw.githubusercontent.com/wang1st/FolioStudio/v1.2.0/folio/voices/yuanshan/ref.wav) |
| **林溪** · 男声 | 清朗利落，科普与知识讲解 | [![林溪，7.04 秒，WAV](docs/linxi.svg)](https://raw.githubusercontent.com/wang1st/FolioStudio/v1.2.0/folio/voices/linxi/ref.wav) |
| **墨晚** · 女声 | 沉静舒缓，人物传记与长篇小说 | [![墨晚，11.04 秒，WAV](docs/mowan.svg)](https://raw.githubusercontent.com/wang1st/FolioStudio/v1.2.0/folio/voices/mowan/ref.wav) |
| **清禾** · 女声 | 温柔细腻，散文与故事 | [![清禾，8.96 秒，WAV](docs/qinghe.svg)](https://raw.githubusercontent.com/wang1st/FolioStudio/v1.2.0/folio/voices/qinghe/ref.wav) |

<details>
<summary>查看声线库与试听建议</summary>

![声线库，显示四条合成声线的音高、说明和试听入口](docs/voices.png)

选声线时，建议用书里一段对话和一段叙述连续试读，留意相邻片段的音色是否一致。林溪在一次续读测试中出现较大的音高变化，长篇制作前尤其值得试听。[查看声线来源、生成参数和实测记录](docs/voices.md)

</details>

## 从一章到全书

### 01　导入书稿

拖入 EPUB、TXT、Markdown、DOCX、文本 PDF 或分章文本文件夹。EPUB 可以先预览和勾选章节，核对作者、目录、图注和正文。扫描件需要先做 OCR。

应用在项目副本里保存编辑，按正文分段朗读，不把书面语改写成口语。章节标题用于目录和标签。启用历史读法时，纪年等只在朗读副本中展开。

### 02　先做一章

选好声线和语速，点 **开始制作 → 制作本章**。应用会自动查找本机已有的合成、识别和编码工具。缺少组件时，点 **安装缺失组件** 查看来源和大小，确认后即可在后台准备。

> 首次完整下载两个模型约需 **8.05 GB**，运行工具和制作空间另计。已有模型可在 **高级设置** 中指定。[环境准备与故障处理](docs/packaging.md#初次使用)

### 03　复听有疑问的片段

在 **质检记录** 中按异常或低相似度筛选，逐段对照原文和转写，试听或重录。交付前重点复听人名、地名、数字、否定词、多音字和章节首尾。即使转写正确，实际读音也可能有误。

<details>
<summary>转写用错了汉字，但听起来读对了，怎么办？</summary>

仅有相似度报警的等长短句，完整试听并确认逐字同音同调后，可登记复听并重新质检。登记只对当前录音生效，缺漏和时长报警仍需处理。

</details>

### 04　后台制作与导出

选择 **后台制作全书 / 断点续跑**，关闭窗口后任务会继续。再次打开同一工作区即可查看进度。关机前先暂停，之后可按原版本续跑。只改了本书读音时，后台制作会尝试[复用已经验收且仍然匹配的片段](docs/packaging.md#校音与续跑)。

点击 **导出**，通过质检的章节会复制到新的时间戳子目录。默认每章一个 **48 kHz · 320 kbps MP3** 文件。

## 工作区与开发

<details>
<summary><strong>快捷键</strong>　导入、播放与制作</summary>

| 操作 | Windows / Linux | macOS |
| :--- | :--- | :--- |
| 导入 / 保存 | `Ctrl+O` / `Ctrl+S` | `⌘O` / `⌘S` |
| 制作本章 | `Ctrl+Enter` | `⌘Return` |
| 播放或暂停 | `Ctrl+空格` | `⌘空格` |
| 切换制作、书库、声线、任务 | `Ctrl+1` 至 `Ctrl+4` | `⌘1` 至 `⌘4` |

</details>

<details>
<summary><strong>本机数据</strong>　存放位置、备份与迁移</summary>

默认使用系统为 FolioStudio 分配的应用数据目录。启动时优先采用环境变量 `FOLIO_HOME`，其次查找 Windows 或 Linux 可执行文件旁的 `FolioData` 目录。默认数据目录下的 `workspace.txt` 也可以指向已有工作区的绝对路径。

备份前暂停任务并关闭应用，复制整个数据目录。书稿、词典、日志和成品都在其中。更换书稿、语速、声线或模型设置会生成独立版本。外部模型和参考录音按路径引用，迁移时需要单独保留并重新确认。

请只使用有权处理的书稿和声线，只打开可信的工作区。分享应用时请使用[公开发布包](https://github.com/wang1st/FolioStudio/releases/latest)，不要打包自己的数据目录、录音、模型或缓存。

</details>

<details>
<summary><strong>从源码运行</strong>　开发、测试与提交</summary>

使用 Python 3.12，在仓库根目录的独立虚拟环境中运行。

```sh
python -m pip install -r requirements.txt
python main.py
```

```sh
python -B main.py --self-test
python -B -m unittest discover -s tests -v
```

桌面界面位于 `folio/`，合成、质检与命令行工具位于 `engine/`。自检在临时工作区验证窗口、声线波形、分段与校音。[引擎测试与命令行](engine/README.md) · [桌面包构建与验证](docs/packaging.md#本机构建)

**每次提交都要同步更新根目录的 `README.md`**，说明本次改动对使用、开发或验证方式的影响。新克隆的仓库可运行 `git config --local core.hooksPath .githooks` 启用本地检查。GitHub 会逐条检查分支推送和拉取请求中的新增提交。

</details>

---

[第三方组件声明](THIRD_PARTY.md)　·　源码与声音资源公开展示，未另行授予通用开源许可证。
