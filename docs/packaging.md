# Folio Studio 1.0.0 桌面交付

控制台使用 PySide6 原生 Qt 窗口，支持离线示例与四条合成声线。无需浏览器、本地网页服务或登录。运行模型需要另行准备推理、识别及音频处理环境。压缩包不含模型权重。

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
python -m pip install -r requirements.txt pyinstaller==6.16.0
python -m pip check
python -B -m unittest discover -s tests -v
python -B tools/package.py
```

在 macOS 打包前还需运行 `python -m pip install Pillow==11.3.0` 转换应用图标。无显示器的测试环境设置 `QT_QPA_PLATFORM=offscreen`。构建阶段在 `build` 下创建独立临时目录，已验证的归档与 SHA-256 摘要进入 `dist`。可传 `--build` 和 `--dist` 选择其他目录。检查依赖许可见 `THIRD_PARTY.md` 和二进制包中的 `licenses` 文件夹。

## 交付检查

- PyInstaller 使用 onedir，Qt 运行库和插件独立存放。macOS 额外生成 .app，归档时保留框架链接。
- 输入清单只选择应用代码、两个图标、引擎脚本和两份词典，以及通过文件摘要校验的四套合成声线。手稿、项目、成品和个人偏好均留在用户数据目录。
- 解压后重新比较数据文件摘要，核对声线目录和额外媒体文件，拒绝指向包外的符号链接。随后在新的临时 `FOLIO_HOME` 下设置 `QT_QPA_PLATFORM=offscreen`，运行解压出的桌面程序 `--self-test`。失败时不会发布该次构建。
- 离线检查无法覆盖硬件声卡、系统证书、显卡驱动和整书推理。发布前仍应在目标机器试播一条声音并检查实际输出。
- [GitHub Actions 运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)分别构建 Windows、Linux、Apple Silicon 和 Intel Mac。分支推送、拉取请求和默认的手工构建仅上传构建产物。在 wang1st/FolioStudio 推送版本标签，或在 main 分支手动运行并选择 Publish 后，所有检查和四个平台构建均通过才会发布。版本号从归档文件名提取。
