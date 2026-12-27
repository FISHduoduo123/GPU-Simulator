"""驱动 sim3d 逐内核执行、抓帧缓冲快照并编码 PNG。"""
import os
import struct
import sys
import threading
import zlib

_ASSEMBLER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler"))
if _ASSEMBLER_DIR not in sys.path:
    sys.path.insert(0, _ASSEMBLER_DIR)

import sim3d  # noqa: E402

RUN_LOCK = threading.Lock()
FB_START, FB_WORDS, WIDTH, HEIGHT = 0x8000, 0x8000, 256, 128


class StageError(Exception):
    def __init__(self, message, stage_index, kernel=None, instructions=0, stages_done=None):
        super().__init__(message)
        self.message, self.stage_index, self.kernel = message, stage_index, kernel
        self.instructions, self.stages_done = instructions, stages_done or []


def rgb565_to_rgb(word):
    r, g, b = (word >> 11) & 0x1F, (word >> 5) & 0x3F, word & 0x1F
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def snapshot_rgb(memory):
    """返回 128 行，每行 256×3 字节（RGB888），地址 addr = 0x8000 | (x<<7) | y。"""
    rows = []
    for y in range(HEIGHT):
        row = bytearray(WIDTH * 3)
        for x in range(WIDTH):
            r, g, b = rgb565_to_rgb(memory[FB_START | (x << 7) | y])
            row[3 * x:3 * x + 3] = bytes((r, g, b))
        rows.append(bytes(row))
    return rows


def nonzero_pixels(memory):
    return sum(1 for v in memory[FB_START:FB_START + FB_WORDS] if v)


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width, height, rgb_rows):
    """标准库手写 PNG（8-bit RGB，无滤波）。rgb_rows 为每行 width*3 字节。"""
    raw = b"".join(b"\x00" + bytes(row) for row in rgb_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")


def load_hex(path):
    """把文本 .hex 载入 sim3d.M（自行关闭文件，避免现有 load_hex 的文件句柄告警）。"""
    mem = [0] * (1 << 16)
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            a, rest = line.split(":", 1)
            base = int(a, 16)
            for i, w in enumerate(rest.split()):
                mem[base + i] = int(w, 16)
    sim3d.M = mem


def run_stages(hex_path, kernel_count, out_dir, max_instructions=3_000_000, on_stage=None):
    """按启动列表逐内核执行到 DONE；返回 (阶段信息列表, 最终内存副本)。

    on_stage(index, memory, info) 在每个阶段成功结束时被调用。
    """
    stages = []
    with RUN_LOCK:
        load_hex(str(hex_path))
        for i in range(kernel_count):
            base = 1 + 6 * i
            entry = sim3d.M[base]
            sim3d.R = [0] * 16
            sim3d.ZF = sim3d.NF = 0
            sim3d.PC = entry
            n = 0
            try:
                while n < max_instructions:
                    n += 1
                    if not sim3d.step():
                        break
                else:
                    raise RuntimeError("超过单内核指令上限（预算 %d 条；可能为无限循环或预算不足）" % max_instructions)
            except Exception as exc:
                raise StageError(str(exc), i, instructions=n, stages_done=stages) from exc
            info = {"instructions": n, "nonzeroPixels": nonzero_pixels(sim3d.M),
                    "refreshed": bool(sim3d.M[0] & 1)}
            if on_stage is not None:
                on_stage(i, sim3d.M, info)
            stages.append({"index": i, "status": "ok", **info})
        return stages, list(sim3d.M)
