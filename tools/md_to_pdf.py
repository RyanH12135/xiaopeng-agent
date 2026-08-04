"""Markdown 转 PDF（Chrome headless 打印，保留中文）。

用法: .venv/Scripts/python tools/md_to_pdf.py docs/技术方案报告.md [--out docs/技术方案报告.pdf]
依赖: markdown, pypdf（已随 venv 安装）；系统 Chrome。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from markdown import markdown

CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

CSS = """
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
       font-size: 13px; line-height: 1.7; color: #222; margin: 32px; }
h1 { font-size: 20px; border-bottom: 2px solid #333; padding-bottom: 8px; }
h2 { font-size: 16px; border-bottom: 1px solid #ccc; padding-bottom: 4px; margin-top: 24px; }
h3 { font-size: 14px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; }
th, td { border: 1px solid #ccc; padding: 5px 8px; font-size: 12px; text-align: left; }
th { background: #f0f0f0; }
code { background: #f4f4f4; padding: 1px 4px; border-radius: 3px; font-size: 12px; }
pre { background: #f6f6f6; padding: 10px; border-radius: 6px; overflow-x: auto; }
pre code { background: none; padding: 0; }
blockquote { border-left: 3px solid #999; margin: 8px 0; padding: 2px 12px; color: #555; }
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path, help="Markdown 文件路径")
    ap.add_argument("--out", type=Path, default=None, help="输出 PDF 路径（默认同目录同名 .pdf）")
    args = ap.parse_args()

    out = args.out or args.src.with_suffix(".pdf")
    body = markdown(args.src.read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
    html = f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>"

    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as f:
        f.write(html)
        html_path = Path(f.name)

    try:
        subprocess.run(
            [
                CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                f"--print-to-pdf={out.resolve()}",
                html_path.as_uri(),
            ],
            check=True, capture_output=True,
        )
    finally:
        html_path.unlink(missing_ok=True)

    from pypdf import PdfReader

    n = len(PdfReader(str(out)).pages)
    print(f"已生成 {out}（{n} 页）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
