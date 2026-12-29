"""管线阶段组装：按编译期开关发射一帧渲染管线的各阶段。

缺省参数 = 完整管线（清屏→重臂→帧计数→投影→排序→逐面填充→刷新），与显式组装
fb.clear + fb.rearm + frame.frame_tick + solid.painter_loop + fb.refresh 逐字节一致。

阶段开关（编译期）：clear / rearm / tick / project / sort / cull / raster / refresh。
依赖：sort / raster 需要 project（VSCR 由投影阶段生成）。
"""
from pygen.errors import BuildError
from pygen.ir import U16, VReg

from . import fb, solid
from .frame import frame_tick, frame_read


def _check_tid(k, tid):
    if not isinstance(tid, VReg) or tid._k is not k or tid.vtype != U16:
        raise BuildError("pipeline.frame: tid 必须是本 Kernel 的 U16 VReg（k.tid()）")


def _check_bool(name, value):
    if not isinstance(value, bool):
        raise BuildError("pipeline.frame: %s 必须是 bool: %r" % (name, value))


def frame(k, tid, *, clear=True, rearm=True, tick=True,
          project=True, sort=True, cull=False, raster=True, refresh=True):
    """按开关组装一帧渲染管线。

    发射顺序：clear → rearm → tick → project → sort → raster(cull) → refresh。
    缺省值等于完整管线行为；``k.done()`` 仍由调用方负责；数据表由调用方
    ``solid.emit_tables(k)`` + ``lut.add_rotation_tables(k)`` 准备。
    """
    for name, val in (("clear", clear), ("rearm", rearm), ("tick", tick),
                      ("project", project), ("sort", sort), ("cull", cull),
                      ("raster", raster), ("refresh", refresh)):
        _check_bool(name, val)
    _check_tid(k, tid)
    if (sort or raster) and not project:
        raise BuildError("pipeline.frame: sort/raster 依赖 project（需先投影生成 VSCR）")

    if clear:
        fb.clear(k, tid)
    if rearm:
        fb.rearm(k)

    # 帧号：tick=True 自增（frame_tick 自动建表）；tick=False 且需投影时读当前帧号（先确保 FRAME 存在）
    frame_no = None
    if tick:
        frame_no = frame_tick(k, tid)
    elif project:
        if not any(d.name == "FRAME" for d in k.data_items):
            k.space("FRAME", 1)
        frame_no = frame_read(k)

    if project:
        solid.project_all(k, frame_no)
    if sort:
        solid.painter_sort(k)
    if raster:
        solid.paint_faces(k, cull=cull)
    if refresh:
        fb.refresh(k)
