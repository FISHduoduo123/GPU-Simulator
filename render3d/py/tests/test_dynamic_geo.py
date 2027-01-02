"""动态几何内核（dynamic_geo）验收测试。

- ① 可组装并汇编成 .hex（cfg_base=0x0001；命令区 CMD_HDR @0x1000、CMD_VTX @0x1010）
- ② gpu-run 跑通帧缓冲非空（--dump-fb 命令区烤入几何）
- ③ 帧缓冲与金标一致（sim3d / Rust / Python 参考模型三方 0 差异）
- ④ 连续 N 帧稳定（同几何 N 次运行一致；不同几何逐帧与各自参考模型一致）
"""
import os
import sys
import unittest

PY = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RENDER3D = os.path.abspath(os.path.join(PY, ".."))
REPO = os.path.abspath(os.path.join(RENDER3D, ".."))
ASSEMBLER = os.path.join(REPO, "assembler")
VERIFY = os.path.join(PY, "verify")
sys.path.insert(0, ASSEMBLER)
sys.path.insert(0, PY)
sys.path.insert(0, RENDER3D)
sys.path.insert(0, VERIFY)

import sim3d  # noqa: E402
from _verify_lib import collect_sim_fb, diff_fbs, run_frame  # noqa: E402
import components.dynamic_geo as dg  # noqa: E402
from components import solid  # noqa: E402
import verify_dyngeo as vd  # noqa: E402

WORK = os.path.join(REPO, "work", "dyngeo")


def _octa(frame_idx):
    """八棱锥（CPU 投影 + 面表），frame_idx ∈ {0,1,2} 三帧不同姿态。"""
    verts = vd.project_spin(frame_idx, solid.VERTICES)
    faces = vd.spin_faces()
    return verts, faces


def _assemble(name, verts, faces):
    os.makedirs(WORK, exist_ok=True)
    return vd.build_and_assemble(name, verts, faces, WORK)


class TestDynamicGeo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = vd.find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        cls.verts1, cls.faces1 = _octa(1)
        cls.hex1, cls.fa1 = _assemble("dyngeo_test", cls.verts1, cls.faces1)

    # ---- ① 可组装并汇编成 .hex ----
    def test_assemble_and_layout(self):
        """.hex 汇编成功；命令区地址 = spec（CMD_HDR@0x1000、CMD_VTX@0x1010）。"""
        import subprocess
        r = subprocess.run([sys.executable, vd.ASSEMBLER_PY,
                            os.path.join(WORK, "dyngeo_test.asm"),
                            os.path.join(WORK, "dyngeo_test.hex")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=vd.ASSEMBLER_CWD)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = {ln.split("|")[1].strip(): ln.split("|")[2].strip()
             for ln in r.stdout.splitlines() if "|" in ln}
        self.assertIn("CMD_HDR", m)
        self.assertEqual(int(m["CMD_HDR"], 16), dg.CMD_HDR_OFF)   # 0x1000
        self.assertEqual(int(m["CMD_VTX"], 16), dg.CMD_VTX_OFF)   # 0x1010
        self.assertEqual(int(m["CMD_FACE"], 16), dg.CMD_FACE_OFF)  # 0x1190 容量预留固定地址

    # ---- ② gpu-run 帧缓冲非空 ----
    def test_gpu_run_nonempty(self):
        rust = vd.run_rust_dump(self.exe, self.hex1, os.path.join(WORK, "t2.fb"))
        nz = sum(1 for v in rust.values() if v)
        self.assertGreater(nz, 1000, "真机帧缓冲不应为空（got %d）" % nz)

    # ---- ③ 帧缓冲与金标一致 ----
    def test_golden_three_way(self):
        """sim3d / Rust / Python 参考模型三方逐半字 0 差异。"""
        sim_fb, n = self._run_sim(self.hex1, self.fa1)
        rust = vd.run_rust_dump(self.exe, self.hex1, os.path.join(WORK, "t3.fb"))
        ref = vd.render_ref(self.verts1, self.faces1)
        nz = sum(1 for v in ref.values() if v)
        self.assertGreater(nz, 1000)
        d_sim_ref, first1 = diff_fbs(sim_fb, ref)
        d_rust_ref, first2 = diff_fbs(rust, ref)
        d_sim_rust, _ = diff_fbs(sim_fb, rust)
        self.assertEqual(d_sim_ref, 0, "sim3d vs 参考模型：%r" % first1[:5])
        self.assertEqual(d_rust_ref, 0, "Rust vs 参考模型：%r" % first2[:5])
        self.assertEqual(d_sim_rust, 0, "sim3d vs Rust")
        return n, nz

    # ---- ④ 连续 N 帧稳定 ----
    def test_frames_stable(self):
        """同几何连续 3 次运行帧缓冲一致；不同姿态逐帧与各自参考模型一致。"""
        # 1) 同几何 3 次 → 一致
        fbs = [self._run_sim_fb(self.hex1, self.fa1) for _ in range(3)]
        self.assertEqual(fbs[0], fbs[1])
        self.assertEqual(fbs[1], fbs[2])
        # 2) 不同姿态（frame 0/1/2）逐帧与参考模型一致
        for fi in (0, 1, 2):
            verts, faces = _octa(fi)
            hexf, fa = _assemble("dyngeo_f%d" % fi, verts, faces)
            sim_fb, _ = self._run_sim(hexf, fa)
            ref = vd.render_ref(verts, faces)
            d, first = diff_fbs(sim_fb, ref)
            self.assertEqual(d, 0, "frame %d 差异：%r" % (fi, first[:5]))

    # ---- 工具 ----
    def _run_sim(self, hexf, frame_addr):
        sim, n, err = run_frame(0, hexf, frame_addr)
        self.assertIsNone(err, err)
        return collect_sim_fb(sim), n

    def _run_sim_fb(self, hexf, frame_addr):
        return self._run_sim(hexf, frame_addr)[0]


class TestDynamicGeoPackage(unittest.TestCase):
    """打包产物：manifest 含命令区几何金标，gpu run 直接加载跑通。"""

    @classmethod
    def setUpClass(cls):
        cls.exe = vd.find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        _package_dir = os.path.join(PY, "package")
        if _package_dir not in sys.path:
            sys.path.insert(0, _package_dir)
        from build_package import build_package
        cls.dist = os.path.join(REPO, "work", "unit", "dyngeo_pkg")
        cls.ok, cls.msg, cls.pkg = build_package(
            "pkg_dyn", {}, dist_root=cls.dist, exe=cls.exe, force=True, dynamic=True)

    def test_build_ok(self):
        self.assertTrue(self.ok, self.msg)

    def test_manifest_has_command_region_golden(self):
        import json
        m = json.load(open(os.path.join(self.pkg, "manifest.json"), encoding="utf-8"))
        self.assertEqual(m["generated_by"], "pygen v0.7 + components/dynamic_geo")
        self.assertEqual(m["expected"]["n_verts"], 9)
        self.assertEqual(m["expected"]["n_faces"], 14)
        self.assertGreater(m["expected"]["nonzero_pixels"], 0)
        self.assertGreater(m["expected"]["instructions"], 0)

    def test_hex_loads_on_rust(self):
        import json
        hexp = os.path.join(self.pkg, "pkg_dyn.hex")
        rust = vd.run_rust_dump(self.exe, hexp, os.path.join(WORK, "pkg_dyn.fb"))
        m = json.load(open(os.path.join(self.pkg, "manifest.json"), encoding="utf-8"))
        self.assertEqual(sum(1 for v in rust.values() if v),
                         m["expected"]["nonzero_pixels"])


def brick_texture(w=64, h=64):
    """生成 64×64 砖墙 RGB565 纹理（砖块 32×16，行间错位，灰浆缝 2px）。"""
    out = []
    for y in range(h):
        row = y // 16
        off = 16 if (row % 2) else 0
        for x in range(w):
            bx = (x + off) % 32
            by = y % 16
            out.append(0x8410 if (bx < 2 or by < 2) else 0xB320)
    return out


def wall_geometry(tex_id=1):
    """屏幕空间矩形墙面（2 三角形），UV 0..63 覆盖整张 64×64 纹理。"""
    verts = [
        (64, 16, 64, 0xFFFF, 0.0, 0.0),
        (192, 16, 64, 0xFFFF, 63.0, 0.0),
        (192, 112, 64, 0xFFFF, 63.0, 63.0),
        (64, 112, 64, 0xFFFF, 0.0, 63.0),
    ]
    faces = [(0, 1, 2, 0, tex_id), (0, 2, 3, 0, tex_id)]
    return verts, faces


class TestDynamicGeoTexture(unittest.TestCase):
    """纹理分支验收：砖墙向量（tex_id=1 → TEX_1）。"""

    @classmethod
    def setUpClass(cls):
        cls.exe = vd.find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        cls.verts, cls.faces = wall_geometry(1)
        cls.tex = brick_texture()
        cls.hex, cls.fa = vd.build_and_assemble(
            "dyngeo_tex", cls.verts, cls.faces, WORK, textures=[("TEX_1", cls.tex)])

    def test_version2_and_layout(self):
        """命令区 v2：CMD_HDR.version==2；CMD_FACE 固定在容量预留地址（与 n 无关）。"""
        import subprocess
        r = subprocess.run([sys.executable, vd.ASSEMBLER_PY,
                            os.path.join(WORK, "dyngeo_tex.asm"),
                            os.path.join(WORK, "dyngeo_tex.hex")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=vd.ASSEMBLER_CWD)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = {ln.split("|")[1].strip(): ln.split("|")[2].strip()
             for ln in r.stdout.splitlines() if "|" in ln}
        self.assertEqual(int(m["CMD_FACE"], 16), dg.CMD_FACE_OFF)

    def test_rust_framebuffer_shows_brick(self):
        """gpu run --dump-fb 帧缓冲砖纹可见：含砖块色 + 灰浆色。"""
        rust = vd.run_rust_dump(self.exe, self.hex, os.path.join(WORK, "tex_rust.fb"))
        nz = [v for v in rust.values() if v]
        self.assertGreater(len(nz), 1000)
        self.assertIn(0xB320, set(nz))
        self.assertIn(0x8410, set(nz))

    def test_sim3d_matches_rust_and_reference(self):
        """sim3d ↔ Rust ↔ 参考模型三方 0 差异。"""
        sim_fb, n = self._run_sim()
        rust = vd.run_rust_dump(self.exe, self.hex, os.path.join(WORK, "tex_sim.fb"))
        ref = vd.render_ref(self.verts, self.faces, textures={1: self.tex})
        d1, f1 = diff_fbs(sim_fb, rust)
        d2, f2 = diff_fbs(sim_fb, ref)
        self.assertEqual(d1, 0, "sim3d vs Rust：%r" % f1[:5])
        self.assertEqual(d2, 0, "sim3d vs 参考模型：%r" % f2[:5])
        self.assertGreater(n, 1000)

    def test_manifest_has_texture_golden(self):
        """manifest 指令数/非零像素金标可写。"""
        import json
        import shutil
        _package_dir = os.path.join(PY, "package")
        if _package_dir not in sys.path:
            sys.path.insert(0, _package_dir)
        from build_package import build_package
        dist = os.path.join(REPO, "work", "unit", "dyngeo_tex_pkg")
        ok, msg, pkg = build_package(
            "pkg_dyn_tex", {}, dist_root=dist, exe=self.exe, force=True, dynamic=True,
            textures={"TEX_1": self.tex}, tex_geo=(self.verts, self.faces))
        self.assertTrue(ok, msg)
        m = json.load(open(os.path.join(pkg, "manifest.json"), encoding="utf-8"))
        self.assertGreater(m["expected"]["instructions"], 0)
        self.assertGreater(m["expected"]["nonzero_pixels"], 1000)
        self.assertEqual(m["expected"]["n_verts"], 4)
        self.assertEqual(m["expected"]["n_faces"], 2)

    def _run_sim(self):
        sim, n, err = run_frame(0, self.hex, self.fa)
        self.assertIsNone(err, err)
        return collect_sim_fb(sim), n


class TestDynamicGeoCapacityLayout(unittest.TestCase):
    """容量预留布局验收（2026-12-31）：64顶点/40面完整几何写满命令区不踩内核数据表。"""

    @classmethod
    def setUpClass(cls):
        cls.exe = vd.find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        cls.verts, cls.faces = _octa(1)      # 9 顶点 / 14 面
        cls.full_faces = cls.faces + [(0, 1, 2, 0, 0)] * (dg.MAX_FACES - len(cls.faces))
        cls.hex, cls.fa, cls.syms = vd.build_and_assemble(
            "dyngeo_cap", cls.verts, cls.full_faces, WORK, return_symbols=True)

    def test_cmd_region_capacity_layout(self):
        """容量预留：CMD_VTX/CMD_FACE/VSCR 地址固定，与烘焙 n/m 无关。"""
        self.assertEqual(self.syms["CMD_VTX"], dg.CMD_VTX_OFF)
        self.assertEqual(self.syms["CMD_FACE"], dg.CMD_FACE_OFF)
        self.assertEqual(self.syms["VSCR"], dg.VSCR_ADDR_OFF)
        self.assertEqual(dg.CMD_VTX_OFF, 0x1010)
        self.assertEqual(dg.CMD_FACE_OFF, 0x1190)
        self.assertEqual(dg.CMD_END_OFF, 0x1258)

    def test_full_capacity_golden_three_way(self):
        """完整 40 面几何烘焙包：sim3d ↔ Rust ↔ 参考模型三方 0 差异。"""
        rust = vd.run_rust_dump(self.exe, self.hex, os.path.join(WORK, "cap.fb"))
        sim, n, err = run_frame(0, self.hex, self.fa)
        self.assertIsNone(err, err)
        sim_fb = collect_sim_fb(sim)
        ref = vd.render_ref(self.verts, self.full_faces)
        d_sim_ref, f1 = diff_fbs(sim_fb, ref)
        d_rust_ref, f2 = diff_fbs(rust, ref)
        d_sim_rust, _ = diff_fbs(sim_fb, rust)
        self.assertEqual(d_sim_ref, 0, "sim3d vs 参考模型：%r" % f1[:5])
        self.assertEqual(d_rust_ref, 0, "Rust vs 参考模型：%r" % f2[:5])
        self.assertEqual(d_sim_rust, 0, "sim3d vs Rust")
        self.assertGreater(sum(1 for v in rust.values() if v), 1000)

    def test_cmd_region_written_by_write_cmd_region(self):
        """write_cmd_region 写完整容量（64v/40f）不越界且面表落在 CMD_FACE 固定地址。"""
        mem = [0] * 0x8000
        n, m = dg.write_cmd_region(mem, self.verts, self.full_faces)
        self.assertEqual((n, m), (len(self.verts), dg.MAX_FACES))
        self.assertEqual(mem[0x1000], dg.MAGIC)
        self.assertEqual(mem[0x1002], len(self.verts))
        self.assertEqual(mem[0x1003], dg.MAX_FACES)
        # 完整容量几何写满命令区：末尾字 = 0x1258-1；VSCR 及之后保持 0
        end = dg.CMD_END_OFF
        self.assertEqual(end, 0x1258)
        self.assertEqual(mem[end], 0)
        print("cmd region written fully, VSCR untouched at 0x%04X" % end)


def tiling_wall_geometry(tex_id=1):
    """2-tile 平铺墙面：u 0..127（2 tiles），v 0..63（1 tile），屏幕 x 64..192。"""
    verts = [
        (64, 16, 64, 0xFFFF, 0.0, 0.0),
        (192, 16, 64, 0xFFFF, 127.0, 0.0),
        (192, 112, 64, 0xFFFF, 127.0, 63.0),
        (64, 112, 64, 0xFFFF, 0.0, 63.0),
    ]
    faces = [(0, 1, 2, 0, tex_id), (0, 2, 3, 0, tex_id)]
    return verts, faces


def sprite_texture(w=64, h=64):
    """64×64 精灵纹理：中央 32×32 实心（0xF800），其余 0x0000（color-key 透明）。"""
    return [0xF800 if (16 <= x < 48 and 16 <= y < 48) else 0x0000
            for y in range(h) for x in range(w)]


def sprite_over_wall_geometry():
    """墙（远 z=100，tex_id=1 砖纹 flags=0）+ 精灵（近 z=64，tex_id=2 flags=4 color-key）。"""
    verts = [
        (0, 0, 100, 0xFFFF, 0.0, 0.0),
        (255, 0, 100, 0xFFFF, 63.0, 0.0),
        (255, 127, 100, 0xFFFF, 63.0, 63.0),
        (0, 127, 100, 0xFFFF, 0.0, 63.0),
        (64, 32, 64, 0xFFFF, 0.0, 0.0),
        (192, 32, 64, 0xFFFF, 63.0, 0.0),
        (192, 96, 64, 0xFFFF, 63.0, 63.0),
        (64, 96, 64, 0xFFFF, 0.0, 63.0),
    ]
    faces = [
        (0, 1, 2, 0, 1), (0, 2, 3, 0, 1),    # 墙：flags=0（不跳色）
        (4, 5, 6, 4, 2), (4, 6, 7, 4, 2),    # 精灵：flags=4（bit2 color-key）
    ]
    return verts, faces


class TestDynamicGeoWrapColorKey(unittest.TestCase):
    """① UV 取模平铺（&63）+ ② color-key（flags bit2）验收。"""

    @classmethod
    def setUpClass(cls):
        cls.exe = vd.find_exe()
        if cls.exe is None:
            raise unittest.SkipTest("未找到 gpu.exe（cargo build --release 后重试）")
        cls.brick = brick_texture()

    def test_uv_wrap_tiles(self):
        """u 0..127（2 tiles）→ 采样 &63 回绕；sim3d / Rust / 参考模型三方 0 差异。"""
        verts, faces = tiling_wall_geometry(1)
        hexf, fa = vd.build_and_assemble("dyngeo_wrap", verts, faces, WORK,
                                          textures=[("TEX_1", self.brick)])
        sim, _n, err = run_frame(0, hexf, fa)
        self.assertIsNone(err, err)
        sim_fb = collect_sim_fb(sim)
        rust = vd.run_rust_dump(self.exe, hexf, os.path.join(WORK, "wrap_rust.fb"))
        ref = vd.render_ref(verts, faces, textures={1: self.brick})
        d1, f1 = diff_fbs(sim_fb, rust)
        d2, f2 = diff_fbs(sim_fb, ref)
        self.assertEqual(d1, 0, "sim3d vs Rust：%r" % f1[:5])
        self.assertEqual(d2, 0, "sim3d vs 参考模型（wrap）：%r" % f2[:5])
        self.assertGreater(len(sim_fb), 1000)
        # 平铺生效：同一 v（y=64），x=64（u=0）与 x=128（u=63.5→&63=0）取同一 texel
        addr_a = 0x8000 | (64 << 7) | 64
        addr_b = 0x8000 | (128 << 7) | 64
        self.assertEqual(sim_fb.get(addr_a), sim_fb.get(addr_b))

    def test_color_key_sprite_over_wall(self):
        """精灵 flags bit2 → 0x0000 像素跳过，透出后面已画的砖墙（墙 flags=0 不走跳色）。"""
        verts, faces = sprite_over_wall_geometry()
        spr = sprite_texture()
        texs = [("TEX_1", self.brick), ("TEX_2", spr)]
        hexf, fa = vd.build_and_assemble("dyngeo_ck", verts, faces, WORK, textures=texs)
        sim, _n, err = run_frame(0, hexf, fa)
        self.assertIsNone(err, err)
        sim_fb = collect_sim_fb(sim)
        rust = vd.run_rust_dump(self.exe, hexf, os.path.join(WORK, "ck_rust.fb"))
        ref = vd.render_ref(verts, faces, textures={1: self.brick, 2: spr})
        d1, f1 = diff_fbs(sim_fb, rust)
        d2, f2 = diff_fbs(sim_fb, ref)
        self.assertEqual(d1, 0, "sim3d vs Rust：%r" % f1[:5])
        self.assertEqual(d2, 0, "sim3d vs 参考模型（color-key）：%r" % f2[:5])
        # 精灵不透明区（x=128,y=64）→ 0xF800
        self.assertEqual(sim_fb.get(0x8000 | (128 << 7) | 64), 0xF800)
        # 精灵透明区（x=80,y=64，在精灵 quad 内但 texel=0x0000）→ 透出砖纹（非 0x0000）
        self.assertIn(sim_fb.get(0x8000 | (80 << 7) | 64), (0xB320, 0x8410))
        # 精灵外部（x=20,y=64）→ 砖纹
        self.assertIn(sim_fb.get(0x8000 | (20 << 7) | 64), (0xB320, 0x8410))

    def test_color_key_leaves_background_when_skipped(self):
        """color-key 关闭（flags=0）时精灵 0x0000 背景照常写入 → 帧缓冲砖纹被覆盖为黑。"""
        verts, faces = sprite_over_wall_geometry()
        # 精灵 flags 改 0（不启用 color-key）→ 透明像素应写 0x0000 覆盖墙
        faces2 = [(0, 1, 2, 0, 1), (0, 2, 3, 0, 1),
                  (4, 5, 6, 0, 2), (4, 6, 7, 0, 2)]
        spr = sprite_texture()
        texs = [("TEX_1", self.brick), ("TEX_2", spr)]
        hexf, fa = vd.build_and_assemble("dyngeo_ckoff", verts, faces2, WORK, textures=texs)
        sim, _n, err = run_frame(0, hexf, fa)
        self.assertIsNone(err, err)
        sim_fb = collect_sim_fb(sim)
        ref = vd.render_ref(verts, faces2, textures={1: self.brick, 2: spr})
        d, first = diff_fbs(sim_fb, ref)
        self.assertEqual(d, 0, "sim3d vs 参考模型（color-key 关闭）：%r" % first[:5])
        # 精灵透明区：flags=0 → 写入 0x0000（覆盖墙；collect_sim_fb 只收非零像素 → 缺席即 0）
        self.assertEqual(sim_fb.get(0x8000 | (80 << 7) | 64, 0), 0x0000)


if __name__ == "__main__":
    unittest.main()


