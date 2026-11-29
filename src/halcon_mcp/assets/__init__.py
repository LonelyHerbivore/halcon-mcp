"""随 wheel 与冻结程序分发的 skill 和默认规范，唯一内置资源源。"""

from importlib.resources import files
from importlib.resources.abc import Traversable


def bundled_files(directory: str) -> dict[str, bytes]:
    """读取完整资源目录；返回使用 / 分隔的相对路径。"""
    result: dict[str, bytes] = {}

    def collect(root: Traversable, prefix: str = "") -> None:
        for item in sorted(root.iterdir(), key=lambda entry: entry.name):
            relative = prefix + item.name
            if item.is_dir():
                collect(item, relative + "/")
            elif item.is_file():
                result[relative] = item.read_bytes()

    collect(files(__package__).joinpath(directory))
    return result
