"""管线 → 多内核 .asm → .hex。"""
import subprocess
import sys
from pathlib import Path

from . import nodes

ROOT = Path(__file__).resolve().parents[2]
ASSEMBLER_PY = ROOT / "assembler" / "py" / "assembler.py"


class CompileError(Exception):
    def __init__(self, message, node_id=None, node_type=None, kernel=None, stage_index=None):
        super().__init__(message)
        self.message, self.node_id, self.node_type = message, node_id, node_type
        self.kernel, self.stage_index = kernel, stage_index


def _strip_header(text):
    lines = text.splitlines()
    while lines and (lines[0].startswith("//") or not lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).rstrip() + "\n"


def build_asm(nodes_list):
    """生成多内核汇编文本：每个内核去掉重复文件头，按链顺序拼接。"""
    names = [nodes.kernel_name(i, n["type"]) for i, n in enumerate(nodes_list)]
    try:
        kernels = nodes.generate_pipeline(nodes_list)
        parts = [_strip_header(k.emit()) for k in kernels]
    except nodes.NodeError:
        raise
    except Exception as exc:  # pygen BuildError / RegAllocError 等
        idx = next((i for i, nm in enumerate(names) if nm in str(exc)), 0)
        n = nodes_list[idx]
        raise CompileError("pygen 代码生成失败：%s: %s" % (type(exc).__name__, exc),
                           n.get("id"), n["type"], names[idx], idx) from exc
    return "\n".join(parts)


def assemble(asm_text, out_dir):
    """写 pipeline.asm 并调用现有 Python 汇编器生成 pipeline.hex。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    asm_path, hex_path = out_dir / "pipeline.asm", out_dir / "pipeline.hex"
    asm_path.write_text(asm_text, encoding="utf-8", newline="\n")
    proc = subprocess.run(
        [sys.executable, str(ASSEMBLER_PY), str(asm_path), str(hex_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT))
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "汇编器失败").strip()
        raise CompileError(msg[-4000:])
    return asm_path, hex_path, asm_text
