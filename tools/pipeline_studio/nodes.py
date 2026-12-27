"""节点注册表：参数校验 + pygen 代码生成。后端是参数权威。"""
import copy
import os
import sys

_ASSEMBLER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assembler"))
if _ASSEMBLER_DIR not in sys.path:
    sys.path.insert(0, _ASSEMBLER_DIR)

from pygen import Kernel  # noqa: E402
from pygen.components import fb, raster  # noqa: E402

DEFAULT_GRID = (4, 4)
DEFAULT_WARP = (2, 2)
KERNEL_TYPES = ("clear", "flat_triangle", "present")
X_MAX, Y_MAX, COLOR_MAX = 255, 127, 0xFFFF


class NodeError(Exception):
    def __init__(self, message, node_id=None, node_type=None, field=None):
        super().__init__(message)
        self.message, self.node_id, self.node_type, self.field = message, node_id, node_type, field

    def to_dict(self):
        d = {"message": self.message}
        if self.node_id is not None:
            d["nodeId"] = self.node_id
        if self.node_type is not None:
            d["type"] = self.node_type
        if self.field is not None:
            d["field"] = self.field
        return d


def kernel_name(index, node_type):
    return "pass_%02d_%s" % (index + 1, node_type)


_POINT = {"kind": "point", "xmax": X_MAX, "ymax": Y_MAX}
_NODE_DEFS = {
    "clear": {
        "title": "清屏 Clear",
        "description": "16 线程协作把整张帧缓冲写 0，结束后 SYNC。",
        "params": {},
        "rule": None,
    },
    "flat_triangle": {
        "title": "平直三角形 Flat Triangle",
        "description": "按顶点 y 排序后用 fp16 边插值逐行填充，单色 RGB565。",
        "params": {
            "v0": {**_POINT, "default": [32, 110]},
            "v1": {**_POINT, "default": [224, 110]},
            "v2": {**_POINT, "default": [128, 16]},
            "color": {"kind": "int", "min": 0, "max": COLOR_MAX, "default": 0x07E0},
        },
        "rule": None,
    },
    "present": {
        "title": "上屏 Refresh",
        "description": "写控制端口 0x0000 = 1 触发刷新；不改变帧缓冲像素。只能放在链尾。",
        "params": {},
        "rule": "只能位于管线末尾（上屏必须是最后一个 pass）。",
    },
}

EXAMPLE_PIPELINE = {
    "version": 1,
    "nodes": [
        {"id": "n_clear_1", "type": "clear", "params": {}},
        {"id": "n_tri_1", "type": "flat_triangle",
         "params": {"v0": [32, 110], "v1": [224, 110], "v2": [128, 16], "color": 0x07E0}},
        {"id": "n_present_1", "type": "present", "params": {}},
    ],
}


def palette():
    out = []
    for typ, spec in _NODE_DEFS.items():
        params = []
        for name, pspec in spec["params"].items():
            item = {"name": name}
            for key in ("kind", "default", "min", "max", "xmax", "ymax"):
                if key in pspec:
                    item[key] = copy.deepcopy(pspec[key])
            params.append(item)
        out.append({"type": typ, "title": spec["title"], "description": spec["description"],
                    "params": params, "rule": spec["rule"]})
    return {"nodes": out}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _check_param(node_id, typ, name, spec, value):
    if spec["kind"] == "point":
        msg = "顶点 %s 必须是 [x, y]，x 为 0..%d、y 为 0..%d 的整数" % (name, spec["xmax"], spec["ymax"])
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise NodeError(msg, node_id, typ, name)
        x, y = value
        if not (_is_int(x) and _is_int(y)):
            raise NodeError(msg, node_id, typ, name)
        if not (0 <= x <= spec["xmax"] and 0 <= y <= spec["ymax"]):
            raise NodeError(msg, node_id, typ, name)
        return [x, y]
    msg = "参数 %s 必须是 %d..%d 的整数" % (name, spec["min"], spec["max"])
    if not _is_int(value) or not (spec["min"] <= value <= spec["max"]):
        raise NodeError(msg, node_id, typ, name)
    return value


def validate_pipeline(doc):
    """校验管线文档，返回规范化的节点列表（补全缺省参数）。"""
    if not isinstance(doc, dict):
        raise NodeError("管线必须是 JSON 对象")
    if doc.get("version") != 1:
        raise NodeError("不支持的管线版本（仅支持 version: 1）")
    raw_nodes = doc.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise NodeError("管线为空：至少需要一个节点")
    out = []
    for i, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            raise NodeError("第 %d 个节点必须是对象" % (i + 1))
        typ = raw.get("type")
        if typ not in _NODE_DEFS:
            raise NodeError("未知节点类型: %r" % (typ,), raw.get("id") if isinstance(raw.get("id"), str) else None, None)
        node_id = raw.get("id")
        if not isinstance(node_id, str) or not node_id:
            node_id = "node_%d" % (i + 1)
        params = raw.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise NodeError("params 必须是对象", node_id, typ)
        spec = _NODE_DEFS[typ]
        norm = {}
        for name, pspec in spec["params"].items():
            value = params[name] if name in params else copy.deepcopy(pspec["default"])
            norm[name] = _check_param(node_id, typ, name, pspec, value)
        if typ == "present" and i != len(raw_nodes) - 1:
            raise NodeError("上屏节点只能位于管线末尾", node_id, typ)
        out.append({"id": node_id, "type": typ, "params": norm})
    return out


def generate_pipeline(nodes_list):
    """按链顺序生成 pygen Kernel 列表（已串好 next_kernel 并追加 DONE）。"""
    names = [kernel_name(i, n["type"]) for i, n in enumerate(nodes_list)]
    kernels = []
    for i, n in enumerate(nodes_list):
        k = Kernel(names[i], grid=DEFAULT_GRID, warp=DEFAULT_WARP,
                   next_kernel=names[i + 1] if i + 1 < len(names) else None)
        if n["type"] == "clear":
            fb.clear(k, k.tid())
        elif n["type"] == "flat_triangle":
            p = n["params"]
            raster.flat_triangle(k, tuple(p["v0"]), tuple(p["v1"]), tuple(p["v2"]), p["color"])
        elif n["type"] == "present":
            fb.refresh(k)
        else:
            raise NodeError("未知节点类型: %r" % (n["type"],), n.get("id"), n.get("type"))
        k.done()
        kernels.append(k)
    return kernels
