# 快速开始（QUICKSTART）

本指南面向第一次拿到项目的人。目标是在本机 CPU 上完成四件事：**离线双击展示、现场实跑原版与候选、从冻结证据复算、运行测试**。全程不需要大模型 API、密钥、云 GPU 或真机。

> 路径约定：以下命令都在**项目根目录**（能看到 `v1.py`、`pyproject.toml`、`uv.lock`、`harness/` 的目录，例如完整包 `robot-arm-harness-v1.0/`）执行。轻量展示包 `robot-arm-harness-v1.0-demo/` 只有预生成的 `index.html` 和文档，直接双击 `index.html` 离线看即可，不能运行 `python v1.py`；完整包根目录也已预生成了一份 `index.html`，同样可以先双击再看。每个 `--out NEW` 都必须指向**尚不存在的新目录**，且不能放在项目根目录的 `results/`、`harness/`、`delivery/` 或 `.venv/` 里面（可用根目录下的 `out-...` 或项目外的新目录）。交付包的干净环境独立验收结论以验收流程产出的 `validation/summary.json` 为准，本快速开始的成功运行本身不等于干净副本验收已完成。

---

## 1. 准备 Python 3.11 与锁定依赖

### 环境要求

- 64 位 **Python 3.11.x**（`pyproject.toml` 要求 `>=3.11,<3.12`，`uv.lock` 锁定 `==3.11.*`）。Python 3.12/3.13 不在本版本锁定范围内。
- 已安装 `uv`。可在终端运行 `uv --version` 确认。
- 主要开发与实测平台为 Windows 11；代码依赖 MuJoCo/Gymnasium，跨平台安装由锁定 wheel 决定，其他平台未逐一做交付验收。

### 同步依赖

```powershell
uv sync --locked --python 3.11
```

`--locked` 要求严格按 `uv.lock` 安装，不现场升级依赖。`pyproject.toml` 的直接依赖为：

- `gymnasium==1.4.0`
- `gymnasium-robotics==1.4.2`
- `mujoco==4.2.0`
- `numpy==2.4.6`
- `imageio-ffmpeg==0.6.0`
- `pillow==13.0.0`

同步完成后，下面命令中的 `python` 指虚拟环境解释器。你可以选择激活环境，或者每次直接写虚拟环境里的解释器路径：

```powershell
# 方式 A：PowerShell 激活（若执行策略阻止激活，改用方式 B）
.\.venv\Scripts\Activate.ps1
python --version

# 方式 B：不激活，直接调用解释器（后文命令中的 python 均可替换为它）
.\.venv\Scripts\python.exe --version
```

macOS/Linux（若所用平台有对应锁定 wheel）：

```bash
source .venv/bin/activate
python --version
```

---

## 2. 双击离线展示（不跑物理仿真）

生成单文件展示页：

```powershell
python v1.py showcase --out out-showcase-01
```

完成后生成的是固定文件名的 `<NEW>/index.html` 与 `<NEW>/manifest.json`。双击 `index.html` 即可用现代浏览器离线打开；它可以单独复制到另一台机器，不依赖网络、本地 Python 服务或外部 JS/CSS 文件。`manifest.json` 记录 HTML 的 SHA-256、内嵌来源文件哈希、`data_summary` 和内嵌播放器信息（`mode = "archive"`，`iframe srcdoc`）。

注意**生成与查看的区别**：双击已生成的 `index.html` 不会启动物理仿真；但运行 `python v1.py showcase` 生成它时，会从冻结数据重建并核对展示内容，并在新仿真环境中按存档动作重放、离屏渲染内嵌播放器（内嵌案例为 `9800275` 和 `9800037` 的存档回放）。因此生成命令需要本机 MuJoCo 和可用的离屏渲染上下文，查看已生成 HTML 则不需要。

展示页内应能看到：

- 双检查点任务、主动门禁与原回合停机的位置；
- 3.7 的 10×8 能力矩阵与四个下放停机；
- 3.8 候选虽在训练批进步、但因普通验证无增益而 `keep_original`；
- 3.9 定向出题与最终独立批 `69 → 80`，以及可逐例查看的挽回与对照；
- 4.1 两轮更新 `94 → 109 → 120`、两组打平，以及反例 `13400126`。

### 仓库里另外两个容易混淆的“双击”文件

如果拿到的是包含完整开发目录的工作副本，还会看到：

- `观看回放.html`：第一阶段的固定抓放与悬空持稳录像回放（两个固定布局 seed `0` 和 `3`），**不是**后续改进案例的统一入口。
- `run_demo.cmd`：双击后调用 `demo.py --video` 重新仿真并录像。它走默认 `legacy` 路径，适合看基础抓放，**不会自动加载 `axes_2mm` 或 `25.0+stop`**。若看到它生成新的 `results/run_*`，那是它的默认行为，与 `v1.py --out` 的新目录约定不同。

要看本项目的核心改进证据，优先用 `v1.py showcase` 生成的展示页和下一节的 `v1.py demo`。

---

## 3. 现场 demo：实际运行原版与候选

```powershell
python v1.py demo --out out-demo-01
```

`demo` 默认是 **live（现场实跑）**，不是只播放历史轨迹。它对同一批冻结复位输入分别实际执行原版监测和 `axes_2mm` 候选，共两组布局、每组原版与候选各一次物理运行：

| 种子 | 来源与角色 | 原版预期 | `axes_2mm` 候选预期 |
|---:|---|---|---|
| `9800275` | 3.9 独立最终批中的风险侧实例 | 第 **64** 步停机，原因 `gate_blocked` / `possible_slip`，未完成释放 | 第 **75** 步完成，终点误差约 **11.52 mm**（存档值 `0.0115221735 m`） |
| `9800037` | 同一最终批中的对照实例（规则分数低于风险阈值） | 第 **75** 步完成，误差约 **7.52 mm**（存档值 `0.0075158871 m`） | 第 **75** 步完成，轨迹与结果同原版一致，额外控制步为 **0** |

这组演示同时给出**一条挽回**和**一条原本就成功且不退化的对照**。两条种子都来自已经公开的 3.9 最终批，因此单例复现用于验证机制与确定性，**不增加独立样本量**。

默认 live 模式在 `<NEW>` 下写出三个文件：

- `replay.html`：单文件双栏同步回放页（左栏原版监测，右栏 `axes_2mm`），含内嵌画面、阶段/偏移/开度/门禁对照表、关键步按钮、`来源与哈希` 和 `原始证据` 弹窗。
- `verification.json`：本次演示核验报告。`case_summaries` 逐例给出 `current` 与 `candidate` 的 `success`、`steps`、`end_reason`、`final_error_m`，以及 `fork_observation_step`（64）、`rejected_action_step`（65）、共享前缀观测/动作数和 `live_vs_archive` 核心一致性记录。
- `runs.json`：仅 live 模式生成的完整实跑记录（每对含 `layout`、原版与候选的 `result / trace / actions / decisions / checks / planning / wall_seconds` 和重算 `metrics`）。

查看与核对顺序：

1. 双击 `replay.html`，在顶部点案例标签（`下放误拦挽回例 · 9800275` 或 `正常对照（两臂均完成） · 9800037`），用关键步按钮、`▶` 或进度条同步查看两臂。进度条数字 `n` 表示**第 `n` 步观测**：`9800275` 两臂第 0–64 步观测（65 个观测）与第 1–64 步实发动作（64 条）完全一致；第 64 步观测后原版拒绝第 65 步 `lower` 动作并停机，左栏从第 65 步起冻结在第 64 步末帧，右栏继续到第 75 步完成。
2. 打开 `verification.json` 核对上面的成绩与分叉字段；耗时查看 `runs.json` 中每次运行的 `wall_seconds` 和终端输出的 `elapsed`。`runs.json` 与 `replay.html` 内的 `wall_seconds` 会反映本次实跑耗时，**不要用历史秒数当阈值**。
3. 预期 `9800275` 候选第 75 步完成、误差约 11.522 mm，对应配对结论为挽回 1、退化 0、额外 11 个控制步；`9800037` 两臂都第 75 步完成、误差约 7.516 mm、轨迹完全一致（`verification.json` 中 `diverges=false`）。配对级的 `gained / lost` 字段保存在回放页内嵌数据的 `case.grade`（浏览器控制台可通过 `PairPlayer.payload.cases` 查看）及冻结正式判分 `results/phase3-9-final-grade-v2/cases.jsonl` 中；`verification.json` 的 `case_summaries` 则直接列出双方 `success / steps / end_reason / final_error_m` 和分叉字段。

如果只想看历史存档轨迹而不做新策略实跑，可加 `--archive`（与 `--live` 互斥）：

```powershell
python v1.py demo --archive --out out-demo-archive-01
```

`--archive` 输出 `replay.html` 和 `verification.json`（不生成 `runs.json`），页面顶部来源标识为“存档回放”；它仍会在新环境中按存档动作重放渲染画面，并核对接触与 25 维观测容差 `1e-8`。live 模式页面上方标识为“现场重跑”，并额外核对本次实跑的 `result / trace / actions / decisions / checks` 与冻结存档逐字段相等（排除请求 UUID、规划毫秒和 `wall_seconds` 等易变字段后）。

---

## 4. 从冻结证据复算

如果只想核对报告数字和版本决定，而不做整套新物理实验：

```powershell
python v1.py audit --out out-audit-01
```

`audit` 读取随交付提供的冻结题单、逐例结果、必要原始记录和哈希，重算：

- 3.7 的 10×8 矩阵、76/80、四个 `possible_slip` 停机及成本汇总；
- 3.8 的候选选择、`keep_original` 与普通验证无增益、最终测试零运行；
- 3.9 的普通/定向比较、`69 → 80` 最终批、11 次挽回与零退化、`accept_candidate_opt_in`（v2 口径）；
- 4.1 的版本路径、共同验收 `94 → 109 → 120`、成本与两组打平。

`audit` 在 `<NEW>/recomputed/` 下重新生成画像、候选、判分、比较和发布文件，并与冻结正式档做逐字节比对；同时核对 3.7/3.8/3.9 已存档的物理重放验证文件，并对 4.1 运行 `feedback_run.experiment(..., run=False, physical=False)` 和 `recount_41.recount` 复算。它**不新跑物理仿真**（`summary.json` 中 `mode="offline_recompute_no_new_physics"`，各阶段 `physical_rerun=false`）。

总结果写入 `<NEW>/summary.json`（`schema="robot-arm-harness-audit-v1"`、`passed=true`、总耗时字段 `elapsed_seconds`、`results.phase3_7 / phase3_8 / phase3_9 / phase4_1` 四项结果和 `verified_file_hashes`）。复算或哈希不一致时命令以非零状态退出；不要通过改冻结输入或放宽判据让命令变绿。

---

## 5. 完整复现（可选，耗时更长）

```powershell
python v1.py reproduce --out out-reproduce-01
```

`reproduce` 先在 `<NEW>/audit/` 跑一次上面的 `audit`，随后做两类新物理复跑：

1. **3.9 固定独立最终批的 80 对配对实跑**：原版与 `axes_2mm` 各新跑 80 次（共 160 次新策略回合），写入 `<NEW>/phase3_9_final/runs/`；重新做 v1 判分并用 v2 修正到 `grade_v2/`；再做 **160 条新轨迹的物理重放**（核对 12,036 个观测一致），输出到 `replay/`；发布判断写到 `release/assessment.json`。期望重现原版 `69/80`、候选 `80/80`、挽回 `11`、退化 `0`、额外控制步 `124`，且逐例结局与存档一致。
2. **4.1 完整两轮**：在 `<NEW>/feedback/` 重新核对事前协议、上游固定哈希与互斥起点，从 `base`（`layered`）出发让定向组和随机组各自完成两轮新物理候选评估与选择，再跑共同 120 题验收。波次共享物理执行为 4 批 × 280 + 最终 440 = **1,560 次**；采集过程中还会对 **1,560 条物理分支做重放**并核对 **240 个无扰动前缀对照**（进程池最多 4 个 worker），随后运行 verify 核对逐例指标、成本和发布判定。期望两组路径均为 `25.0` → `25.0+stop`，共同批受控放置 `94 → 109 → 120`，`winners=["tie","tie"]`，`defaults_changed` 为 `false`。

总结果在 `<NEW>/summary.json`：`passed`、总耗时 `elapsed_seconds`、分阶段耗时 `stage_seconds`（含 `audit / phase3_9_fresh / phase4_1_run / phase4_1_verify`）、`physical_results.phase3_9_final.physical`（`pairs=80, episodes=160, current=69, candidate=80, gained=11, lost=0, extra_steps=124`）与 `physical_results.phase4_1.outcome`。若复现中途抛异常，程序会把 `passed=false` 和 `error` 写入该目录的 `summary.json` 后重新抛出，CLI 最终退出码为 1。

请预留足够的 CPU 时间和磁盘空间，具体墙钟时间以本次 `summary.json` 的 `elapsed_seconds` 与 `stage_seconds` 为准。相同题单重跑只证明可复现，不算一批新的独立样本。

---

## 6. 运行测试

在交付根目录运行单元测试：

```powershell
python -B -X utf8 -m unittest discover -q
```

（`python -B -X utf8 -m unittest -q` 默认也会从当前目录发现 `test*.py`。）`-B` 避免写入字节码缓存，`-X utf8` 保证中文路径与 UTF-8 文本读取一致。干净验收脚本 `delivery/acceptance.py` 使用的是 `python -B -X utf8 -m unittest discover -v`。

开发工作区在 4.1 验收时记录的**全量开发测试**规模为 **388 项通过**（开发工作区历史记录文件 `results/phase4-1/unittest.txt`，当前未纳入白名单导出）。白名单完整包只复制 `pack.py: FULL_TESTS` 指定的测试文件——当前为 **11 个文件**：`test_capability.py`、`test_evolution.py`、`test_generation.py`、`test_feedback.py`、`test_lower.py`、`test_delivery_pair.py`、`test_delivery_showcase.py`、`test_delivery_reproduce.py`、`test_delivery_pack.py`、`test_delivery_acceptance.py`、`test_delivery_public_check.py`，共可装载 **78 项**测试（若维护者后续调整列表，以导出包 `package_manifest.json` 的 `extra.tests` 字段和实际运行输出为准）。其中 `test_delivery_pack.py` 会临时构建包并运行嵌套隔离测试，因此耗时比普通纯单元测试长。判断通过的标准是**退出码为 0 且输出 `OK`**，不要拿 388 与包内测试数直接相减判错。白名单范围见 [REPRODUCING.md](REPRODUCING.md) 和 [OPEN_SOURCE_CHECKLIST.md](OPEN_SOURCE_CHECKLIST.md)。

---

## 7. 现场出问题时的排查要点

1. **检查解释器版本**：运行 `python -c "import sys; print(sys.version)"`，确认是 64 位 3.11.x；若系统默认 `python` 是 3.12+，改用 `.\.venv\Scripts\python.exe`。
2. **检查依赖是否按锁文件同步**：重新运行 `uv sync --locked --python 3.11`。如果 `uv` 想改动 `uv.lock`，先检查是否误用了不带 `--locked` 的命令或升级参数。
3. **检查输出目录与位置**：`--out` 必须尚不存在，且不能位于 `results/`、`harness/`、`delivery/`、`.venv/` 内，也不能等于项目根或其上级目录。换一个全新的根目录子目录（如 `out-...`）或项目外新目录。不要删除或覆盖冻结目录 `results/phase*`。
4. **检查是否在正确的目录启动**：必须在含 `v1.py` 的完整包/项目根目录运行。若离线 HTML 打不开，换最新版 Edge/Chrome/Firefox，不要用 Word 或文本编辑器打开看渲染效果。若只是轻量展示包，直接双击它自带的 `index.html`，不要运行 `v1.py`。
5. **离屏渲染报错（`glfw` / `OpenGL` / `mujoco.Renderer`）**：生成 `showcase`、`demo` 或 `package` 的渲染页面需要创建 MuJoCo 离屏渲染上下文，请在正常登录的 Windows 交互式桌面会话和正常显卡驱动下运行（避免无桌面的服务会话）。先跑不需要渲染器的 `audit` 可判断证据与判分链是否正常；已经生成好的 HTML 双击查看不需要 MuJoCo 渲染器。
6. **按命令查看对应汇总与报错**：`audit` / `reproduce` 看输出目录 `summary.json`；`demo` 看 `verification.json`（及 live 模式的 `runs.json`）和退出码；`showcase` 看 `manifest.json`；`package` 看顶层 `summary.json` 与包内 `package_manifest.json`。哈希不符、证据缺失、预算超限或重复轮次都应显式失败并返回退出码 1。保留失败的输出目录和报错文本供排查，不要手工改判分 JSON。

更系统的故障表、MuJoCo 离屏渲染问题、长时间复现中断处理和白名单导出检查见 [REPRODUCING.md](REPRODUCING.md)。
