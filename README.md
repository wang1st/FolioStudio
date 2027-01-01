![Folio Studio · 把电子书变成有声书](docs/folio-studio.jpg)

**原文朗读 · 多音字校准 · 逐段重录**

把 EPUB、文本 PDF 或自己的书稿拖进来，选好声音，按章导出 MP3。合成和质检都在本机完成，无需上传书稿。

[**下载桌面版**](https://github.com/wang1st/FolioStudio/releases/latest) · [**试听**](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/yuanshan.mp3) · [**使用指南**](docs/guide.md)

## 同一段话，四种声音

> 小时候，我以为那盏灯是给晚归的人留的。长大以后才知道，它也在为离开的人指明方向。

听听[四种合成声线](docs/voices.md)怎么读《潮汐来信》。点下方波形打开 MP3，部分设备会先下载。

[![远山 · 沉稳男声，试听 MP3](docs/listen/yuanshan.png)](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/yuanshan.mp3)
[![清禾 · 温柔女声，试听 MP3](docs/listen/qinghe.png)](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/qinghe.mp3)
[![墨晚 · 舒缓女声，试听 MP3](docs/listen/mowan.png)](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/mowan.mp3)
[![林溪 · 清朗男声，试听 MP3](docs/listen/linxi.png)](https://raw.githubusercontent.com/wang1st/FolioStudio/main/docs/listen/linxi.mp3)

## 同一个“长”，两种读法

![长大以后，我穿上了父亲的长大衣。第一个“长”读 zhǎng，第二个读 cháng。](docs/pronunciation.png)

Folio Studio 会优先匹配“长大衣”，把它和“长大”区分开。遇到有特殊读法的人名或地名，选中词组就能为整本书指定读音，原文一个字也不用改。

## 一整本书，分段把关

**先试一章。** 导入 EPUB 时，勾选想听的章节，预览正文。选好声线、调好语速，听过第一章再决定全书的节奏。

**只重录不满意的段落。** 质检会把录音转回文字，标出值得复听的片段。点开就能对照原文，重录后自动复查并重新拼好这一章。

![Folio Studio 桌面工作区，左侧选章，中间核对原文和读音，右侧调整声音和语速](docs/workspace.png)

**后台制作全书。** 启动后关掉窗口也能继续，暂停后可从断点恢复。通过质检后，每章导出一个 48 kHz、320 kbps 的 MP3 文件。

## 下载 Folio Studio

[Windows x64](https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-windows-x86_64.zip)　·　[Linux x64](https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-linux-x86_64.tar.gz)

[Mac · Apple 芯片](https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-macos-arm64.tar.gz)　·　[Mac · Intel](https://github.com/wang1st/FolioStudio/releases/download/v1.2.0/FolioStudio-1.2.0-macos-x86_64.tar.gz)

无需注册。打开就能试听内置声线、校对读音。首次制作时会自动查找已有组件，只在你确认后下载缺少的部分。两个模型完整下载约 8.05 GB，工具和制作空间另计。

桌面版尚未签名或公证。下载后请核对 SHA-256，再完整解压。

[v1.2.0 校验文件](https://github.com/wang1st/FolioStudio/releases/tag/v1.2.0) · [安装指南](docs/packaging.md#使用发布包)

---

[声线说明](docs/voices.md) · [源码运行](docs/guide.md#从源码运行) · [组件声明](THIRD_PARTY.md)
