"""测试用的仓库内工作目录（替代 tempfile.TemporaryDirectory）。

沙箱可能拒绝写系统临时目录（PermissionError），改用仓库内 work/ 下目录（已 gitignore）。
用法与 TemporaryDirectory 相同：``with workdir("golden") as td: ...``
"""
import contextlib
import os

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@contextlib.contextmanager
def workdir(tag):
    d = os.path.join(REPO, "work", "unit", tag)
    os.makedirs(d, exist_ok=True)
    yield d
