# 复现与交付验收指南（REPRODUCING）

本文统一说明 **Robot Arm Harness v1.0** 根目录入口 `v1.py` 的五个子命令：

```text
python v1.py showcase  --out NEW
python v1.py demo      --out NEW        # 默认 --live 现场实跑；可加 --archive
python v1.py audit     --out NEW
python v1.py reproduce --out NEW
python v1.py package   --out NEW
```

阅读本文后，你应能分清：**策略实跑（live rollout）**、**物理动作重放（physics replay）**、**浏览器页面回放（HTML playback）**、**离线复算（offline recompute/audit）** 和 **干净副本验收（clean acceptance）** 各证明什么，并能从输出目录中的汇总 JSON 核对核心结果和实际耗时。

> **关于交付验收的结论表述**：本文档说明的是如何复现与验收，不把尚未完成的干净副本验收写成已完成。**交付验收以 `validation/summary.json` 为准**，具体看其中的 `status`、`reproduce`、`isolation` 和各命令 `returncode`。

---

## 1. 运行前提与 `--out` 目录规则

### 1.1 Python 与依赖

- 64 位 **Python 3.11.x**（`uv.lock` 要求 `==3.11.*`）和 `uv`。
- 在项目根目录（含 `v1.py`、`pyproject.toml`、`uv.lock`、`results/`）执行：

```powershell
uv sync --locked --python 3.11
```

- 下文写作 `python` 时，均指该项目 Python 3.11 虚拟环境中的解释器。未激活环境时，Windows 下可直接把命令里的 `python` 换成 `.\.venv\Scripts\python.exe`。为了中文路径与文本编码一致，也可以加 `-X utf8`（例如 `python -X utf8 v1.py ...`）；`v1.py` 自身写入 JSON 均显式使用 UTF-8。
- 首次 `uv sync` 需要联网从 PyPI 下载 wheel；同步完成后，`showcase / demo / audit / reproduce` 全部在本地离线运行，**API 调用为 0、API 成本为 0 CNY**。`package` 也不做模型 API 调用。

### 1.2 从哪里运行、相对路径按谁解析

- 建议始终在交付项目根目录运行 `python v1.py ...`。`v1.py` 会把自身所在目录放入 `sys.path`，内部 `project_cwd(ROOT)` 会临时切到根目录执行实验并在结束后恢复调用者原工作目录。
- `--out` 的相对路径在程序改变工作目录**之前**按**调用者当前所在目录**解析成绝对路径（`cli._resolve_out`）。因此在别的目录调用 `/绝对路径/v1.py --out foo` 时，输出落在调用者当前目录的 `foo`，而不是 `v1.py` 所在目录的 `foo`。

### 1.3 `validate_new_output` 的硬性限制

`showcase`、`demo`、`audit`、`reproduce`、`package` 都通过 `delivery/reproduce.py: validate_new_output` 检查输出路径：

1. **必须尚不存在**：只要 `NEW` 已存在（无论空目录还是文件），立即报 `FileExistsError: Output already exists; choose a new directory: ...` 并拒绝覆盖。失败后残留的旧目录也不能直接重跑，必须换一个新的目录名。
2. **不能是项目根目录或其祖先目录**。
3. **不能位于以下受保护目录之内**（包括等于它们）：项目根目录下的 `results/`、`harness/`、`delivery/`、`.venv/`。因此**不要写 `--out results/my-test`**，会报 `ValueError: Output cannot be inside protected directory ...`。

推荐写法：

- 输出到项目根目录下的普通子目录，例如 `--out out-demo-01`；
- 或输出到项目外的独立结果目录（相对路径如 `../run-outputs/demo-01`，或绝对路径占位 `<输出父目录>/demo-01`）。

---

## 2. 五种证据方式到底有什么区别

| 方式 | 是否新建策略回合（由规划/门禁决定动作） | 是否推进 MuJoCo 物理 | 典型入口 | 能证明与不能证明 |
|---|---|---|---|---|
| **策略实跑（live rollout）** | 是：调用 `evolution_monitor.execute_layout(layout, config)` 或 `feedback_run` 波次执行，由监测/策略实时决定放不放行 | 是 | `demo`（默认 live）；`reproduce` 的 3.9 新跑与 4.1 新波次 | 证明当前代码现场能执行并复现结果；相同冻结种子重跑不等于新的独立样本 |
| **物理动作重放（physics replay）** | 否：按已记录的 `applied_action` 逐步推进仿真（渲染时再细分 20 个 2 ms 积分步） | 是 | `demo` / `showcase` 中的 `RouteScene.play()`；`reproduce` 中 `evolution_replay.replay_batch` 和 4.1 进程池 `replay` | 证明记录的实发动作能复原轨迹、接触、25 维观测与目标误差；不是重新让策略自由决策 |
| **浏览器页面回放（HTML playback）** | 否 | 否（只显示已嵌入的图片帧与数据） | 双击已生成的 `index.html` 或 `replay.html` | 便于人工逐帧查看分叉点；播放 HTML 本身不做新物理实验 |
| **离线复算（audit）** | 否 | **否**（不重放物理；只读已有重放核验报告） | `python v1.py audit --out NEW` | 从冻结原始轨迹/记录重新调用判分、画像、选择、出题判分、发布和复算函数，并与存档字节比对；证明数字与决定可从记录重算 |
| **干净副本验收（clean acceptance）** | 取决于验收项（默认含 demo live 与完整 reproduce） | 是（在干净副本里） | `delivery/acceptance.py` | 证明导出包在原开发目录之外、且禁止读取原开发目录的条件下能独立安装、测试、展示、实跑与复现，且不改动包内源文件 |

补充两个容易忽略的实现细节：

- **`showcase` 和 `demo --archive` 虽然不跑新策略，但会跑物理动作重放并离屏渲染**：它们用 `review_routes.RouteScene`（内部 `mujoco.Renderer`）回放轨迹，逐观测核对 `observation` 与 `desired_goal`（绝对容差 `1e-8`），核对实发动作和接触信息，生成内嵌图片帧。所以“生成 HTML”依赖 MuJoCo 离屏渲染环境；**一旦 HTML 已生成，双击查看 HTML 只显示内嵌图片，不再需要 MuJoCo 或离屏 OpenGL**。
- **`demo` live 模式也包含一遍动作重放渲染**：它先新跑 4 次策略回合（2 个种子 × 原版/候选），核对与存档核心轨迹一致，再用 `RouteScene` 按实发动作推进渲染画面。页面来源标签“现场重跑”与“存档回放”由程序按 `mode` 区分，不能混淆。

---

## 3. `python v1.py showcase --out NEW`

### 3.1 它做什么

1. 校验 `<NEW>` 不存在且不在受保护目录内。
2. `delivery/showcase.py: build_data` 读取并核验冻结证据（钉住多份输入文件哈希），汇总 3.7 矩阵、3.8 画像/网格/拒绝决定、3.9 规则/同预算比较/v2 最终接受、4.1 共同验收/成本/删减反馈/反例、3.4 回滚与 3.5.2 干预反例。
3. 调用 `delivery.pair.build_payload(mode="archive", seeds=[9800275, 9800037])`，生成“存档回放”双栏播放器 HTML，再通过 `iframe srcdoc` **内嵌**进主页面。
4. 写入单文件 `<NEW>/index.html` 与 `<NEW>/manifest.json`。代码强制检查主页面没有未替换模板占位符、没有 `src="../` 或 `href="../` 父目录链接，内嵌播放器没有外部 `<script src=...>`。

### 3.2 输出与核对字段

```text
NEW/
├── index.html        # 单文件离线展示页，可直接双击或单独复制走
└── manifest.json     # 机器可读来源清单与内嵌文件哈希（不是 summary.json）
```

`manifest.json` 的 `schema` 为 `robot-arm-harness-showcase-v1`，关键字段：

- `html: "index.html"`、`html_sha256`：页面字节哈希；改页面任意字节后哈希会变。
- `sources`：内嵌证据来源文件的相对路径、`sha256` 与字节数。
- `data_summary`：矩阵 76/80、默认选中种子 `7801062`、3.8 决定、3.9 决定、4.1 版本路径与打平结果等摘要。
- `player`：`mode: "archive"`、`seeds: [9800275, 9800037]`、`embed: "iframe srcdoc"` 与播放器 HTML 的哈希。
- `counts`：来源文件数和 HTML 字节数。

时间：该命令的耗时打印在终端最后一行 `[showcase] ... elapsed=...s`，不在 `manifest.json` 里伪造一个 summary 字段。核心正确性看 `html_sha256`、来源哈希与页面能否独立打开。

### 3.3 页面上的关键点击对象（真实按钮/控件）

- 顶部矩阵默认已选中 **`7801062`**（第 4 题第 7 格，`aria-label` 为 `4 短首段 BA 第 7 格，起点 7801062，原版停机`），可点该 `×` 按钮切换回来；下方有 **`查看该例完整判分 JSON`** 按钮。
- 3.8 部分有 **`原始证据：keep_original 决定`**、**`原始证据：入选候选`**、**`原始证据：独立安全性`** 等按钮，点击弹出原始 JSON 证据弹窗。
- 内嵌双栏播放器中案例标签是 **`下放误拦挽回例 · 9800275`** 和 **`正常对照（两臂均完成） · 9800037`**（内嵌的是存档回放，页签/来源说明写“存档回放”）。
- 3.9 部分有 **`原始证据：accept_candidate_opt_in`**、**`原始证据：demo_9800275 逐例记录`**（按钮文字中的 seed 显示为 `9800275`）。
- 4.1 部分有 **`<details>` 折叠块**：`两轮训练批各自选了什么…` 和 `删减反馈的事后分析（sensitivity.json）…`，以及按钮 **`原始证据：13600000 逐例记录`**、**`原始证据：sensitivity.json`**、**`原始证据：assessment_41`（显示为“原始证据：4.1 验收决定”）** 和 **`查看 13400126 原始停机与回执记录`**。

---

## 4. `python v1.py demo --out NEW`（默认现场实跑）

### 4.1 参数与模式

```powershell
# 默认即 --live，现场实跑
python v1.py demo --out out-demo-live-01

# 显式写 --live 等价；--live 与 --archive 互斥，不能同时给
python v1.py demo --live --out out-demo-live-02

# 只回放冻结存档轨迹（不做新策略实跑）
python v1.py demo --archive --out out-demo-archive-01
```

- 种子固定来自 `delivery/pair.py: PAIR_SEEDS = (9800275, 9800037)`，布局、目标、路线与候选配置均从 3.9 独立最终批冻结文件读取并核对哈希链（design、candidate、rule、manifest、raw、grade 和上游 3.8 candidate）。`v1.py demo` 不暴露任意换种子的参数；底层 `delivery/pair.py` 有自己的 `--seeds` 参数，但那是组件级工具，不在 `v1.py` 统一合同内。
- 在 `pair.py` 中还会核对冻结运行时的源文件 SHA-256（`design.json` 记录的 `runtime.sha256`）、`evolution_monitor.py` 采集器哈希和 `generation_cells.py` 判分器哈希。如果为了做新实验改动了这些被钉住的文件，现场 demo 会报 `Frozen runtime source changed` 或 collector/grader 哈希不符——这是防止用改过的代码冒充历史证据的保护，不是简单删掉报错继续跑的理由。

### 4.2 输出文件

live 模式：

```text
NEW/
├── replay.html          # 单文件双栏同步回放页（内嵌画面与脚本）
├── verification.json    # 演示核验报告（schema: robot-arm-harness-pair-verification-v1）
└── runs.json            # 本次 live 完整实跑记录（仅 live 模式生成）
```

archive 模式只写 `replay.html` 和 `verification.json`（不生成 `runs.json`），`verification.json` 中 `mode` 为 `"archive"`、`source_label` 为 `"存档回放"`。

`verification.json` 主要字段：

- `mode`（`live` 或 `archive`）、`seeds`（`[9800275, 9800037]`）、`control_default`（`"unchanged"`）、`sample_note`（说明单例不增加样本量）。
- `case_summaries`：两个元素的列表，每项含 `seed`、`role`（`main` / `control`）、`shared_observation_count`、`shared_action_count`、`fork_observation_step`、`rejected_action_step`，以及 `current` 与 `candidate` 各自的 `success`、`steps`、`end_reason`、`final_error_m`。
- `replayed_observations`：两案例四臂轨迹的观测条数之和。本批 `9800275` 原版为 64 步（65 个观测）、其候选与 `9800037` 两臂均为 75 步（各 76 个观测），合计 `65 + 76 + 76 + 76 = 293` 个观测；`unique_frames` 对共享前缀的画面帧做了去重。
- `live_vs_archive`：live 模式下两个种子各有一条 `current_core_equal: true, candidate_core_equal: true`；archive 模式为 `[]`。
- `verified`：列出已执行的核验项（输入哈希绑定、候选绑定、`evolution_monitor.physical`、正式判分指标核对、25 维观测与目标 `1e-8` 核对、接触和实发动作、共享视觉前缀等）。
- `html_sha256`、`runs_sha256`（archive 为 `null`）、`source_sha256` 和 `input_sha256`。

注意：`demo` 不写名为 `summary.json` 的文件，应以 **`verification.json` + `runs.json`** 为本次汇总记录。各次运行的 `wall_seconds` 在 `runs.json` 的 `pairs[i].runs.<current|candidate>.wall_seconds` 以及嵌入回放数据的对应字段中；命令总耗时打印在终端 `[demo] ... elapsed=...s`（CLI 统计口径含仿真、核对和渲染全流程）。

### 4.3 核心期望（两版本、两布局）

| 种子与角色 | 原版（current） | 候选 `axes_2mm` | 分叉/前缀期望 |
|---|---|---|---|
| `9800275`（`main`，下放误拦挽回例） | `success=false`，`steps=64`，`end_reason="gate_blocked"`（`possible_slip`）；第 64 步观测后拒绝第 **65** 步 `lower` 动作，第 65 步未下发 | `success=true`，`steps=75`，`end_reason="plan_complete"`，`final_error_m` ≈ `0.0115221735`（约 11.522 mm） | 共享第 0–64 步共 **65 个观测**、第 1–64 步共 **64 条动作**；`fork_observation_step=64`、`rejected_action_step=65`；配对结论为挽回 1、退化 0、额外 11 步（内嵌数据 `case.grade` 对应 `gained=true, lost=false, extra_steps=11`） |
| `9800037`（`control`，正常对照） | `success=true`，`steps=75`，`final_error_m` ≈ `0.0075158871`（约 7.516 mm） | `success=true`，`steps=75`，同一终点误差 | 两臂轨迹和动作完全一致，`verification.json` 中 `diverges=false`（分叉字段为 `null`）；配对 `gained=false, lost=false, extra_steps=0`（见 `case.grade`） |

live 模式下 `runs.json` 中的完整核心字段（`result / trace / actions / decisions / checks`）与冻结存档逐字段相等；`planning` 中每次请求的 UUID、请求耗时 `elapsed_ms` 以及运行 `wall_seconds` 属于易变字段，不作为逐字节相等条件（`verification.json` 的 `volatile_fields` 明确列出它们）。

### 4.4 回放页怎么点

- 页面顶部案例标签：`下放误拦挽回例 · 9800275`、`正常对照（两臂均完成） · 9800037`。
- 控制栏：`起点`、`◀`（快捷键 `←`）、`播放`（快捷键空格）、`▶`（快捷键 `→`）、进度滑块、播放速度（0.25×–2×）和 **`关键步暂停`** 复选框；下方还有动态生成的“关键步”按钮（含 `64 …`、`65 …` 等）。
- 页面右上方按钮组 **`来源与哈希`** 可查看模式、输入文件哈希与存档行号；旁边的 **`口径说明`** 按钮打开步号约定弹窗（快捷键只有空格、`←`/`→`、`Home`/`End`）。说明中明确写着：第 64 步动作本身两侧都已执行且物理观测相同，被拦的是**第 65 步动作**。
- 每栏卡片右上角的 **`原始证据`** 按钮可打开当前步的 monitor、gate、action、trace 与 result 原文；停机侧在超过末步后显示“末帧冻结”。

---

## 5. `python v1.py audit --out NEW`（冻结证据离线复算）

### 5.1 它实际调用什么

`audit` 把重新生成的文件写到 `<NEW>/recomputed/`，绝不覆盖 `results/phase*`：

- **3.7**：`capability_grade.grade` 从 `phase3-7-design` 与 `phase3-7-runs` 重新判分，生成的 `verification.json` 和 `cases.jsonl` 与 `results/phase3-7-grade/` **逐字节相等**；检查矩阵 10 题、每题 8 例、总分 76；核对 3.7 停机后续文件哈希与 4 条 blocked、物理重放存档 `exact=true` 且 `episodes=80`。
- **3.8**：重新调用 `capability_profile.emit`、`evolution_select.select`、`evolution_safety.evaluate`、`evolution_grade.grade`（训练与验证）和 `evolution_release.release`（不给 final 参数），对画像、决定、候选卡、网格、安全性、两批判分和发布决定共 **10 个文件做逐字节比对**。核对 `axes_2mm`、训练 76→80（gained 4、lost 0）、验证 80→80（gained 0）、`keep_original`、`final_runs=0`、未出现 `phase3-8-test-runs` 目录、独立安全性迟/漏 259→58，并核对存档 train/validation 物理重放验证文件。
- **3.9**：重新调用 `task_generation.emit`、定向 v1 判分与 `generation_cells.revise`（v2）、`generation_compare.compare`、`generation_release.release`，对规则、定向 v2 判分、比较和 v2 发布共 **5 个文件逐字节比对**；再核对最终批逐例记录哈希与 totals（`69 / 80 / 11 / 0 / 124`）、发布为 `accept_candidate_opt_in`、普通基线失败 0 与定向基线失败 11，以及最终批存档物理重放验证文件 `exact=true, episodes=160`。
- **4.1**：调用 `feedback_run.experiment(archive41, run=False, physical=False)` 在**原冻结目录上仅做核对模式**（运行前后比对 `manifest.json`、`versions.json`、`assessment.json` 和各批 `verification.json` 的 SHA-256 与 `mtime_ns`，确保未被改动）；调用 `recount_41.recount(archive41)` 并从原始物理记录重算，要求结果与存档 `results/phase4-1/recount.json` 完全相等；核对 `physical=1560`、`prefixes=240`、各批预算与 `audit.exact`、版本路径、`94→109→120` 和两组 `tie`。

因此，`audit` 的 `summary.json` 明确写：

- `schema: "robot-arm-harness-audit-v1"`
- `mode: "offline_recompute_no_new_physics"`，`passed: true`
- 四个阶段 `results.phase3_7 / phase3_8 / phase3_9 / phase4_1` 均记录 `physical_rerun: false` 和各自的 `elapsed_seconds`
- 顶层 `elapsed_seconds` 为整个 audit 耗时，`api_cost = {api_calls: 0, cost: 0.0, currency: "CNY"}`，`verified_file_hashes` 列出逐字节匹配的产物哈希。

`audit` 不调用 `mujoco.Renderer`，因此当你怀疑现场图形渲染环境出问题时，可以先跑 `audit` 判断证据与判分链是否正常。

---

## 6. `python v1.py reproduce --out NEW`（完整物理复现）

### 6.1 阶段与输出目录树

`reproduce` 先运行前置 `audit`，随后实跑 3.9 与 4.1。成功后目录大致为：

```text
NEW/
├── summary.json                 # 总汇总（schema: robot-arm-harness-reproduce-v1）
├── audit/                       # 完整前置 audit（含 audit/summary.json 与 audit/recomputed/）
├── phase3_9_final/
│   ├── runs/                    # 新采集 manifest.json, raw.jsonl.gz, receipt.json（80 对、160 次）
│   ├── grade_v1/                # 初版判分（保留流程一致性）
│   ├── grade_v2/                # 正式 v2 判分 cases.jsonl 与 verification.json
│   ├── replay/                  # 新跑 160 条轨迹的物理重放验证 verification.json
│   └── release/assessment.json  # 用冻结 comparison + 本次 grade_v2 重新发布的决定
└── feedback/                    # 4.1 全新一轮完整实验根目录
    ├── manifest.json, versions.json, assessment.json
    ├── r1-targeted/ ... r2-random/（各批 design/wave/回执/cases/verification/audit 与压缩原始分支）
    └── final/
```

4.1 运行函数 `feedback_run.experiment(feedback_dir, run=True, physical=False)` 中，只要 `run=True` 就会执行 `ProcessPoolExecutor(max_workers=4)` 物理重放（`feedback_run.py` 的条件是 `if run or physical`）。所以 4.1 新跑不仅有 **1,560 次**新共享波次物理执行，还实际做了 **1,560 次**物理分支重放和 **240 个**无扰动前缀对照（训练每批 `80-40=40` 个 × 4 + 最终 `120-40=80` 个）。随后再调用 `experiment(..., run=False, physical=False)` 做验证。

### 6.2 `summary.json` 核心字段与期望值

| 字段路径 | 期望 / 说明 |
|---|---|
| `schema`, `mode`, `passed` | `"robot-arm-harness-reproduce-v1"`, `"full_offline_physical_reproduction"`, `true` |
| `elapsed_seconds` | 本次 `reproduce` 总墙钟秒数（**以本次实际值为准**，不把历史秒数当通过门槛） |
| `stage_seconds` | 四个分段耗时：`audit`、`phase3_9_fresh`、`phase4_1_run`、`phase4_1_verify`（秒） |
| `physical_results.phase3_9_final.physical` | `{pairs: 80, episodes: 160, current: 69, candidate: 80, gained: 11, lost: 0, extra_steps: 124}` |
| `physical_results.phase3_9_final.replay` | `exact: true`，`episodes: 160`，`observations: 12036`（与存档相同） |
| `physical_results.phase3_9_final.non_outcome_case_metric_differences` | 剥离易变字段（如 `wall_seconds`）后逐例指标差异的计数记录；同时另有逐例**结局元组**（种子、双方 success/end_reason、gained/lost/extra_steps）严格无差异检查 |
| `physical_results.phase3_9_final.allowed_differences_observed` | 白名单差异说明：生成时间戳 `manifest.created`、带墙钟时间原始档哈希及其派生 `cases_sha256` / `previous_grade_sha256` / `evidence.final`、各次 `wall_seconds` 等。新跑的 `manifest.json` 与 `raw.jsonl.gz` 因含时间/耗时字节不可能与历史文件字节相同，程序只对这些声明的哈希链字段放行，其余语义字段做 `diff_leaves` 严格比较 |
| `physical_results.phase4_1.outcome` | `paths` 两组均为 `["25.0", "25.0+stop"]`；`winners: ["tie", "tie"]`；`defaults_changed: false`；两组在 `0` 和 `38` 视角的 `controlled_progression` 均为 `[94, 109, 120]` |
| `physical_results.phase4_1.costs` | 五批共享物理执行合计 `total_physical: 1560`，每批波次 `80/120 + 160/240 + 40/80`、上限 `4N`，`prefix_checks` 训练 40、最终 80 |
| `archive_comparison` | `phase3_9_per_case_outcomes_equal: true`、`phase3_9_release_compatible: true`、`phase4_1_case_metrics_equal: true`、`phase4_1_costs_equal: true`；`phase4_1_assessment_byte_equal` 在确定性序列化下应为 `true`（否则代码注释要求仅限非语义哈希链序列化差异，但语义结果与成本已强制相等） |
| `api_cost` | `{api_calls: 0, cost: 0.0, currency: "CNY"}` |

### 6.3 失败记录策略

- `run_reproduce` 内部一旦抛出 `Exception`，会先向 `<NEW>/summary.json` 写入 `schema="robot-arm-harness-reproduce-v1"`、`passed=false`、`error`（异常类型与消息）、`elapsed_seconds` 以及策略说明（“失败运行只记录一次，不改题、不改阈值追分”），然后把异常继续抛出；`delivery/cli.py` 捕获后向 stderr 打印 `v1 reproduce failed: ...` 并返回退出码 **1**。
- 若在 `validate_new_output` 阶段就失败（例如目录已存在），此时输出目录根本未创建，也不会有 `<NEW>/summary.json`；以终端 stderr 与退出码为准。
- 若用户直接按 `Ctrl+C` 中断，`KeyboardInterrupt` 不属于普通 `Exception` 分支，可能留下一个**没有 `summary.json` 的半成品目录**。不要把这种目录当作已复现；保留供排查或移走，下次换一个全新的 `--out` 名称重跑。

### 6.4 复现成功的定义

- 用 `python v1.py reproduce --out ...` 返回退出码 `0` **并且** 检查 `<NEW>/summary.json` 的 `passed` 为 `true`，二者同时满足。
- 成功只说明“同一冻结输入和协议在本机环境中重现了历史结果”，不产生新一批独立统计证据；`reproduce` 不会也不应去排除新的种子来“找一批更漂亮的结果”。

---

## 7. `python v1.py package --out NEW`（白名单导出）

### 7.1 输出结构

`package` 同样要求 `<NEW>` 不存在且不在受保护目录内。它会先生成一份离线 `index.html`（内部在项目根目录**同级**的临时目录 `v1-showcase-build-*` 中调用 `showcase.generate` 生成后复制字节，并在 `finally` 中清理临时目录；所以打包命令本身也需要 MuJoCo 渲染环境可运行，且根目录同级位置可写），然后按**显式白名单**写出两个候选目录和顶层汇总：

```text
NEW/
├── summary.json                         # 两个包的汇总与校验哈希（schema: robot-arm-harness-package-summary-v1）
├── robot-arm-harness-v1.0/              # full（完整复现候选包）
│   ├── README.md                        # 与 docs/ 下的同名文档同步复制（另有 docs/、delivery/docs/ 副本）
│   ├── LICENSE                          # 打包器写入的默认 MIT 许可证文件（公开前由所有者核对/确认）
│   ├── .gitattributes                   # Git 保留每个文件的原始字节
│   ├── .gitignore                       # 打包器生成：忽略 .env、.venv/、__pycache__/、字节码与 .pytest_cache/（不忽略 results/）
│   ├── index.html                       # 预生成的单文件离线展示页，双击即可看
│   ├── v1.py, pyproject.toml, uv.lock   # 统一入口与锁定依赖
│   ├── arm.py 及其他顶层非 test_*.py 源码
│   ├── harness/                         # Harness 包源码
│   ├── delivery/                        # 交付工具源码（不含 test_ 开头文件与缓存）
│   ├── docs/                            # 本文档集中的全部 Markdown
│   ├── delivery/docs/                   # 保留开发目录结构的文档副本
│   ├── test_*.py                        # 仅打包器 FULL_TESTS 白名单列出的测试文件
│   ├── results/                         # 仅白名单 RESULT_FILE_MAP 列出的冻结证据文件
│   ├── package_manifest.json            # payload 文件大小、SHA-256、来源映射、排除项说明
│   ├── SHA256SUMS                       # 与 SHA256SUMS.txt 内容相同的哈希清单
│   └── SHA256SUMS.txt                   # 列出 package_manifest.json 及全部 payload 文件的哈希（不含两个清单自身）
└── robot-arm-harness-v1.0-demo/         # demo（轻量离线展示包）
    ├── index.html                       # 同一个预生成单文件离线展示页
    ├── README.md 及按需带入的文档        # 供展示阅读的说明副本（根目录平铺）
    ├── package_manifest.json
    ├── SHA256SUMS
    └── SHA256SUMS.txt
```

请以打包后 `<NEW>/summary.json` 和两个包内 `package_manifest.json` 的实际字段为准（`schema = "robot-arm-harness-package-summary-v1"`，`full` / `demo` 下各有 `path`、`file_count`、`total_bytes`、`manifest_sha256`、`sha256sums_sha256`，其中 `sha256sums_sha256` 指 `SHA256SUMS.txt` 的哈希）。`package_manifest.json` 的 `file_count` 和 `total_bytes` 统计的是 **payload 文件**，不含 `package_manifest.json`、`SHA256SUMS`、`SHA256SUMS.txt` 三个元数据文件；`package_file_count` 为 `payload_count + 3`。如果 `build_packages` 在创建 `<NEW>` 后的复制/核验过程中抛出异常，它会删除未完成的 `<NEW>` 再重新抛出（在创建 `<NEW>` 之前失败则本就不产生该目录），这与 `reproduce` 保留失败现场并写 `passed=false` 的策略不同。

### 7.2 两个包用途不同

- **轻量展示包 `robot-arm-harness-v1.0-demo`**：定位是“拷给别人直接双击 `index.html` 看”。它**不带 `v1.py`、不带运行依赖和完整实验源码**，所以不要在这个目录里运行 `python v1.py demo`；文档里出现的运行命令应到完整包中使用。它包含 MIT `LICENSE`，但不包含 `.gitignore`；若要单独公开这个目录，发布者仍需按实际用途确认许可与仓库配置。
- **完整复现候选包 `robot-arm-harness-v1.0`**：包含 `v1.py`、源码、白名单测试与复算/复现所需冻结证据。`.venv`、`.git`、`.env`、`__pycache__`、视频文件、私有讨论和无关历史 `results` 目录不在白名单内。当前打包器已为完整包做好与 `delivery/public_check.py` 的兼容（含 `SHA256SUMS.txt` 和生成 `.gitignore`），并有对应测试核对。

### 7.3 白名单测试与 388 历史测试数的关系

开发工作区在 4.1 记录过 **388 项全量开发测试**通过（开发工作区历史记录文件 `results/phase4-1/unittest.txt`，当前未纳入白名单导出）。完整包只复制 `pack.py: FULL_TESTS` 指定的测试文件。当前为 **11 个文件**：`test_capability.py`、`test_evolution.py`、`test_generation.py`、`test_feedback.py`、`test_lower.py`、`test_delivery_pair.py`、`test_delivery_showcase.py`、`test_delivery_reproduce.py`、`test_delivery_pack.py`、`test_delivery_acceptance.py`、`test_delivery_public_check.py`，用测试加载器可装载 **78 项**测试（若维护者后续调整白名单，以导出包 `package_manifest.json` 的 `extra.tests` 字段和实际运行输出为准）。因此：

- 在完整包根目录运行 `python -B -X utf8 -m unittest discover -q`（或 `-m unittest -q`），以**退出码为 0、输出 OK** 以及测试输出打印的实际 `Ran N tests` 为准。
- 不要把 388 当作白名单包必须跑出的测试数；其中 `test_delivery_pack.py` 会临时构建包并在子进程中跑隔离测试，耗时比单纯算术单测更长。包内 `package_manifest.json` 的 `extra.tests` 字段列出了实际打包的测试文件名。

### 7.4 校验导出包是否完整

在完整包目录中可用 `pack.py` 自带的校验函数（只读）：

```powershell
python -B -X utf8 -c "from delivery.pack import verify_package_metadata; m=verify_package_metadata('.'); print(m['name'], m['file_count'], m['total_bytes'])"
```

在安装依赖或写入输出之前检查干净目录。校验函数同时核对两份清单、实际文件集合、字节数及逐文件摘要。对新打包的目录运行 `python -B -X utf8 delivery/public_check.py . --preflight`，预检允许尚未生成验收摘要，`release_ready` 为 false。对带有公开验收摘要的完整发布目录，去掉 `--preflight` 并确认 `release_ready` 为 true。原始验收日志与公开摘要的区别见[公开检查清单](OPEN_SOURCE_CHECKLIST.md)。

---

## 8. 干净副本验收与 `validation/summary.json`

### 8.1 它与普通本地复现的区别

在本机原开发目录里跑通 `audit` 或 `reproduce`，仍可能隐式依赖原目录中未导出的文件（例如某个 import 或配置恰好从原目录找到）。干净副本验收要证明的是：**只拿导出包，放到原开发目录之外，在禁止读取原开发目录的隔离规则下，也能完成环境同步、测试、展示、现场 demo 和（默认）完整复现，且运行过程不改动包内源文件。**

项目中的 `delivery/acceptance.py` 执行这个流程：

1. 要求 `--candidate` 是含 `v1.py` 的完整包目录，并且**位于 `--development-root` 之外**（不能等于或位于原开发目录内）；`--out` 必须尚不存在。
2. 将 `--candidate` 原样复制到 `<OUT>/repository/`，记录初始文件树哈希，在 `<OUT>/logs/` 中记录每条命令的日志。
3. 在 `<OUT>/repository/` 中执行 `uv sync --locked --python 3.11`，创建该副本自己的 `.venv`。
4. 生成一个临时 `sitecustomize.py`（放在 `<OUT>/guard/`）注入 Python 审计钩子，拦截对 `--development-root` 原目录的 `open / listdir / scandir / stat` 访问。先跑 **`isolation-probe`**（故意尝试读原开发目录的 `pyproject.toml`），要求它**必须失败且报出 `Forbidden original-workspace access`**，以证明隔离钩子确实生效，而不是摆设。
5. 随后在同一隔离环境（`PYTHONPATH` 指向该 guard）中依次运行：
   - `python -B -X utf8 -m unittest discover -v`（名称 `tests`）
   - `python -B -X utf8 v1.py showcase --out <OUT>/showcase`
   - `python -B -X utf8 v1.py demo --live --out <OUT>/demo`
   - 默认还运行 `python -B -X utf8 v1.py reproduce --out <OUT>/reproduce`；只有显式传 `--skip-reproduce` 才跳过。
6. 最后比较复制后目录哈希是否仍与初始候选包一致（忽略 `.venv` 和 `__pycache__`），得到 `source_tree_unchanged`，并**无论成功还是失败**写出 `<OUT>/summary.json`。

### 8.2 如何运行并把结果放到 `validation/summary.json`

`acceptance.py` 把汇总写在它自己的 `--out` 目录下的 `summary.json`。因此要让标准相对路径为 `validation/summary.json`，就让 `--out` 指向名为 `validation` 的新目录。

示例：在开发根目录外部准备一个干净父目录（用相对路径占位），把完整候选包复制或放置在该目录外、且不在开发目录内的位置，然后在开发根目录执行：

```powershell
# 假设完整候选包位于开发根目录外的 ../pkg-candidate/robot-arm-harness-v1.0
# 且 ../validation 尚不存在
python delivery/acceptance.py `
  --candidate "../pkg-candidate/robot-arm-harness-v1.0" `
  --development-root "." `
  --out "../validation"
```

验收结束后查看 **`../validation/summary.json`**。若在别的验收工作区把 `--out` 直接命名为 `validation`，对应文件就是该工作区下的 `validation/summary.json`。

### 8.3 `validation/summary.json` 字段与判读

`schema` 为 `robot-arm-harness-clean-acceptance-v1`：

- `status`：`"passed"` 或 `"failed"`。任何一步抛异常都会进入 `except` 记录 `status="failed"`、`error`（并在 `finally` 写完 summary 后重新抛出异常，使进程非零退出）。
- `wall_seconds`：整个干净验收的总耗时秒数（注意：验收 summary 用 `wall_seconds`；`reproduce/summary.json` 用 `elapsed_seconds`；时间都以这些实际文件为准）。
- `python` / `platform` / `repository_files` / `repository_bytes`：验收时的运行版本与候选包规模记录。
- `source_tree_unchanged`：复制出的 `repository/` 中除 `.venv`、缓存外的文件树哈希是否与验收前一致（期望 `true`）。
- `isolation`：`enabled: true`、`development_tree_reads: "denied"`；`probe` 只有在探针按预期被拦截时才记 `"passed"`（若 `environment` 阶段就失败，可能仍为 `"not_run"`，同时总状态为 failed）。
- `reproduce`：布尔值，表示本次是否包含完整 `reproduce`（默认 `true`；用了 `--skip-reproduce` 则为 `false`）。
- `commands`：每个阶段一条记录（`name`、`command`、`returncode`、`wall_seconds`；若 acceptance 主流程失败，还会追加一条 `name: "acceptance"` 的错误记录）。正常通过时应看到 `environment`、`isolation-probe`、`tests`、`showcase`、`demo`，完整验收还包含 `reproduce` 的全部执行记录；其中只有 `isolation-probe` 的 `returncode` 为非零才是**预期内**（`run(..., expect_failure=True)` 专门检查它非零且日志含拦截标记），其余步骤都应为 `0`。

判断标准：

- **完整干净验收通过**：`status == "passed"`、`reproduce == true`、`source_tree_unchanged == true`、`isolation.development_tree_reads == "denied"` 且 `isolation.probe == "passed"`，各非探针命令返回码为 0。
- 若只看到 `reproduce == false` 的通过记录，只能说明做了跳过完整复现的快速干净检查，**不能宣称完整复现已在干净环境验收**。
- 本文档写作时**不预先声称**该验收已通过；向他人报告状态或把 `validation/summary.json` 放入交付材料前，先打开该文件确认实际内容，并注意不要把其中的本机私有绝对路径原样公开（`summary.json` 的 `commands` 与 `environment` 阶段日志会记录机器路径，公开时需留在内部验收档案或脱敏）。

---

## 9. 故障排查速查表

| 现象 / 报错关键字 | 常见原因 | 正确处理 |
|---|---|---|
| `FileExistsError: Output already exists` | `--out` 指向已存在目录（包括上次失败留下的目录或空目录） | 换一个新目录名，如加日期时间后缀；不要手工清空后重跑来覆盖证据链 |
| `Output cannot be inside protected directory` | 把 `--out` 写进了 `results/`、`harness/`、`delivery/` 或 `.venv/` 下 | 改成根目录下的 `out-...` 或项目外的新目录 |
| `Output cannot be the project root or its ancestor` | `--out .`、`--out ..` 等指向项目根本身或上级目录 | 指定一个尚不存在的子目录路径 |
| `ModuleNotFoundError`、包版本不对、`requires-python` 冲突 | 用了系统 Python 3.12+ 或别的虚拟环境，或未同步锁定依赖 | 运行 `uv sync --locked --python 3.11`，并用 `.venv/Scripts/python.exe --version` 或 `python -c "import sys;print(sys.executable)"` 核对解释器路径 |
| `uv` 提示 lock 需要更新 / 依赖 hash 不符 | 加了 `--upgrade`、`--reinstall` 改写或手工改过 `pyproject.toml` 依赖，或网络镜像内容异常 | 去掉升级参数，重新执行 `uv sync --locked --python 3.11`；确认 `pyproject.toml` 与 `uv.lock` 未被本地改动 |
| `Missing required frozen evidence`、`Missing or unreadable frozen input`、`Whitelist sources missing` | 包内证据文件缺失、只拷了部分目录、文件是 Git LFS 指针而非真实内容，或路径不在完整包内 | 回到完整包 `robot-arm-harness-v1.0` 核对 `package_manifest.json` 与 SHA-256 清单；若用了 Git LFS，先执行 `git lfs pull` 再复现；缺文件不能靠从别处凑假数据 |
| `Design hash chain mismatch`、`Grade evidence chain mismatch`、`SHA256SUMS mismatch` | 冻结输入被编辑过、换行被编辑器自动转换、文件损坏，或混入初版 v1 目录 | 用原始干净包重新校验哈希；不要改 `verification.json` 里的哈希去“配合”被改文件 |
| `Frozen runtime source changed`、`evolution_monitor.py differs from collector`、`Formal grader source differs from grade verification` | 修改了历史运行时被钉住的 Python 源码（如 `harness/`、`arm.py`、`evolution_monitor.py`、`generation_cells.py`）后尝试复现 3.9 配对页 | 在未改动的完整交付副本中复现。若要研究新变体，应另开代码分支与新实验协议、新输出目录，并明确那是新实验而不是历史复现 |
| `Audit modified frozen phase4-1 archive files`、`recount differs` | 进程试图写入历史 4.1 目录，或历史 4.1 存档/记录不完整 | 确认 `results/phase4-1` 只读完整；不要在 `audit` 运行时用其他进程写入该目录；改用原始完整包 |
| `glfw`、`OpenGL`、`mujoco.Renderer` 初始化失败、离屏上下文报错或画面异常 | 在 Windows 无桌面会话 / 服务会话 / Session 0、显卡驱动异常，或某些远程会话环境中无法创建 MuJoCo 渲染上下文 | `demo` 与 `showcase`/`package` 的生成步骤都需要 `mujoco.Renderer`。请在登录的交互式桌面会话、正常显卡驱动下运行；先运行不需要渲染器的 `audit` 验证证据链。若只是要**观看**离线展示或回放，直接拷贝已生成好的 `index.html` / `replay.html` 双击即可，无需在观看机器上生成渲染帧 |
| `ProcessPoolExecutor` 卡住、Windows 子进程递归或报主模块导入错误 | 从交互式解释器、`python -c` 或不带 `if __name__ == "__main__":` 的脚本中调用 4.1 训练 | 用文档给出的标准入口 `python v1.py reproduce --out NEW`（它有主入口保护），不要直接在交互式 REPL 里调用 `run_reproduce` |
| 运行中途 Ctrl+C，或进程被系统杀死 | 人为中断、断电或内存不足 | 保留残留目录作诊断；不要把没有 `summary.json` 或 `passed` 非 true 的目录当成功。4.1 重放默认开最多 4 个 worker，机器内存紧张时可先关闭其他大型程序再在新 `--out` 重试 |
| `unittest` 测试数与 388 不同 | 导出包只含 `FULL_TESTS` 白名单测试 | 看退出码是否为 0、是否打印 `OK` 以及 `package_manifest.json` 的 `extra.tests`；开发全量 388 是历史规模 |
| 命令退出码非 0，但 `--out` 下找到了某个 `verification.json` | 流程在写完全部最终校验前失败，中途文件只是阶段产物 | 始终以 CLI 退出码和顶层 `summary.json`（`passed`/`status`）为准；部分子目录存在不等于整体验收通过 |
| Markdown 在 GitHub 网页上点不开证据文件 | 文档里写的是相对于项目根目录的证据路径（行内代码或文字路径），或被白名单排除的历史文件未在包内 | 按行内给出的项目根相对路径在本地打开对应文件；轻量 demo 包不保证包含 `results/`，查原始轨迹请用完整包 |

---

## 10. 最短推荐操作顺序

如果只有 10–20 分钟（视机器而定，实际耗时看各次输出记录）：

```powershell
# 1. 按锁文件建环境
uv sync --locked --python 3.11
$py = ".\.venv\Scripts\python.exe"

# 2. 生成离线展示（含证据核验与存档回放渲染）并双击 out-showcase/index.html
& $py -X utf8 v1.py showcase --out out-showcase

# 3. 现场实跑原版与候选（默认 --live）
& $py -X utf8 v1.py demo --live --out out-demo-live

# 4. 离线复算冻结证据
& $py -X utf8 v1.py audit --out out-audit

# 5. 包内白名单单元测试
& $py -B -X utf8 -m unittest discover -q
```

需要验证“别人拿包也能完整重现”时，再执行：

```powershell
# 6. 完整物理复现（耗时与输出以 out-reproduce/summary.json 的 elapsed_seconds / stage_seconds 为准）
& $py -X utf8 v1.py reproduce --out out-reproduce

# 7. 白名单打包
& $py -X utf8 v1.py package --out out-package
```

最后按第 8 节在禁止读取原开发目录的隔离条件下跑 `delivery/acceptance.py`。**交付验收以 `validation/summary.json` 为准**；在此之前，本机各命令跑通是“本地复现证据”，干净副本验收则看那份独立验收汇总。
