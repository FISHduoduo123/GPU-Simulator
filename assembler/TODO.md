# 汇编编译器（assembler/）待办

> 维护：本会话接手（原「另一会话」，见 docs/open_items.md E4）
> 最近更新：2026-12-24
> 标记：☐ 待办 ／ ⏳ 等用户裁定/验证 ／ ✅ 已完成
> 本文件是编译器专属待办；项目级总表见 `docs/open_items.md`，演进见 `docs/CHANGELOG.md`。

## 已完成（供追溯）

- ✅ 2026-12-09：镜像基址 0 → **地址 1**（地址 0 保留、填 0，原因：留作其他设备控制映射）
  - 启动列表、`.data`、g_* 运行时数据、`.text` 全部后移 1 字；保留区进布局报告
  - Rust（`src/main.rs`）与 Python（`py/assembler.py`）双实现同步；`cargo check` ✅ / `py_compile` ✅
  - 文档：README.md §2.2/§3/§5/§6/§8、docs/CHANGELOG.md、docs/open_items.md（pending 列在下）
  - 已提交并推送 `dc57d83`（`main`）

## 已完成（续）

- ✅ 2026-12-10：Python 汇编器宏局部标签展开修复——`uniquify_labels` 原先只重命名**同行定义的**标签、不重命名跨行引用，导致 `BRAF EDGE_DONE 1` 在 `EDGE_DONE__N` 实例化后残留原名、被当数字解析报「非法数字: EDGE」。修复：按宏一次性计算局部标签集并对全宏体统一重命名（`macro_local_labels`）。验证：spin.asm / tetra.asm / bresenham.asm / display_test.asm 全部编译通过，且 spin/tetra 输出与 Rust 版**逐字节一致**。
- ✅ 2026-12-10：cfg-base 方向裁决（见下「裁决记录」）。
- ✅ 2026-12-10：**镜像布局第三改：启动列表区前移到镜像头**——地址 1 起依次排列各 kernel 的 6 半字启动列表（`kernelK` 位于 `1 + 6K`），随后才是全局 `.DATA`，再为各 kernel 局部静态区 → 指令区。cfg-base 恒为 1。Rust/Python 双实现同步；`cargo check` ✅ / `py_compile` ✅；README §2.2/§2.6/§3/§5/§8 同步；集成测试硬编码地址再次更新（`launch_list_per_kernel` 等）。**旧 `.hex` 全部失效，需重汇编**。

## 裁决记录（2026-12-10，与 render3d 会话对齐）

**cfg-base 问题最终裁决 = 方案 (b)：启动列表前移到镜像头，cfg-base 恒为 1。** ——已实施（见「已完成（续）」最新条目）。

- 过程：用户先提「整体偏移 1 地址」→ 说明偏移改变不了「启动列表落点 = 0x0001 + .DATA 长度」的事实 → 用户明确选择方案 (b)（两次确认选择同一选项；并补充：多个 kernel 的多个启动列表依次排在地址 1 起）。
- 落实形态：镜像 = 地址 0 保留（填 0）→ 各 kernel 启动列表依次排在 0x0001 起（共 N×6 半字）→ 全局 `.DATA` → 各 kernel 局部静态区 → 各 kernel 指令区。`--cfg-base 1` 恒成立，不再随 `.DATA` 长度漂移。
- 原裁决（方案 (a) 布局不动 + 文档改「以输出表为准」）作废。
- GPU 默认 `--cfg-base 1`（0c5749f，GPU 会话改）：重排后默认值与新布局一致，保留。
- 连带影响（多为 GPU/render3d 会话文件，本会话不擅自动手）：
  - 所有 `.hex`（examples/*.hex、render3d/*.hex、display_test/bresenham 等）都是旧布局产物，必须重汇编后才与新布局一致；render3d 的 `.hex` 由该会话重新生成并复核模拟器启动方式。
  - `render3d/README.md` 的 `--cfg-base 0x000C`、`render3d/DISPLAY_PORT.md` 末句「启动一律 --cfg-base 1」等表述：重排后「恒为 1」成立，但具体数值/措辞请该会话统一复核。
  - 根 README / `packaging/README.md` / `docs/CHANGELOG.md` 中「与汇编器镜像布局（0 占位）一致」类措辞需随新布局复核。

## A. ⏳ 待用户验证 / 重新生成

- ⏳ **`cargo test` 待用户亲自跑**（项目规矩：用户亲自跑测试）。集成测试已按新布局更新：
  `kernel_local_data_before_instr`（g@7）/ `addr_calc_halfword`（mat_A=7、mat_C=11，指令区地址不变）/ `launch_list_per_kernel`（启动列表 @1/@7，数据 @13，指令 @17/@21，共 25 半字）/ `unconfigured_kernel_still_gets_list`（启动列表 @1）
- ⏳ `examples/*.hex` 若存在本地产物，需重新汇编（启动列表前移，旧 .hex 的启动列表位置与镜像头不符）
- ⏳ `render3d/*.hex`（spin/tetra）同为旧布局产物；重排后二者启动列表均在 `0x0001`，`--cfg-base 1` 恒成立（属 render3d，此处备忘）

## B. 功能 / 正确性（建议实现）

- ☐ **示例适配新显示协议**：`examples/display_test.asm`、`examples/bresenham.asm` 只写 0x8000 显存，
  按 docs/display_spec.md v2（写显存不上屏、写 0x0000 bit0 REFRESH 才刷新）会黑屏。
  在示例结尾补 `STR 0x0000, 1`（触发 REFRESH）。
- ~~`next_kernel` 环检测~~ —— **2026-12-10 用户裁定：先不考虑**（已从待办移除）
- ☐ **显存区护栏**：镜像涨到 0x8000–0xFFFF 会踩进显存区，assembler 当前无感知。
  方案二选一：布局报告标出显存区段占用；或加 `--reserve-display` 开关告警/报错。
- ✅ **SYNC 位置静态检查**（2026-12-24 落地，Rust `sync_lint` + Python 双实现）：编译期检测 SYNC 是否被可能发散的 BRAF 区域控制（污染源 = warp_id/block_x/block_y 经 MOV type 0010/0011/0100；控制依赖经后支配者计算），命中即 stderr 警告（不报错、照常编码）。Rust 单测 5 例全绿，Rust/Python 对 7 个示例内核输出字节一致。**提级为错误**待用户裁决（默认告警）。

## C. 工程化

- ☐ **Rust ↔ Python 双实现对拍**：对 `examples/*.asm` 分别用两实现编译，`.hex` 逐字节 diff。
  可做成 `tools/` 脚本 + CI 步骤。仓库目前无 `.github/`。
- ☐ **端到端 golden test**：`examples/*.asm → .hex → 与期望文件对比`，防回归不是可选项。
- ☐ **版本号**：`Cargo.toml` 仍为 `1.0.0`，本次是破坏性格式变更 → `1.1.0`（或 2.0.0），
  同步 `Cargo.lock`、README §8 版本历史。
- ☐ **`.hex` 格式钉成文档**：`src/main.rs` 的 `render()` 与 GPU 侧 hex 加载器各自实现同一格式，
  没有任何一份「唯一事实来源」。补一页 `docs/` 说明（行格式、地址列、大端半字、地址 0 保留、
  启动列表布局），防止再出「两边各改一半」。

## D. ⏳ 待用户裁定

- ✅ ~~GPU 默认 `--cfg-base`~~：GPU 会话已默认改为 `1`（0c5749f）；且 2026-12-10 重排后 cfg-base 恒为 1，此项关闭。
- ⏳ **「另一会话」表述**：`docs/open_items.md` E4、`docs/coding_roadmap.md` §汇编器行、
  `docs/ARCHITECTURE.md`、`README.md` 等处仍写「另起/独立会话维护」，改为本会话接手？
- ⏳ **Python 版定位**：继续与 Rust 双实现同步维护，还是降级为教学参考（README 已注明 Rust 为主）？

## E. 关联但不属编译器本体（备忘）

- 显示屏控制端口 v2（`docs/display_spec.md`：0x0000 = REFRESH/CLEAR）已随 `01f283b` 合入；
  模拟器侧验证 REFRESH/CLEAR 待用户跑。
- 显示示例（display_test/bresenham）与 v2 协议不匹配，见 B-1。

## 重新生成 .hex 的命令

```bash
cargo run --release -- compile examples/display_test.asm -o examples/display_test.hex
cargo run --release -- compile examples/bresenham.asm   -o examples/bresenham.hex
```
