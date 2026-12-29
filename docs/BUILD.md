# 从源码构建 · Build from source

[中文使用说明](../README.md) · [English guide](../README.en.md)

## 环境 · Requirements

- Windows x64，建议 Python 3.10 x64。使用独立虚拟环境，命令在仓库根目录下运行。
- Use Windows x64 and preferably Python 3.10 x64. Run the following PowerShell commands from the repository root in a fresh virtual environment.
- PDF 测试需要已安装 Edge 或 Chrome。收集器的模拟测试使用 Node.js，找不到 Node 时会跳过这些测试。
- Install Edge or Chrome to test PDF output. The collector tests use Node.js and are skipped if Node.js is unavailable.

## 安装依赖和运行 · Run locally

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app\main.py
```

## 测试与打包 · Test and package

```powershell
$env:PYTHONPATH = "$PWD\app"
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe build.py
```

单文件程序位于 `dist\CodexExporter.exe`。可用以下命令在合成数据上检查三种格式、重复导出和不同目录之间的数据隔离。

The executable is written to `dist\CodexExporter.exe`. These optional checks use synthetic conversations to exercise desktop export, repeat exports and separate user directories.

```powershell
New-Item -ItemType Directory -Force work\review | Out-Null
.\.venv\Scripts\python.exe tests\desktop_check.py
.\.venv\Scripts\python.exe tests\frozen_check.py dist\CodexExporter.exe
.\.venv\Scripts\python.exe tests\portable_check.py dist\CodexExporter.exe
```

## 命令行批量导出 · Batch export

以下命令会把指定数据源中可用的全部主会话导出至本地，包括归档记录和已同步的 ChatGPT 正文。不会发起新的桌面同步。请使用绝对路径并选择私有的保存目录。

This command exports all available main conversations, including archived records and already synced ChatGPT messages. It does not submit a new desktop sync. Use absolute paths and choose a private destination.

```powershell
.\dist\CodexExporter.exe --batch --source "$env:USERPROFILE\.codex" --output "$env:USERPROFILE\Documents\ChatExports" --formats md html pdf
```

| Exit code | 中文 | English |
| --- | --- | --- |
| 0 | 完成 | Completed |
| 1 | 出现错误 | One or more errors |
| 2 | 参数不正确 | Invalid arguments |
| 3 | 无可导出会话 | No exportable conversations |

## 校验下载包 · Verify a download

在下载目录中运行下方命令，和对应发行页的 SHA-256 逐字符比较。重新构建得到的文件可能与发行包不同。

In the downloads folder, compare the result with the SHA-256 on the matching release. A local rebuild may produce a different binary.

```powershell
Get-FileHash .\CodexExporter-Portable.zip -Algorithm SHA256
```

## 第三方组件 · Third-party components

构建使用动态链接的 Qt 组件。可在单独环境中更换兼容版本的 Qt 或 PySide6 并重新打包。第三方许可文本在 [licenses](../licenses/) 目录中。

The build uses dynamically linked Qt libraries. You can substitute compatible Qt or PySide6 versions in a separate environment and rebuild. See [third-party notices](../licenses/), [Qt 6.8.3 sources](https://download.qt.io/archive/qt/6.8/6.8.3/single/) and [Qt for Python 6.8.3 sources](https://download.qt.io/official_releases/QtForPython/pyside6/pyside6-6.8.3-src/).
