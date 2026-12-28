# 宜小智 Windows 桌面版

[下载 1.1.0 安装包](https://github.com/zhaosenlin12-creator/yxz-3d/releases/tag/desktop-v1.1.0)后，在 Windows x64 电脑上安装即可。使用者无需下载源码或安装开发环境。

## 首次配置

点右上角「老师设置」保存服务密钥并选择模型。启用多家服务后，可再确认一次对话模型。云端功能依赖网络和可用额度。

| 功能 | 本版验证过的选择 |
| --- | --- |
| 对话 | DeepSeek，deepseek-chat |
| 图片识别与参考图编辑 | 在识图设置中选择支持图片的模型，参考图编辑可使用 MiniMax |
| 生图 | 映刻，gpt-image-2。多把密钥用英文逗号分隔 |
| 完整 3D 建模 | Tripo3D |
| 语音 | 本地 Whisper 听写，Edge 在线朗读，备用朗读需要系统中文语音 |

桌面程序使用 %LOCALAPPDATA%\YXZ\data 保存作品和本机配置。Windows 上默认使用 DPAPI 保护密钥。换电脑后请重新配置。不要上传密钥、用户数据、环境文件或含有真实凭据的前端种子文件。

## 从源码打包

在 Windows x64 上使用 PowerShell 7。准备 Node.js、npm、项目指定版本的 pnpm 和 Python 3.12。Python 环境需包含后端依赖、PyInstaller 和 pywin32。构建脚本默认使用 cartoon-print-studio\ai\forge-webui\venv，可通过 -Python 指定其他解释器。

在仓库根目录运行以下命令。首次获取语音模型需要联网。已备齐两套模型时可以跳过该步骤。

```powershell
pnpm --dir airi install --frozen-lockfile
npm --prefix desktop ci
pwsh -NoProfile -File ./fetch-models.ps1 -Only asr
pwsh -NoProfile -File ./desktop/build-web.ps1
pwsh -NoProfile -File ./desktop/build-backend.ps1
npm --prefix desktop run dist
pwsh -NoProfile -File ./desktop/verify-delivery.ps1 -InstallDir "$PWD/desktop/release/win-unpacked"
```

构建发布版时使用 build-web.ps1，它会隔离本地环境、移除真实配置种子并扫描构建结果。安装程序输出到 desktop/release/Yixiaozhi-Setup-1.1.0.exe。语音模型、构建缓存和安装包不进入 Git 源码历史。应用图标由仓库提供，写入图标和版本所需的 rcedit 随 npm 依赖安装。

## 验证范围

本版在 Windows 上验证了独立桌面进程、空白配置启动、语音转写、图片与拍照流程、本地浮雕、作品重开和模型导出。语音与相机测试使用模拟输入设备。云端链路另用真实服务验证，包括实际生成并处理一个 Tripo 彩色模型。自行打印或激光加工前，仍需单独检查设备、参数和成品。
