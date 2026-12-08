"""Markdown → HTML → PDF：不引入新依赖，用本机 Edge/Chrome 无头打印。

只支持本工具自己产出的 Markdown 子集：标题、列表、表格、引用、分隔线、
段落，以及行内的粗体、行内代码、链接。
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

EDGE_CANDIDATES = [
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
]

CSS = """
@page { size: A4; margin: 18mm 16mm 16mm; }
* { box-sizing: border-box; }
body {
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  font-size: 11.5pt; line-height: 1.75; color: #1f2328; margin: 0;
}
h1 { font-size: 20pt; margin: 0 0 6pt; letter-spacing: .5pt; }
h1 + blockquote { margin-top: 4pt; }
h2 { font-size: 12.5pt; margin: 16pt 0 6pt; padding-bottom: 3pt; border-bottom: 1px solid #d8dee4; }
h3 { font-size: 11.5pt; margin: 12pt 0 4pt; }
p { margin: 6pt 0; }
ul, ol { margin: 6pt 0 6pt 18pt; padding: 0; }
li { margin: 3pt 0; }
blockquote { margin: 6pt 0; padding: 4pt 10pt; border-left: 3px solid #d0d7de; color: #57606a; background: #f6f8fa; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; font-size: 10.5pt; }
th, td { border: 1px solid #d0d7de; padding: 4pt 6pt; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9.5pt; background: #f6f8fa; padding: 1px 3px; border-radius: 3px; }
hr { border: none; border-top: 1px solid #d8dee4; margin: 14pt 0; }
a { color: #0969da; text-decoration: none; }
strong { font-weight: 700; }
footer { margin-top: 18pt; color: #8c959f; font-size: 9pt; }
"""


COMPACT_CSS = """
@page { size: A4; margin: 16mm 15mm 14mm; }
* { box-sizing: border-box; }
body {
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
  font-size: 10.5pt; line-height: 1.55; color: #1f2328; margin: 0;
}
h1 { font-size: 17pt; margin: 0 0 4pt; letter-spacing: .5pt; }
h2 { font-size: 11.5pt; margin: 11pt 0 4pt; padding-bottom: 2pt; border-bottom: 1px solid #d8dee4; }
h3 { font-size: 10.5pt; margin: 8pt 0 3pt; }
p { margin: 4pt 0; }
ul, ol { margin: 4pt 0 4pt 16pt; padding: 0; }
li { margin: 2pt 0; }
blockquote { margin: 5pt 0; padding: 3pt 8pt; border-left: 3px solid #d0d7de; color: #57606a; background: #f6f8fa; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; font-size: 9pt; }
th, td { border: 1px solid #d0d7de; padding: 3pt 5pt; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
code { font-family: Consolas, monospace; font-size: 9pt; background: #f6f8fa; padding: 0 2px; }
hr { border: none; border-top: 1px solid #d8dee4; margin: 9pt 0; }
footer { color: #8c959f; font-size: 8.5pt; }
"""


class ExportError(RuntimeError):
    pass


def find_browser() -> Path | None:
    env = os.environ.get("SELF_REPORTER_BROWSER")
    if env and Path(env).is_file():
        return Path(env)
    for name in ("msedge", "chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for candidate in EDGE_CANDIDATES:
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def _inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    return text


def markdown_to_html(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    list_open: str | None = None
    in_table = False
    index = 0

    def close_list() -> None:
        nonlocal list_open
        if list_open:
            out.append(f"</{list_open}>")
            list_open = None

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not in_table:
                close_list()
                out.append("<table>")
                in_table = True
                out.append("<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells) + "</tr>")
                index += 1
                if index < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[index].strip()):
                    index += 1
                continue
            out.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells) + "</tr>")
            index += 1
            continue
        if in_table:
            out.append("</table>")
            in_table = False

        if not stripped:
            close_list()
            index += 1
            continue
        if stripped.startswith("---") and set(stripped) <= {"-", " "}:
            close_list()
            out.append("<hr />")
            index += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            close_list()
            level = min(len(heading.group(1)), 3)
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            index += 1
            continue

        if stripped.startswith("> "):
            close_list()
            out.append(f"<blockquote>{_inline(stripped[2:])}</blockquote>")
            index += 1
            continue

        ordered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        if ordered or bullet:
            tag = "ol" if ordered else "ul"
            if list_open != tag:
                close_list()
                out.append(f"<{tag}>")
                list_open = tag
            body = (ordered or bullet).group(1)
            out.append(f"<li>{_inline(body)}</li>")
            index += 1
            continue

        close_list()
        out.append(f"<p>{_inline(stripped)}</p>")
        index += 1

    close_list()
    if in_table:
        out.append("</table>")
    return "\n".join(out)


def html_page(body_html: str, title: str, compact: bool = False) -> str:
    safe_title = html.escape(title, quote=False)
    style = COMPACT_CSS if compact else CSS
    return (
        "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{safe_title}</title><style>{style}</style></head><body>"
        f"{body_html}</body></html>\n"
    )


def is_brief(md_path: Path) -> bool:
    """一页简报用更紧凑的版式，保证 A4 一页放下。"""
    try:
        first = md_path.read_text(encoding="utf-8").splitlines()[:1]
    except OSError:
        return False
    return bool(first) and "进度简报" in first[0]


def write_html(md_path: Path, html_path: Path | None = None, compact: bool | None = None) -> Path:
    text = md_path.read_text(encoding="utf-8")
    title = next((l.lstrip("# ").strip() for l in text.splitlines() if l.startswith("# ")), md_path.stem)
    target = html_path or md_path.with_suffix(".html")
    if compact is None:
        compact = is_brief(md_path)
    target.write_text(html_page(markdown_to_html(text), title, compact), encoding="utf-8")
    return target


def export_pdf(md_path: Path, pdf_path: Path | None = None) -> tuple[Path, Path]:
    """写出同名 HTML 并打印成 PDF；返回 (html, pdf)。"""
    if not md_path.is_file():
        raise ExportError(f"文件不存在: {md_path}")
    html_path = write_html(md_path)
    pdf_path = pdf_path or md_path.with_suffix(".pdf")
    browser = find_browser()
    if browser is None:
        raise ExportError(
            f"找不到 Edge/Chrome，无法打印 PDF；已生成 HTML：{html_path}\n"
            "可用浏览器打开该 HTML 手动打印，或设置 SELF_REPORTER_BROWSER 指向浏览器可执行文件。"
        )
    with tempfile.TemporaryDirectory(prefix="self-reporter-edge-") as profile:
        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-pdf-header-footer",
                f"--user-data-dir={profile}",
                f"--print-to-pdf={pdf_path}",
                html_path.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise ExportError(
            f"打印失败（退出码 {proc.returncode}）：{(proc.stderr or proc.stdout).strip()[:300]}\n"
            f"HTML 保留在：{html_path}"
        )
    return html_path, pdf_path
