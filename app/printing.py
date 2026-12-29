"""Print a self-contained HTML export with a disposable Chromium profile."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


def _browsers():
    """Look for installed browsers, never for arbitrary programs on PATH."""
    seen = set()
    for title, relative in (
        ("Chrome", "Google/Chrome/Application/chrome.exe"),
        ("Edge", "Microsoft/Edge/Application/msedge.exe"),
    ):
        for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(env)
            if not root:
                continue
            exe = Path(root) / relative
            if exe.is_absolute() and exe not in seen and exe.is_file():
                seen.add(exe)
                yield title, exe


def _valid_pdf(path: Path) -> bool:
    try:
        size = path.stat().st_size
        if size < 512:
            return False
        with path.open("rb") as data:
            if data.read(5) != b"%PDF-":
                return False
            data.seek(max(0, size - 1024))
            return b"%%EOF" in data.read()
    except OSError:
        return False


def _publish(source: Path, dest: Path) -> None:
    # The user's destination and TEMP can be on different drives. A partially
    # copied document must never replace an existing, complete export.
    part = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".print-", suffix=".tmp",
                                         delete=False) as f:
            part = Path(f.name)
            with source.open("rb") as pdf:
                shutil.copyfileobj(pdf, f)
        os.replace(part, dest)
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def _cleanup(directory: Path):
    # A freshly exited Chromium process may still be releasing a cache file.
    for delay in (0, .12, .35, .8, 1.5):
        if delay:
            time.sleep(delay)
        try:
            if (directory.resolve() != directory or
                    directory.parent != Path(tempfile.gettempdir()).resolve() or
                    not directory.name.startswith("codex-pdf-")):
                raise RuntimeError("打印临时目录的位置发生变化，已停止清理。")
            shutil.rmtree(directory)
            return
        except FileNotFoundError:
            return
        except OSError:
            pass
    raise RuntimeError(f"浏览器临时目录仍被占用，请稍后清理 {directory}")


def print_pdf(html: str, output: Path) -> None:
    """Print only trusted output from render.build, using normal browser sandboxing.

    The supplied document must be self-contained and use a restrictive CSP.
    A missing browser or failed print leaves a previous PDF untouched.
    """
    browsers = list(_browsers())
    if not browsers:
        raise RuntimeError("导出 PDF 需要本机安装 Microsoft Edge 或 Google Chrome。")
    target = Path(output).absolute()
    errors = []
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix="codex-pdf-")).resolve()
        try:
            page = temp / "conversation.html"
            page.write_text(html, encoding="utf-8-sig")
            for title, browser in browsers:
                pdf = temp / f"{title}.pdf"
                argv = [
                    str(browser), "--headless", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-networking",
                    "--disable-extensions", "--disable-sync", "--disable-component-update",
                    "--disable-default-apps", "--no-pings", "--metrics-recording-only",
                    "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND",
                    "--disable-features=Translate,MediaRouter,OptimizationHints",
                    f"--user-data-dir={temp / title}", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", page.as_uri(),
                ]
                try:
                    proc = subprocess.run(
                        argv, cwd=temp, timeout=90, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except subprocess.TimeoutExpired:
                    errors.append(f"{title} 打印超过 90 秒")
                    continue
                except OSError as exc:
                    errors.append(f"{title} 启动失败（{exc.strerror}）")
                    continue
                if proc.returncode != 0 or not _valid_pdf(pdf):
                    errors.append(f"{title} 未生成完整 PDF（退出码 {proc.returncode}）")
                    continue
                _publish(pdf, target)
                return
        finally:
            _cleanup(temp)
    except OSError as exc:
        raise RuntimeError(f"无法保存 PDF，请检查目录权限或关闭已打开的同名文件。{exc}") from exc
    raise RuntimeError("PDF 导出失败，" + "，".join(errors) + "。可改用 HTML 导出。")
