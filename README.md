# LazyTV-Config 📺

**LazyTV-Config** 是一款专为安卓电视（Android TV/Box）设计的轻量级远程配置助手。它通过 ADB 协议，让用户能够直接从电脑端向电视输入复杂的长 URL、配置参数或文本。

---

## ✨ 核心特性

* **无线配置**：支持自定义 IP 与端口（默认 5555）。
* **一键注入**：文本直接发送至电视当前焦点输入框。
* **辅助工具**：内置退格、回车等快捷按键。

---

## 🛠️ 完整环境搭建指令 (GitHub Codespaces / Linux)

> 本项目可以在 **GitHub Codespaces (Linux)** 中完成打包，生成 **Windows 可执行文件（.exe）**。  
> 下面流程使用 Wine + Windows Embedded Python + PyInstaller。

如果你在 GitHub Codespaces 中重新开始，请依次执行以下命令完成环境初始化：

### 1. 基础依赖与 Wine 安装

```bash
# 安装 Linux 原生 ADB 与 Wine
sudo apt-get update
sudo apt-get install -y adb wine unzip wget
```

### 2. 构建虚拟 Windows Python 环境

```bash
# 下载并解压嵌入式 Python (Windows x64)
wget https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip
unzip python-3.10.11-embed-amd64.zip -d win_env

# 开启 pip 库支持 (修改 .pth 文件)
sed -i 's/#import site/import site/' win_env/python310._pth

# 安装 pip
wget https://bootstrap.pypa.io/get-pip.py
wine win_env/python.exe get-pip.py

# 安装打包依赖
wine win_env/python.exe -m pip install flask pywebview pyinstaller
```

### 3. 准备 Windows 版 ADB 组件 (核心驱动)

```bash
# 下载 Windows 平台工具包
wget https://dl.google.com/android/repository/platform-tools-latest-windows.zip
unzip platform-tools-latest-windows.zip

# 将关键文件提取到项目根目录，以便打包进 EXE
cp platform-tools/adb.exe .
cp platform-tools/AdbWinApi.dll .
cp platform-tools/AdbWinUsbApi.dll .
```

### 4. 安装项目运行依赖

```bash
# 在 Linux 环境安装 (用于本地预览/调试，如果你需要在 Codespaces 里跑 Web 方式)
pip install flask pywebview

# 在 Wine 虚拟 Windows 环境安装 (用于打包 .exe)
wine win_env/python.exe -m pip install flask pywebview pyinstaller
```

---

## 📦 打包指令 (Build Instructions)

当 `app.py` 编写完成且上述组件就绪后，执行以下命令生成单文件 EXE：

```bash
# 1. 清理缓存
rm -rf build dist *.spec

# 2. 执行打包（注意：这里是在 Linux 里通过 Wine 运行 Windows PyInstaller）
# PyInstaller 的 --add-data 分隔符在 Windows 侧通常使用 ';'
wine win_env/python.exe -m PyInstaller --onefile --noconsole \
  --add-data "adb.exe;." \
  --add-data "AdbWinApi.dll;." \
  --add-data "AdbWinUsbApi.dll;." \
  --name "LazyTV-Config" app.py
```

*打包完成后，请在 `dist/` 目录下下载 `LazyTV-Config.exe`。*

---

## 📖 使用指南

1. **准备电视**：在电视“开发者选项”中开启“网络调试 / USB 调试”（不同系统命名可能不同）。
2. **连接设备**：在软件中输入电视 IP（如 `192.168.1.10`），点击“连接电视”（会自动补 `:5555`）。
3. **输入内容**：确保电视焦点在输入框，点击“一键发送”即可。

---

## ⚠️ 已知问题

- **中文 / Emoji / 部分特殊字符**：在不同电视 / 输入法上兼容性不一致，可能无法输入或出现乱码。

- **可能丢字符**：发送超长 URL、电视性能较弱或输入法差异较大时，可能出现丢字符或少字母现象。  
  当前已做的缓解措施包括：
  - 分块发送文本
  - URL 前缀慢速发送
  - 发送前热身与短延时处理  
  但不同设备实现差异较大，无法保证 100% 不丢字符。

- **特殊符号差异**：例如 `& ? # = % + 空格` 等符号在不同电视或输入法下表现可能不同。

- **Android 11+ 无线调试**：部分设备可能需要先完成 `adb pair` 配对后才能 `adb connect`（本项目未内置配对流程）。

---

MIT License | Created for LazyTV Users

---