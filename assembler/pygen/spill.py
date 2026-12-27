"""溢出物化：把 regalloc 标记的溢出 vreg 拆成 STR + LDR（读写回 SPILL 区）。

设计约束（不变量）：
- SPILL 区按 lane 切分（NUM_LANES × SPILL_SLOTS）：lane 基址 = 区基址 + global_tid·SPILL_SLOTS，
  避免并发 lane 写同一地址（fb.clear 等按 lane 划分的值不得相互覆盖）。
- 槽位数固定为 SPILL_SLOTS（与溢出轮次无关），lane 基址链只构建一次并跨轮复用；
  槽位号由调用方（emit 循环）保证跨轮全局唯一。
- STR 紧跟在每个 def 之后（def 必经支配其使用点 ⇒ STR 随之支配使用点）。
- 每次使用点前立即 LDR（取最新值，跨循环 / 分支合流 / 首轮保序）。
- 溢出 vreg 本身只在 def 与随后的 STR 之间存活，重分配后不再充满物理池。
- 本轮引入的辅助 vreg（lane 基址链 / reload / slot 常量）全部登记进
  k._protected_vregs，防止后续轮次再溢出它们导致溢出循环发散。
"""

from .ir import Instr, U16, VReg

# 固定槽位上限：lane 基址 / SPILL .space 大小不随溢出轮次变化（溢出轮数 > 0 时复用同一块）。
SPILL_SLOTS = 32


def apply(k, spill_info):
    """就地改写 k 的 IR：溢出 vreg → STR 存 + 每个使用点前 LDR 取。

    :param spill_info: {vreg.id: 槽位号}，由 regalloc 在池耗尽时按 Poletto-Sarkar 确定。
    :returns: 新增的指令条数
    """
    if not spill_info:
        return 0
    before_vid = k._vid
    num_lanes = k.grid[0] * k.grid[1]
    # 声明 SPILL 区（.DATA）；已存在则不动
    if not any(d.name == "SPILL" for d in k.data_items):
        k.space("SPILL", num_lanes * SPILL_SLOTS)

    # —— 计算 lane 基址（幂等：只在首次溢出时构建，之后复用同一 vreg 与指令块）——
    # 用构建器按序发射；基址指令一并挪到指令流开头（所有溢出点之前必须有效）。
    if k._spill_lane_base is None:
        # 首次：构建基址块，只捕获新增的基址指令（构建后撤回），缓存复用。
        # 基址块只含 lane 基址计算所需指令，不重复原始常量 / 指令流。
        before = len(k.instrs)
        saved = list(k.instrs)
        tid = k.tid()
        bx = k.block_x()
        by = k.block_y()
        gid = (tid >> 8) + ((tid & 255) << 1) + (bx << 2) + (by << 3)
        spill_base = k.address("SPILL")
        lane_base = spill_base + gid * SPILL_SLOTS
        lane_base_instrs = k.instrs[before:]
        k.instrs = saved
        k._spill_lane_base = (lane_base_instrs, lane_base)
        # 保护 lane 基址链的全部辅助 vreg
        k._protected_vregs.update(range(before_vid, k._vid))
        original_instrs = list(k.instrs)
    else:
        # 复用时去掉上一轮 prepend 的基址块，恢复原始指令流再重写
        lane_base_instrs, lane_base = k._spill_lane_base
        original_instrs = list(k.instrs[len(lane_base_instrs):])

    def _fresh_vreg(name):
        return k._new_vreg(U16, name)

    new_instrs = list(lane_base_instrs)

    def _slot_const(slot):
        slot_vreg = _fresh_vreg("slot%d" % slot)
        ld_i = Instr("LDI", [slot_vreg, slot], (slot_vreg,))
        return ld_i, slot_vreg

    def _reload(vid):
        slot = spill_info[vid]
        ld_i, slot_vreg = _slot_const(slot)
        rv = _fresh_vreg("reload")
        ldr = Instr("LDR", [rv, lane_base, slot_vreg], (rv,), (lane_base, slot_vreg))
        k._protected_vregs.add(rv.id)
        k._protected_vregs.add(slot_vreg.id)
        return [ld_i, ldr], rv

    def _store(vid_vreg):
        vid = vid_vreg.id
        slot = spill_info[vid]
        ld_i, slot_vreg = _slot_const(slot)
        str_ins = Instr("STR", [vid_vreg, lane_base, slot_vreg], (), (vid_vreg, lane_base, slot_vreg))
        k._protected_vregs.add(slot_vreg.id)
        return [ld_i, str_ins]

    for ins in original_instrs:
        if ins.op == "LABEL":
            new_instrs.append(ins)
            continue
        # —— 识别溢出 vreg 的使用点（args 中对应 ins.srcs 的位置；不动 dst 位置 args[0]）——
        src_spilled = set()
        for v in ins.srcs:
            if isinstance(v, VReg) and v.id in spill_info:
                src_spilled.add(v.id)
        if src_spilled:
            reloads = {}
            for vid in sorted(src_spilled):
                lds, rv = _reload(vid)
                for l in lds:
                    new_instrs.append(l)
                reloads[vid] = rv
            # 替换 args 中「不是 dst 位置」的溢出 vreg
            # args[0] 为 dst（ALU/MOV/LDI/SEL/LDR/HFMA 等都把 dst 放 args[0]），
            # 但 STR 的 args[0] 是 data（无 dst）。
            dst_position = 0 if ins.op != "STR" else None
            new_args = []
            for idx, a in enumerate(ins.args):
                if isinstance(a, VReg) and a.id in reloads:
                    if dst_position is not None and idx == dst_position and a is ins.dst[0]:
                        # dst 位置（ALU/MOV 类）：保持不变（不被替换）
                        new_args.append(a)
                    else:
                        new_args.append(reloads[a.id])
                else:
                    new_args.append(a)
            # 别把 dst 替换进 args（args[0] 应与 ins.dst[0] 一致）
            if ins.op != "STR" and ins.dst and isinstance(ins.dst[0], VReg) and ins.dst[0].id in reloads:
                # dst 是溢出 vreg：保证 args[dst_position] 仍是它
                new_args[dst_position] = ins.dst[0]
            new_srcs = tuple(reloads.get(v.id, v) if isinstance(v, VReg) else v for v in ins.srcs)
            new_ins = Instr(ins.op, new_args, ins.dst, new_srcs, ins.comment)
            new_instrs.append(new_ins)
        else:
            new_instrs.append(ins)
        # —— def 之后立即 STR ——
        for v in ins.dst:
            if isinstance(v, VReg) and v.id in spill_info:
                for s_ins in _store(v):
                    new_instrs.append(s_ins)

    k.instrs = new_instrs
    # 保护本轮 apply 新增的辅助 vreg（lane 基址链 / reload / slot 常量），防止后续轮次把它们再溢出。
    k._protected_vregs.update(range(before_vid, k._vid))
    return len(new_instrs) - len(original_instrs)
