# Codex Chat Exporter

Save selected Codex and ChatGPT conversations as **Markdown, offline HTML or A4 PDF** on Windows. Search by title or project, preview the conversation, and export several chats in one pass. Run the same export later to update only the files that changed.

**[Download the portable Windows x64 ZIP](https://github.com/DM-Kai/codex-chat-exporter/releases/latest/download/CodexExporter-Portable.zip)** · [中文说明](README.md) · [Release notes](https://github.com/DM-Kai/codex-chat-exporter/releases) · [Build and test](docs/BUILD.md)

The interface is in Simplified Chinese. This guide pairs each action with the label shown in the app. The portable edition includes both Chinese and English instructions and runs without Python or a browser extension.

![Three sample conversations selected for export to Markdown and HTML](docs/screenshot.png)

*The screenshot shows fictional conversations.*

## Export your first chat

1. Download **`CodexExporter-Portable.zip`** from [Releases](https://github.com/DM-Kai/codex-chat-exporter/releases/latest), extract the entire archive and run **`CodexExporter.exe`**. The automatically generated **Source code** archives are for building the app.
2. Choose the source that fits your history. If you can already see your local Codex chats, you can go straight to step 3.
3. Search by title or project and use the eye icon to preview the text. Switch between **全部** (All), **未归档** (Active) and **已归档** (Archived). Select individual rows or use **全选可导出项** (Select all exportable rows). Selected rows stay selected when you change filters.
4. Choose one or more formats. Click **更改目录** (Change folder) and then the export button at the bottom right. The results show how many files were created, updated, skipped or failed.

| Source | Where to start | Requirements |
| --- | --- | --- |
| Local Codex chats | Select the chats directly, or use **数据源** (Data source) | A folder containing `sessions` or `archived_sessions`. Compressed history is supported. |
| ChatGPT history you want to refresh | **同步正文** (Sync messages) → **连接桌面版** (Connect desktop) | A signed-in, online Codex desktop app that supports task queues and conversation access. Use the default data source. |
| A ChatGPT data export | **同步正文** → **选择数据文件** (Select files) | Your ZIP, `conversations.json` or numbered JSON files. Offline import also works without Codex. |

## Set up ChatGPT sync

1. Sign in to Codex desktop with the account you want to export. Select **同步正文 → 连接桌面版**. Review the pairing message in the new dedicated chat and **click Send once**. Keep this chat unarchived and reserved for sync tasks.
2. After pairing, click **刷新** (Refresh) or press **F5**. A task in the dedicated chat checks active and archived conversations and skips unchanged records. **This consumes Codex usage quota.** A separate web sign-in is unnecessary.
3. Wait for the sync summary at the bottom of the window. Refresh updates the local copies. Use the export button to write documents. Starting the app loads local data and can collect a pending result without submitting another task.

> [!NOTE]
> Desktop sync requires a Codex desktop app that supports `codex queue`. Starting with 1.3.1, pairing checks the tools visible to the dedicated chat. If the exporter cannot confirm that both `list_threads` and `read_thread` are available, it will not queue a sync task. Availability varies by app version, account and chat. Successful first-time pairing on a second physical PC remains unverified.

### What if the dedicated chat replies `CXDESKTOP-UNAVAILABLE`?

In **1.3.1** or later, choose **同步正文 → 重新检测** (Sync messages → Check again). After upgrading from 1.3.0 the button may say **连接桌面版** (Connect desktop) or **重新连接** (Reconnect). Review and send the request once in the new dedicated chat. This check consumes Codex quota. When the tools are unavailable, **F5** refreshes local records without creating more chats. If pairing still fails or you only have the ChatGPT desktop app, you can import your own data export.

1. Eligible personal accounts can request a ChatGPT export under **Settings → Data Controls → Export Data**. Follow the [official instructions](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data) to download the ZIP.
2. In the exporter, choose **同步正文 → 选择数据文件** (Sync messages → Select files) and select your ChatGPT ZIP. Leave it compressed.
3. The ZIP only contains conversations as they were at export time. With file import alone, **F5 does not fetch new messages from the cloud**. To update your history, request and import a new ZIP.

## Choose a format

| Format | Best for | Images and requirements |
| --- | --- | --- |
| Markdown | Editing notes with code blocks and tables | Keep the adjacent `assets/` folder when moving your notes. |
| HTML | Reading offline or sharing a single page | Supported images are embedded. |
| PDF | Printing and archiving on A4 paper | Requires Edge or Chrome. Printing uses a temporary browser profile. |

Exports focus on user messages and final replies. Accessible local images in Codex logs can be preserved. Remote images remain links. ChatGPT sync and data import focus on text. The importer shows placeholders for image references in ZIPs. The desktop reader has a 20,000-character limit per message. Review any truncation or missing-image warnings. Interactive cards, video and other attachments are not embedded.

## Troubleshooting

**I can see a title but cannot select it.**

The desktop catalog may contain only a title. Sync or import the messages first. The exporter skips empty conversations. **有更新** (Update available) means the last saved copy is still available for export.

**Refresh is taking a while.**

Keep Codex online and check the dedicated chat for queued work or a permission prompt. **停止等待** (Stop waiting) leaves the task running if it has already started. Refresh again to collect the pending result. Restore or reconnect the dedicated chat if it was archived.

**How do I avoid duplicate exports?**

Reuse the destination, keep the original filenames and leave the `.codex-export/` index in place. The app skips unchanged documents and can add a missing format later. It reports conflicts and preserves manually edited files.

**Why did the window close?**

After a successful export or an up-to-date result, the window closes after six seconds in the foreground. Click **继续导出** (Continue exporting) to keep working. Errors, image warnings and cancellation leave the summary open.

## Privacy and distribution

- Local export and file import work offline. Desktop sync submits a task to the dedicated Codex chat. Plaintext data is staged in that chat’s working directory until the app collects and cleans it up. Interrupted jobs may leave temporary files pending.
- Windows user data protection covers message snapshots and pairing information in `%LOCALAPPDATA%\CodexConversationExport\Library`. Pair again on another PC. Switching ChatGPT accounts can leave earlier local copies in place. Use separate Windows accounts on a shared PC.
- Exported files are unencrypted. Check text, images and paths before sharing. Please keep private conversations and identifying screenshots out of issue reports.
- The executable is unsigned. Compare the ZIP’s SHA-256 with the [release checksum](https://github.com/DM-Kai/codex-chat-exporter/releases/latest) or [build from source](docs/BUILD.md). No account, conversation or pairing is included.

This independent third-party project is unaffiliated with OpenAI. [Chat & Intelligent UI Exporter for ChatGPT](https://github.com/letheli710/chat-intelligent-ui-exporter) inspired the format selection and image packaging. [Third-party notices](licenses/) · [Report an issue](https://github.com/DM-Kai/codex-chat-exporter/issues)
