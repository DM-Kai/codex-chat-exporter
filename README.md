# Codex 对话导出 · Codex Chat Exporter

把 Codex 和 ChatGPT 会话批量保存为 **Markdown、离线 HTML 或 A4 PDF**。适合把技术讨论整理进笔记库、离线查阅项目记录，或把选中的问答打印出来。再次导出到同一目录时，只处理有变化的文件。

A portable Windows app for batch exporting Codex and ChatGPT conversations to Markdown, offline HTML and PDF. Preview individual chats, include archived conversations and skip unchanged files on repeat exports.

**[下载 Windows x64 便携版 · Download ZIP](https://github.com/DM-Kai/codex-chat-exporter/releases/latest/download/CodexExporter-Portable.zip)**　·　[English guide](README.en.md)　·　[版本记录 / Releases](https://github.com/DM-Kai/codex-chat-exporter/releases)　·　[构建与测试 / Build](docs/BUILD.md)

Windows x64  ·  中文界面 / Chinese UI  ·  中英文指南 / Bilingual guides  ·  无需安装 Python

![导出器主窗口，示例中选中了三条会话，准备导出 Markdown 和 HTML](docs/screenshot.png)

*界面截图使用虚构的示例会话。 Screenshot uses fictional conversations.*

## 第一次使用

1. 下载 **`CodexExporter-Portable.zip`**，完整解压，双击 **`CodexExporter.exe`**。GitHub 自动生成的 **Source code** 压缩包供开发者构建使用。
2. 按下表选择会话来源。只想导出本机已经保存的 Codex 会话，可以直接勾选。
3. 点会话右侧的眼睛预览正文，按标题或项目搜索，切换「全部 / 未归档 / 已归档」。单击行多选，或点「全选可导出项」。切换筛选时会保留已选项，导出前请确认数量。
4. 选择一种或多种格式，点「更改目录」确定保存位置，再点右下角的导出按钮。结果窗口会汇总新增、更新、跳过和异常数量。

| 手头有哪些数据 | 从哪里开始 | 需要什么 |
| --- | --- | --- |
| 本机 Codex 会话 | 打开后直接选择，或用「数据源」指定记录目录 | 含 `sessions` 或 `archived_sessions` 的目录，支持已压缩的历史记录 |
| ChatGPT 历史对话，希望以后按 F5 更新 | 「同步正文」→「连接桌面版」 | 支持任务队列和会话读取的 Codex 桌面版，使用默认数据源，保持登录和在线 |
| 已下载的 ChatGPT 数据 | 「同步正文」→「选择数据文件」 | 自己的 ZIP、`conversations.json` 或分片 JSON，可离线导入 |

## 如何让「刷新」同步 ChatGPT 正文

1. 在 Codex 桌面版登录要导出的账号。点「同步正文」→「连接桌面版」，核对新打开的专用会话中的请求，**首次点一次发送**。请保留这条会话，不要归档或用于其他聊天。
2. 连接后点「刷新」或按 **F5**，导出器会在专用会话里提交任务，检查普通和归档会话，跳过没有变化的记录。**这会使用 Codex 额度**。无需另外登录网页版。
3. 等底部出现同步结果，再预览或导出。同步更新本机副本，点击导出才会生成文档。启动程序只读取本机数据，若上次还有任务，会尝试收取结果。

> [!NOTE]
> 自动同步需要 Codex 桌面版支持 `codex queue`。从 1.3.1 起，连接时会核对当前专用会话实际可见的工具清单。若无法确认 `list_threads` 和 `read_thread` 两个工具都可用，导出器不会提交同步任务。可用性因版本、账号和会话而异。尚未在第二台实体电脑上确认首次连接成功。

### 专用会话回复 `CXDESKTOP-UNAVAILABLE` 怎么办？

使用 **1.3.1** 或更高版本，点「同步正文」→「重新检测」。从 1.3.0 升级后，按钮可能显示「连接桌面版」或「重新连接」。在新打开的专用会话中核对并发送一次请求。检测会使用 Codex 额度。如果工具不可用，按 **F5** 仅刷新本地记录，不会反复新建会话。若仍无法连接，或只安装了 ChatGPT 桌面版，可以直接导入自己的数据包。

1. 符合条件的个人账号可在 ChatGPT 的「设置」→「数据控制」→「导出数据」申请导出，按[官方说明](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data)下载 ZIP。
2. 在导出器中点「同步正文」→「选择数据文件」，直接选择下载的 ChatGPT ZIP，无需解压。
3. ZIP 仅包含导出时已有的记录。仅用文件导入时，**F5 不会从云端拉取新消息**。以后要更新，请重新导出并导入新的 ZIP。

## 三种格式怎么选

| 格式 | 适合做什么 | 图片和依赖 |
| --- | --- | --- |
| Markdown | 在编辑器里继续整理笔记，保留代码块和表格 | 可读取的图片保存在 `assets/`，移动时一起带走 |
| HTML | 用浏览器离线阅读，分享单个网页 | 支持内嵌可读取的图片 |
| PDF | A4 打印或归档 | 用本机 Edge 或 Chrome 的临时配置生成 |

导出内容以用户消息和最终答复为主。可保留 Codex 日志中可读取的位图，网络图片只保留链接。ChatGPT 同步和数据包导入以正文为主，ZIP 中的图片指针会显示占位提示。桌面工具读取单条消息有 20,000 字符限制，检测到截断或缺图时会提示。交互卡片、视频和其他附件不会嵌入。

## 常见问题

**为什么有标题却不能勾选？**

桌面目录可能只有标题。先同步正文或导入数据包，未读到消息的条目不会生成空文档。「有更新」表示当前可导出的是上次保存的内容。

**为什么刷新一直在等待？**

确认 Codex 在线，检查专用会话是否正在排队或有权限提示。点「停止等待」会停止本次等待，专用会话可能仍在运行。下次刷新会尝试收取已有任务。若专用会话被归档，请先恢复或重新连接。

**怎样避免重复导出？**

继续使用原保存目录，保留原文件名和 `.codex-export/` 索引。下次会跳过未改变的文件，新增格式只补导缺少的文档。手动编辑过的文件会提示冲突，原件不会被覆盖。

**导出后窗口怎么关闭了？**

成功或文件已是最新时，窗口在前台显示 6 秒后自动退出。点「继续导出」可留在列表。出现异常、缺图或手动停止时，窗口会保留结果。

## 隐私与分发

- 本地导出和文件导入可离线使用。桌面同步会向专用 Codex 会话发送任务，处理期间工作目录中会暂存明文数据。导出器收取结果后清理临时文件，中断时可能仍有文件待处理。
- 正文缓存与绑定信息保存在 `%LOCALAPPDATA%\CodexConversationExport\Library`，由当前 Windows 用户的数据保护机制保护。换机后重新连接。切换 ChatGPT 账号时旧缓存可能保留，共享电脑建议分开使用 Windows 账户。
- 导出的文档未加密。共享前请核对文档、图片和文件路径。反馈问题时，请勿上传聊天记录或带有个人信息的截图。
- 发布的程序未进行代码签名。可在[发行页](https://github.com/DM-Kai/codex-chat-exporter/releases/latest)核对 SHA-256，或[从源码构建](docs/BUILD.md)。便携包中不附带账号、会话或预先绑定的连接。

独立开发的第三方工具，与 OpenAI 没有隶属关系。格式选择与图片打包设计参考了 [Chat & Intelligent UI Exporter for ChatGPT](https://github.com/letheli710/chat-intelligent-ui-exporter)。[第三方组件许可](licenses/) · [反馈问题](https://github.com/DM-Kai/codex-chat-exporter/issues)
