"""随 wheel 与冻结程序分发的 skill 和默认规范，唯一内置资源源。"""

from importlib.resources import files
from importlib.resources.abc import Traversable


def bundled_files(directory: str) -> dict[str, bytes]:
    """读取完整资源目录；返回使用 / 分隔的相对路径。"""
    result: dict[str, bytes] = {}

    def collect(root: Traversable, prefix: str = "") -> None:
        for item in sorted(root.iterdir(), key=lambda entry: entry.name):
            # wheel 安装可能预编译技能脚本。与冻结包一致，仅分发源资产。
            if item.name == "__pycache__" or item.name.endswith((".pyc", ".pyo")):
                continue
            relative = prefix + item.name
            if item.is_dir():
                collect(item, relative + "/")
            elif item.is_file():
                result[relative] = item.read_bytes()

    collect(files(__package__).joinpath(directory))
    return result
