"""线性扫描寄存器分配：虚拟寄存器 → r0..r14（r15 保留为栈基址，不分配）。"""

from .errors import RegAllocError

POOL_SIZE = 15
_TERMINATORS = ("DONE", "DONEF", "HLT", "HLTF", "RET", "REA")


def allocate(k):
    """对 Kernel 的扁平 IR 做 CFG 活跃分析 + 线性扫描，返回 {vreg.id: 物理寄存器号}。"""
    real = []
    label_pos = {}
    for ins in k.instrs:
        if ins.op == "LABEL":
            label_pos[ins.args[0]] = len(real)
        else:
            real.append(ins)
    n = len(real)
    if n == 0:
        return {}

    # ---- 每条指令的后继 ----
    succ = [[] for _ in range(n)]
    targets = set()
    for i, ins in enumerate(real):
        op = ins.op
        if op == "BRA":
            t = label_pos[ins.args[0]]
            succ[i] = [t] if t < n else []
            targets.add(t)
        elif op == "BRAF":
            t = label_pos[ins.args[0]]
            s = []
            if t < n:
                s.append(t)
            if i + 1 < n and (i + 1) not in s:
                s.append(i + 1)
            succ[i] = s
            targets.add(t)
        elif op in _TERMINATORS:
            succ[i] = []
        else:
            succ[i] = [i + 1] if i + 1 < n else []

    # ---- 基本块：分支/终止指令之后、分支目标处切块 ----
    starts = {0}
    for i in range(n):
        op = real[i].op
        if op in ("BRA", "BRAF") or op in _TERMINATORS:
            if i + 1 < n:
                starts.add(i + 1)
    for t in targets:
        if t < n:
            starts.add(t)
    starts = sorted(starts)
    blocks = []
    for j, s in enumerate(starts):
        e = starts[j + 1] - 1 if j + 1 < len(starts) else n - 1
        blocks.append((s, e))
    block_of = [0] * n
    for bi, (s, e) in enumerate(blocks):
        for i in range(s, e + 1):
            block_of[i] = bi
    succ_block = []
    for bi, (s, e) in enumerate(blocks):
        out = []
        for t in succ[e]:
            bt = block_of[t]
            if bt not in out:
                out.append(bt)
        succ_block.append(out)

    # ---- 块级 use/def ----
    use_b = [set() for _ in blocks]
    def_b = [set() for _ in blocks]
    for bi, (s, e) in enumerate(blocks):
        ub = use_b[bi]
        db = def_b[bi]
        for i in range(s, e + 1):
            for v in real[i].srcs:
                if v.id not in db:
                    ub.add(v.id)
            for v in real[i].dst:
                db.add(v.id)

    # ---- live-in / live-out 不动点 ----
    live_in = [set() for _ in blocks]
    live_out = [set() for _ in blocks]
    changed = True
    while changed:
        changed = False
        for bi in range(len(blocks) - 1, -1, -1):
            out = set()
            for sb in succ_block[bi]:
                out |= live_in[sb]
            inp = use_b[bi] | (out - def_b[bi])
            if out != live_out[bi] or inp != live_in[bi]:
                live_out[bi] = out
                live_in[bi] = inp
                changed = True

    # ---- 活跃区间（线性覆盖，跨块按 live-in/out 扩张） ----
    start = {}
    end = {}
    names = {}
    for i, ins in enumerate(real):
        for v in list(ins.srcs) + list(ins.dst):
            vid = v.id
            names[vid] = v.name or ("v%d" % vid)
            if vid not in start:
                start[vid] = i
            end[vid] = i
    for bi, (s, e) in enumerate(blocks):
        for vid in live_in[bi]:
            start[vid] = min(start.get(vid, s), s)
        for vid in live_out[bi]:
            end[vid] = max(end.get(vid, e), e)

    # ---- 线性扫描 ----
    order = sorted(start.keys(), key=lambda vid: (start[vid], vid))
    active = []  # (end, vid, phys)，按 end 升序
    free = list(range(POOL_SIZE))
    result = {}
    for vid in order:
        s = start[vid]
        active.sort(key=lambda a: (a[0], a[1]))
        while active and active[0][0] <= s:
            _, _, phys = active.pop(0)
            free.append(phys)
        free.sort()
        if not free:
            live = ", ".join("%s[v%d]" % (names.get(a[1], "v%d" % a[1]), a[1]) for a in active)
            raise RegAllocError(
                "寄存器不足：物理池 r0-r%d 共 %d 个；当前区间 %s[v%d] [%d, %d] 无空闲寄存器；活跃: %s"
                % (POOL_SIZE - 1, POOL_SIZE, names.get(vid, "v%d" % vid), vid, s, end[vid], live)
            )
        phys = free.pop(0)
        result[vid] = phys
        active.append((end[vid], vid, phys))
    return result
