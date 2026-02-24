# LazyTV-Config 📺

**LazyTV-Config** 是一款专为安卓电视（Android TV/Box）设计的轻量级远程配置助手。它通过 ADB 协议，让用户能够直接从电脑端向电视输入复杂的长 URL、配置参数或文本。

---

## ✨ 核心特性

* **无线配置**：支持自定义 IP 与端口（默认 5555）。
* **一键注入**：文本直接发送至电视当前焦点输入框。
* **智能同步**：自动记忆 IP 历史，启动时自动获取本地剪贴板。
* **辅助工具**：内置退格、回车、清空等快捷按键。

---

## 🛠️ 完整环境搭建指令 (Codespaces / Linux)

如果你在 GitHub Codespaces 中重新开始，请依次执行以下命令完成环境初始化：

### 1. 基础依赖与 Wine 安装

```bash

# 安装 Linux 原生 ADB 与 Wine 9.0
sudo apt-get update
sudo apt-get install adb wine -y

```

### 2. 构建虚拟 Windows Python 环境

```bash
# 下载并解压嵌入式 Python (Windows x64)
wget [https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip](https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip)
unzip python-3.10.11-embed-amd64.zip -d win_env

# 开启 pip 库支持 (修改 .pth 文件)
sed -i 's/#import site/import site/' win_env/python310._pth

# 安装 pip
wget [https://bootstrap.pypa.io/get-pip.py](https://bootstrap.pypa.io/get-pip.py)
wine win_env/python.exe get-pip.py
wine win_env/python.exe -m pip install flask pywebview pyinstaller
```

### 3. 准备 Windows 版 ADB 组件 (核心驱动)

```bash
# 下载 Windows 平台工具包
wget [https://dl.google.com/android/repository/platform-tools-latest-windows.zip](https://dl.google.com/android/repository/platform-tools-latest-windows.zip)
unzip platform-tools-latest-windows.zip

# 将关键文件提取到项目根目录，以便打包进 EXE
cp platform-tools/adb.exe .
cp platform-tools/AdbWinApi.dll .
cp platform-tools/AdbWinUsbApi.dll .

```

### 4. 安装项目运行依赖

```bash
# 在 Linux 环境安装 (用于预览调试)
pip install flask pywebview pyperclip

# 在 Wine 虚拟 Windows 环境安装 (用于打包 .exe)
wine win_env/python.exe -m pip install flask pywebview pyinstaller pyperclip

```

---

## 📦 打包指令 (Build Instructions)

当 `app.py` 编写完成且上述组件就绪后，执行以下命令生成单文件 EXE：

```bash
# 1. 清理缓存
rm -rf build dist *.spec

# 2. 执行打包
wine win_env/python.exe -m PyInstaller --onefile --noconsole \
--add-data "adb.exe:." \
--add-data "AdbWinApi.dll:." \
--add-data "AdbWinUsbApi.dll:." \
--name "LazyTV-Config" app.py

```

*打包完成后，请在 `dist/` 目录下下载 `LazyTV-Config.exe`。*

---

## 📖 使用指南

1. **准备电视**：在电视“开发者选项”中开启“网络调试”。
2. **连接设备**：在软件中输入电视 IP（如 `192.168.1.10`），点击“连接电视”。
3. **输入内容**：确保电视焦点在输入框，点击“一键发送”即可。

---

MIT License | Created for LazyTV Users

---
