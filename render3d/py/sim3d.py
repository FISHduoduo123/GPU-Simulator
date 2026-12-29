"""极简 GPU ISA 解释器（渲染内核验证用，单线程语义）。

从 render3d/tri.hex 读入，执行到 DONE，输出 FB 统计。
与 assembler 的编码一致：

  指令 = 2 个半字；I = ((hi<<16)|lo)>>8；PC 以半字为单位、每条 +2。
  op = I>>20: 0=NOP 1=MOV 2=LDI 3=SEL 4=ALU 5=FPU 6=BRA 7=BRAF A=MEM B=SYNC E=DONE

  ALU f5: 0 ADD 1 SUB 2 CMP 3 MUL 4 XOR 5 XNOR 6 AND 7 NAND 8 OR 9 NOR A NOT B SHL C SHR
  FPU f5: 0 HADD 1 HSUB 2 HMUL 3 HRECIP 4 HFMA 5 HMAX 6 HMIN 7 I2F 8 F2I
  BRAF cond: 0 EQ 1 NE 2 LT 3 GT 5 GE
"""
import os
import sys
import numpy as np

MEM_SIZE = 1 << 16
M = [0] * MEM_SIZE          # 半字内存
R = [0] * 16                # 寄存器
PC = 0
ZF = 0
NF = 0

f16 = np.float16


def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def w16(v):
    return v & 0xFFFF


def f2i(x):
    """fp16 -> int，RNE（四舍六入五成双）。"""
    if np.isnan(x):
        return 0
    if np.isinf(x):
        return 0x7FFF if x > 0 else -0x8000
    return int(np.rint(np.float32(x)))


def load_hex(path):
    global M
    M = [0] * MEM_SIZE
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        a, rest = line.split(":", 1)
        base = int(a, 16)
        for i, w in enumerate(rest.split()):
            M[base + i] = int(w, 16)


def _cond_ok(cond):
    """条件码判定（ZF/NF 取自最近一次 SUB/CMP）：0 EQ,1 NE,2 LT,3 GT,4 LE,5 GE。"""
    if cond == 0:
        return ZF == 1
    if cond == 1:
        return ZF == 0
    if cond == 2:
        return NF == 1
    if cond == 3:
        return NF == 0 and ZF == 0
    if cond == 4:
        return NF == 1 or ZF == 1
    if cond == 5:
        return NF == 0
    raise RuntimeError("cond %d" % cond)


def step():
    global PC, ZF, NF
    hi = M[PC & 0xFFFF]
    lo = M[(PC + 1) & 0xFFFF]
    I = ((hi << 16) | lo) >> 8
    PC = (PC + 2) & 0xFFFF

    op = (I >> 20) & 0xF
    f1 = (I >> 16) & 0xF
    f2 = (I >> 12) & 0xF
    f3 = (I >> 8) & 0xF
    f4 = (I >> 4) & 0xF
    f5 = I & 0xF

    if op == 0x0:          # NOP
        return True
    if op == 0x1:          # MOV
        if f5 == 0:
            R[f1] = R[f2]
        else:
            # 特殊寄存器：仅实现用到的 warp_thread_id(1)=0 / warp_id / block/grid
            if f5 == 1:
                R[f1] = 0          # warp_thread_id = 0
            elif f5 == 0x2:
                R[f1] = 0          # warp_id
            else:
                R[f1] = 0
        return True
    if op == 0x2:          # LDI
        imm = (f2 << 12) | (f3 << 8) | (f4 << 4) | f5
        R[f1] = imm
        return True
    if op == 0x3:          # SEL：rx <- cond ? a : b（cond 取自最近一次 SUB/CMP 的标志）
        ok = _cond_ok(f5)
        R[f1] = R[f2] if ok else R[f3]
        return True
    if op == 0x4:          # ALU
        a = R[f2]
        b = R[f3]
        func = f5
        if func == 0:
            res = w16(a + b)
        elif func == 1:
            res = w16(a - b)
        elif func == 2:
            res = w16(a * b)
        elif func == 4:
            res = w16(a ^ b)
        elif func == 5:
            res = w16(~(a ^ b))
        elif func == 6:
            res = w16(a & b)
        elif func == 7:
            res = w16(~(a & b))
        elif func == 8:
            res = w16(a | b)
        elif func == 9:
            res = w16(~(a | b))
        elif func == 0xA:
            res = w16(~a)
        elif func == 0xB:
            s = b & 0xF
            res = w16(a << s)
        elif func == 0xC:
            s = b & 0xF
            res = w16(a >> s)
        else:
            raise RuntimeError("ALU func %d" % func)
        R[f1] = res
        if func == 1:      # 只有 SUB/CMP（func=0001）更新标志（alu_spec §3.2）
            d = s16(res)
            ZF = 1 if d == 0 else 0
            NF = 1 if d < 0 else 0
        return True
    if op == 0x5:          # FPU
        a = f16(np.uint16(R[f2]).view(np.float16))
        b = f16(np.uint16(R[f3]).view(np.float16))
        c = f16(np.uint16(R[f4]).view(np.float16))
        func = f5
        with np.errstate(all="ignore"):
            if func == 0:
                out = f16(a + b)
            elif func == 1:
                out = f16(a - b)
            elif func == 2:
                out = f16(a * b)
            elif func == 3:
                out = f16(1.0) / a if a != 0 else f16(np.inf)
            elif func == 4:
                # 规范 §3.2（docs/core/fpu_spec.md）：内部以 f32 中间量单次舍入，避免二次舍入
                # 与 Rust src/fpu.rs 的 f32_to_half(af * bf + cf) 逐位一致
                out = f16(np.float32(a) * np.float32(b) + np.float32(c))
            elif func == 5:
                out = f16(max(a, b))
            elif func == 6:
                out = f16(min(a, b))
            elif func == 7:      # I2F
                out = f16(float(s16(R[f2])))
            elif func == 8:      # F2I
                out = f2i(a)
                R[f1] = w16(out)
                return True
            else:
                raise RuntimeError("FPU func %d" % func)
        bits = np.float16(out).view(np.uint16)
        R[f1] = int(bits)
        return True
    if op == 0x6:          # BRA
        PC = (I >> 4) & 0xFFFF
        return True
    if op == 0x7:          # BRAF
        if _cond_ok(f5):
            PC = (I >> 4) & 0xFFFF
        return True
    if op == 0xA:          # MEM
        if f5 == 0:        # STR  r2 -> [r3 + r4]
            M[(R[f3] + R[f4]) & 0xFFFF] = R[f2]
        elif f5 == 1:      # LDR  r1 <- [r3 + r4]
            R[f1] = M[(R[f3] + R[f4]) & 0xFFFF]
        else:
            raise RuntimeError("MEM func %d" % f5)
        return True
    if op == 0xB:          # SYNC
        return True
    if op == 0xC:          # HLT / HLTF
        return False
    if op == 0xE:          # DONE
        return False
    raise RuntimeError("op %X at PC=%04X" % (op, PC - 2))


def main():
    global PC, ZF, NF
    hexpath = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "asm", "kernels", "tri.hex")
    load_hex(hexpath)
    PC = M[1]   # 启动列表: code_start
    n = 0
    while n < 3_000_000:
        n += 1
        if not step():
            break
    print("executed", n, "instructions")
    # FB 统计
    xs = []
    ys = []
    cnt = 0
    for x in range(256):
        for y in range(128):
            v = M[(0x8000 | (x << 7) | y) & 0xFFFF]
            if v:
                cnt += 1
                xs.append(x)
                ys.append(y)
    if cnt:
        print("nonzero", cnt, "x[%d..%d] y[%d..%d]" % (min(xs), max(xs), min(ys), max(ys)))
    # 逐行
    print("rows:")
    for y in range(128):
        row = [x for x in range(256) if M[(0x8000 | (x << 7) | y) & 0xFFFF]]
        if row:
            cols = [M[(0x8000 | (x << 7) | y) & 0xFFFF] for x in row[:6]]
            print(" y=%3d n=%3d x[%3d..%3d] first=%s" % (
                y, len(row), min(row), max(row),
                " ".join("%04X" % c for c in cols)))


if __name__ == "__main__":
    main()
