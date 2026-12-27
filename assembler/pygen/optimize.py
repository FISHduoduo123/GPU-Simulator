"""Peephole 优化：在 seal() 后、regalloc 前对扁平 IR 做语义保持变换。

所有变换都只消除「零可观察效果」的指令或让副本/死码消失，
帧缓冲逐比特不变（golden 0-diff 仍然成立）：

1. **自指 MOV 消除**：``MOV d d`` 直接丢弃（自赋值无任何效果）。
2. **复制传播（copy propagation）**：``MOV d s`` 且 ``d`` 只被这一条指令写过、
   ``s`` 只被一条指令写过 —— 把 ``d`` 的所有使用点替换为 ``s`` 并删除该 MOV。
   ``s`` 的写只有一处意味着它的值在整个内核中稳定，因而替换是安全的；
   ``d`` 的写只有一处意味着 ``d`` 是一次性临时态，没有在循环边界被折返。
3. **死代码消除**：目标全部失效的纯指令（不含任何副作用）直接丢弃。
   绝不丢弃：LABEL、STR、BRA、BRAF、SYNC、DONE、HLT、NOP（保留分支/终止结构）、
   SUB（即使目标为死码 —— SUB 更新 ZF/NF 标志，是 BRAF/SEL 的唯一来源）、
   LDR（保持显式读内存的语义，不依赖冗余读来改变顺序）以及任何保留其行为的指令。
"""

from .ir import VReg

# 绝不允许被死代码消除（带副作用或保留控制流的指令）
_NEVER_DROP = frozenset((
    "LABEL", "STR", "LDR", "BRA", "BRAF", "SYNC", "DONE", "HLT", "NOP", "SUB",
))


def optimize(k):
    """就地优化 k.instrs。返回优化后的指令数。"""
    total_dropped = 0
    changed = True
    while changed:
        changed = False
        instrs = k.instrs
        # ---- 1) 定义计数（每 vreg 有几条指令写它） ----
        def_count = {}
        for ins in instrs:
            if ins.op == "LABEL":
                continue
            for v in ins.dst:
                if isinstance(v, VReg):
                    def_count[v.id] = def_count.get(v.id, 0) + 1
        # ---- 2) 复制传播 / 自指 MOV 识别（按指令对象做标记） ----
        propagate = {}   # id(instr) -> src VReg
        self_mov = set()
        for i, ins in enumerate(instrs):
            if ins.op != "MOV":
                continue
            if len(ins.args) != 2:
                continue
            d, s = ins.args
            if not (isinstance(d, VReg) and isinstance(s, VReg)):
                continue
            if d.id == s.id:
                self_mov.add(id(ins))
                continue
            if def_count.get(d.id, 0) != 1:
                continue
            if def_count.get(s.id, 0) != 1:
                continue
            propagate[id(ins)] = s
        # ---- 3) 执行复制传播（标记型：删除副本并把使用点改写为 src） ----
        if propagate or self_mov:
            repl = {}
            by_id = {id(ins): ins for ins in instrs}
            for mid, s in propagate.items():
                d = by_id[mid].args[0]
                if isinstance(d, VReg):
                    repl[d.id] = s
            # 替换所有剩余指令中的使用点
            for ins in instrs:
                if ins.op == "LABEL":
                    continue
                new_args = []
                for a in ins.args:
                    if isinstance(a, VReg) and a.id in repl:
                        new_args.append(repl[a.id])
                    else:
                        new_args.append(a)
                ins.args = new_args
                ins.dst = tuple(repl.get(v.id, v) if isinstance(v, VReg) else v for v in ins.dst)
                ins.srcs = tuple(repl.get(v.id, v) if isinstance(v, VReg) else v for v in ins.srcs)
            new_instrs = []
            for ins in instrs:
                if id(ins) in self_mov or id(ins) in propagate:
                    total_dropped += 1
                    changed = True
                    continue
                new_instrs.append(ins)
            k.instrs = new_instrs
            continue  # 重算 def_count 后再来一轮
        # ---- 4) 死代码消除 ----
        used = set()
        for ins in k.instrs:
            if ins.op == "LABEL":
                continue
            for v in ins.srcs:
                if isinstance(v, VReg):
                    used.add(v.id)
        drop_ids = set()
        for ins in k.instrs:
            if ins.op == "LABEL" or ins.op in _NEVER_DROP:
                continue
            if not ins.dst:
                continue  # 空目标的指令（理论上只有 SYNC/DONE/HLT 等，已在 NEVER_DROP）
            dst_all_dead = True
            for v in ins.dst:
                if isinstance(v, VReg) and v.id in used:
                    dst_all_dead = False
                    break
            if dst_all_dead:
                drop_ids.add(id(ins))
        if drop_ids:
            k.instrs = [ins for ins in k.instrs if id(ins) not in drop_ids]
            total_dropped += len(drop_ids)
            changed = True
            continue
    return total_dropped
