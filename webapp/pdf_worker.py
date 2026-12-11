"""PDF -> DOCX 转换 worker。

由 pdf_conversion 通过独立子进程调用，避免转换库崩溃或卡死影响主服务。
用法：python -m webapp.pdf_worker <source.pdf> <output.docx> [max_pages]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _configure_stdio() -> None:
    """固定 worker 输出为 UTF-8，避免中文 Windows 父进程按 GBK 解码失败。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = list(argv if argv is not None else sys.argv[1:])
    if len(args) < 2:
        print(
            json.dumps(
                {"ok": False, "error": "usage: pdf_worker <source> <output> [max_pages]"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    source = Path(args[0])
    output = Path(args[1])
    max_pages = int(args[2]) if len(args) >= 3 else 200

    try:
        from pdf2docx import Converter

        converter = Converter(str(source))
        try:
            converter.convert(str(output), start=0, end=max_pages)
        finally:
            converter.close()
    except Exception as error:  # noqa: BLE001 - worker 需要把失败原因回传给父进程
        print(
            json.dumps(
                {"ok": False, "error": f"{type(error).__name__}: {error}"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    if not output.is_file() or output.stat().st_size <= 0:
        print(
            json.dumps({"ok": False, "error": "converter produced no output"}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {"ok": True, "outputBytes": output.stat().st_size},
            ensure_ascii=False,
        ),
        file=sys.stdout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
