"""把 Python 管线内核打包成自包含可分发产物（.hex 内存镜像 + manifest.json + SHA256SUMS）。

打包流程（强制）：
  1. 组装内核（默认 = pipeline.frame 缺省八棱锥；可传阶段开关组合）→ 汇编 → .hex
     （动态几何变体：--dynamic，内核从命令区读几何，烤入真实帧几何）
  2. **强制先过真机等价性对拍**（默认向量）——不通过则拒绝打包
  3. 实测统计（非零像素数、指令数）→ 填入 manifest 的 expected 金标
  4. 计算 .hex 的 SHA256 → SHA256SUMS（.hex 外的 manifest/SHA256SUMS 不被自检）
  5. 写入 dist/pipeline/<name>/{<name>.hex, manifest.json, SHA256SUMS}

用法:
  python build_package.py [name] [--clear] [--no-refresh] [--no-raster] [--cull] [--dynamic]

  缺省 name=spin_octa，产物写 dist/pipeline/spin_octa/。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
PY_DIR = os.path.abspath(os.path.join(PACKAGE_DIR, ".."))
RENDER3D = os.path.abspath(os.path.join(PY_DIR, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
VERIFY = os.path.join(PY_DIR, "verify")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY_DIR)
sys.path.insert(0, RENDER3D)
sys.path.insert(0, VERIFY)

from verify_hw import build_kernel, run_sim3d, run_rust, find_exe  # noqa: E402
from verify_dyngeo import project_spin, spin_faces, build_and_assemble as dyn_build_assemble  # noqa: E402
from components import solid as _solid  # noqa: E402
from components import dynamic_geo as _dg  # noqa: E402

IS_ISA = "gpu-24bit-v1"
IS_REFRESH = "0x0000 bit0 rising edge"
DEFAULT_NAME = "spin_octa"


def _octa(frame_idx):
    """动态几何的打包几何：八棱锥（CPU 投影 + 面表）。"""
    verts = project_spin(frame_idx, _solid.VERTICES)
    faces = spin_faces()
    return verts, faces


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hex_max_addr(hex_path):
    """.hex 镜像中最大地址（半字）；整行 `ADDR: w0 w1 ...` 取 base+len-1。"""
    max_addr = None
    with open(hex_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            a, _, rest = line.partition(":")
            try:
                base = int(a, 16)
            except ValueError:
                continue
            words = rest.split()
            if not words:
                continue
            end = base + len(words) - 1
            max_addr = end if max_addr is None or end > max_addr else max_addr
    return max_addr


def build_package(name, opts, dist_root=None, exe=None, force=False, dynamic=False, frame_idx=1,
                  textures=None, tex_geo=None):
    """返回 (ok, msg, pkg_dir)。

    dynamic=True：用动态几何内核（命令区烤入几何）+ verify_dyngeo 对拍；
    textures: {tex_id: [rgb565 64×64]} 纹理表（TEX_<tex_id> 连续声明）；tex_geo: (verts, faces) 自定义几何。
    其余均为静态 pipeline.frame 路径。
    """
    if dist_root is None:
        dist_root = os.path.join(REPO, "dist", "pipeline")
    exe = exe if exe is not None else find_exe()

    if dynamic:
        if tex_geo is not None:
            verts, faces = tex_geo
        else:
            verts, faces = _octa(frame_idx)
        tex_list = None
        if textures:
            tex_list = [(str(tid), words) for tid, words in sorted(textures.items(), key=lambda kv: int(str(kv[0]).split("_")[1]))]
        hexf, frame_addr, symbols = dyn_build_assemble(
            name, verts, faces, os.path.join(REPO, "work", "pkg", name),
            textures=tex_list, return_symbols=True)
        src_hex = hexf
        gen_by = "pygen v0.7 + components/dynamic_geo"
        verts_used, faces_used = verts, faces
    else:
        # 1) 组装 + 汇编
        hexf, frame_addr = build_kernel(name, **opts)
        src_hex = hexf
        gen_by = "pygen v0.7 + components/pipeline.frame"
        verts_used, faces_used = None, None

    # 2) 真机等价性对拍（强制）
    if exe is None:
        return False, "未找到 gpu.exe，无法对拍，拒绝打包（先 cargo build --release）", None
    sim_fb, instr = run_sim3d(hexf, frame_addr)
    rust = run_rust(exe, hexf, name)
    if sum(1 for v in rust.values() if v) == 0 and opts.get("refresh", True):
        return False, "Rust 帧缓冲全黑，对拍失败（不应为空，缺 REFRESH?）", None
    diff = sum(1 for k in set(sim_fb) | set(rust) if sim_fb.get(k, 0) != rust.get(k, 0))
    if diff != 0:
        return False, "对拍差异=%d（必须为 0），拒绝打包" % diff, None

    # 2.5) 镜像硬门槛：必须完全 < 0x8000（VRAM 区），否则代码落进显存 → 首帧光栅破坏指令流
    image_end = _hex_max_addr(src_hex)
    if image_end is None or image_end >= 0x8000:
        return False, "拒绝打包：镜像越过 0x8000（止于 %s），代码会落进 VRAM 并被光栅写入破坏" % (
            ("0x%04X" % image_end) if image_end is not None else "<unparseable>"), None

    # 3) 产物
    pkg_dir = os.path.join(dist_root, name)
    if os.path.exists(pkg_dir):
        if not force:
            return False, "产物目录已存在（%s；用 force=True 覆盖）" % pkg_dir, None
        shutil.rmtree(pkg_dir)
    os.makedirs(pkg_dir)
    hex_out = os.path.join(pkg_dir, name + ".hex")
    shutil.copyfile(src_hex, hex_out)

    expected = {
        "nonzero_pixels": len(sim_fb),
        "instructions": instr,
    }
    if dynamic:
        expected["n_verts"] = len(verts_used)
        expected["n_faces"] = len(faces_used)
        # 数据表地址金标（容量预留后的固定地址；运行时按此写命令区 / 上传纹理）
        names = ["CMD_HDR", "CMD_VTX", "CMD_FACE", "VSCR", "FACETAB", "FACE_TEX", "FACE_ATTR", "SCR", "FRAME"]
        expected["cmd_region"] = {
            n: "0x%04X" % symbols[n] for n in names if n in symbols
        }
        # 记录所有连续 TEX 页（TEX_1..TEX_N）：VRAM 之前紧跟 FRAME、步长 0x1000
        tex_symbols = sorted([n for n in symbols if n.startswith("TEX_") and n[4:].isdigit()],
                             key=lambda n: int(n[4:]))
        for n in tex_symbols:
            expected["cmd_region"][n] = "0x%04X" % symbols[n]
    sha = sha256_file(hex_out)
    manifest = {
        "name": name,
        "version": 1,
        "generated_by": gen_by,
        "isa": IS_ISA,
        "image": {
            "format": "hex-memory-image",
            "cfg_base": "0x0001",
            "launch_list": "0x0001",
            "entry": "0x0001",
        },
        "display": {
            "width": 256,
            "height": 128,
            "format": "RGB565",
            "addr": "0x8000 | (x<<7) | y",
            "refresh": IS_REFRESH,
        },
        "expected": expected,
        "sha256": sha,
    }
    with open(os.path.join(pkg_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")
    with open(os.path.join(pkg_dir, "SHA256SUMS"), "w", encoding="utf-8") as f:
        f.write("%s  %s\n" % (sha, name + ".hex"))

    return True, "OK %s (nonzero=%d, instr=%d)" % (pkg_dir, expected["nonzero_pixels"], instr), pkg_dir


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {}
    name = None
    if argv and not argv[0].startswith("--"):
        name = argv.pop(0)
    for a in argv:
        if a == "--clear":
            opts["clear"] = False
        elif a == "--no-refresh":
            opts["refresh"] = False
        elif a == "--no-raster":
            opts["raster"] = False
        elif a == "--cull":
            opts["cull"] = True
        elif a == "--dynamic":
            opts["_dynamic"] = True
        else:
            print("未知参数：%s" % a)
            return 2
    name = name or DEFAULT_NAME
    dynamic = opts.pop("_dynamic", False)
    ok, msg, pkg_dir = build_package(name, opts, dynamic=dynamic)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
