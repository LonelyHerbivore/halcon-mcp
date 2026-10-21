"""PyInstaller 入口脚本（M0 打包可行性探针用）。

产品化时由 packaging 脚本以 `--onefile` 或 `--onedir` 方式复用此入口。
"""

from __future__ import annotations

import sys

from halcon_mcp.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
