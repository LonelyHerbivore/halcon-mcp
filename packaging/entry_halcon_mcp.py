"""PyInstaller 入口脚本（M5 发行形态）。

冻结后的进程不继承开发机上的 ``PYTHONIOENCODING``：在中文 Windows 控制台
（如 cp950/cp936 代码页）直接 print 中文诊断会抛 ``UnicodeEncodeError``，把
「正常输出」伪装成崩溃。这里统一把 stdio 固定成 UTF-8，与源码运行
（scripts/env.sh 设置 PYTHONIOENCODING=utf-8）行为一致。

stdout 在 ``serve`` 下只承载 MCP 协议消息；本设置只改编码，不写任何内容。
"""

from __future__ import annotations

import contextlib
import sys

from halcon_mcp.cli.main import main


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        # 被重定向到不可重配置的流时静默跳过：编码偏好不该让 CLI 崩溃。
        with contextlib.suppress(ValueError, OSError):
            reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    _force_utf8_stdio()
    sys.exit(main())
