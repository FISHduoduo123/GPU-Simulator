"""线性扫描寄存器分配：虚拟寄存器 → r0..r15（16 个，与手写 render3d 内核一致）。

``allocate(k)`` 在池耗尽时抛 RegAllocError（默认严格模式）。
``allocate(k, allow_spill=True)`` 改为按 Poletto-Sarkar 启发式（活跃区间最久者就地溢出）
把溢出的 vreg 标记成待溢出（不分配物理寄存器），返回 ``(regmap, spill_info)``；
``spill_info`` 为 {vreg.id: 槽位号}，交给 :mod:`pygen.spill` 物化（STR/LDR + 换入换出寄存器）。
"""

from .errors import RegAllocError

POOL_SIZE = 16
_TERMINATORS = ("DONE", "DONEF", "HLT", "HLTF", "RET", "REA")


def allocate(k, allow_spill=False, slot_offset=0):
    """对 Kernel 的扁平 IR 做 CFG 活跃分析 + 线性扫描。

    返回 ``regmap``（vreg.id → 物理寄存器号）；allow_spill=True 时返回
    ``(regmap, spill_info)``，spill_info 为 {vreg.id: 槽位号}（溢出 vreg 不在 regmap 中）。
    """
    real = []
    label_pos = {}
    for ins in k.instrs:
        if ins.op == "LABEL":
            label_pos[ins.args[0]] = len(real)
        else:
            real.append(ins)
    n = len(real)
    if n == 0:
        return ({}, {}) if allow_spill else {}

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

    # ---- 活跃区间（精确逐指令 liveness） ----
    # live_before[i] = 指令 i 之前仍存活（即将在 i 之后、且在重新定义前被使用）的值集。
    live_before = [set() for _ in range(n)]
    # 不动点：循环（含回边）需要多轮倒序传播才能稳定。
    changed = True
    while changed:
        changed = False
        for i in range(n - 1, -1, -1):
            uses = set()
            defs = set()
            for v in real[i].srcs:
                uses.add(v.id)
            for v in real[i].dst:
                defs.add(v.id)
            out = set()
            for j in succ[i]:
                if j < n:
                    out |= live_before[j]
            new = (uses | out) - defs
            if new != live_before[i]:
                live_before[i] = new
                changed = True
    # 对每个 v：start = 首个 live 或定义点；end = 最后一个 live 点
    start = {}
    end = {}
    names = {}
    for i in range(n):
        for v in real[i].dst:
            names[v.id] = v.name or ("v%d" % v.id)
        for v in real[i].srcs:
            names[v.id] = v.name or ("v%d" % v.id)
    for i in range(n):
        for v in real[i].dst:
            vid = v.id
            if vid not in start:
                start[vid] = i
        for vid in live_before[i]:
            if vid not in start:
                start[vid] = i
            end[vid] = i
    # dead 值（定义了但从未 live）：区间收缩到 [def, def]
    for vid, s0 in list(start.items()):
        if vid not in end:
            end[vid] = s0

    # ---- 线性扫描 ----
    order = sorted(start.keys(), key=lambda vid: (start[vid], vid))
    active = []  # (end, vid, phys)，按 end 升序
    free = list(range(POOL_SIZE))
    result = {}
    spill_info = {}   # vreg.id -> 槽位号（溢出）
    next_slot = 0
    for vid in order:
        s = start[vid]
        active.sort(key=lambda a: (a[0], a[1]))
        while active and active[0][0] <= s:
            _, _, phys = active.pop(0)
            free.append(phys)
        free.sort()
        if not free:
            live = ", ".join("%s[v%d]" % (names.get(a[1], "v%d" % a[1]), a[1]) for a in active)
            if not allow_spill:
                raise RegAllocError(
                    "寄存器不足：物理池 r0-r%d 共 %d 个；当前区间 %s[v%d] [%d, %d] 无空闲寄存器；活跃: %s"
                    % (POOL_SIZE - 1, POOL_SIZE, names.get(vid, "v%d" % vid), vid, s, end[vid], live)
                )
            # Poletto-Sarkar：溢出活跃集合中最久者（其 start 小、end 大）
            # —— 它最不可能很快用到，溢出它收益最大。
            # 受保护的 vreg（溢出物化引入的辅助寄存器）绝不再被溢出。
            protected = getattr(k, "_protected_vregs", set())
            cand = None
            if vid not in protected:
                cand = (end[vid], vid, None)
            for a_end, a_vid, a_phys in active:
                if a_vid in protected:
                    continue
                if cand is None or a_end > cand[0]:
                    cand = (a_end, a_vid, a_phys)
            if cand is None:
                live = ", ".join("%s[v%d]" % (names.get(a[1], "v%d" % a[1]), a[1]) for a in active)
                raise RegAllocError(
                    "寄存器不足且无可溢出的非保护 vreg：当前区间 %s[v%d] [%d, %d]；活跃: %s"
                    % (names.get(vid, "v%d" % vid), vid, s, end[vid], live)
                )
            spill_vid, spill_phys = cand[1], cand[2]
            spill_info[spill_vid] = slot_offset + next_slot
            next_slot += 1
            if spill_phys is not None:  # 已经分配的活跃 vreg：释放其物理寄存器并从 result 移除
                active = [a for a in active if a[1] != spill_vid]
                result.pop(spill_vid, None)
                free.append(spill_phys)
                free.sort()
            # spill_vid 不分配物理寄存器；其它活跃 vreg 继续分配
            if spill_vid == vid:
                continue
        phys = free.pop(0)
        result[vid] = phys
        active.append((end[vid], vid, phys))
    if allow_spill:
        return result, spill_info
    return result
