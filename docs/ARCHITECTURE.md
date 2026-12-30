# 架构说明：机械臂 Harness 与跨回合改进闭环

本文说明 **Robot Arm Harness v1.0** 的单回合执行系统（Harness）、包围它的跨回合改进过程（本项目限定的 RSI 形态）、两者的文件与接口边界，以及人和程序各自决定什么。读者不需要先读开发过程报告。

---

## 1. 什么是这里的 Harness，什么是这里的改进

**Harness** 是把“一个目标”变成“受约束的物理执行”的外层运行机制。它不只是控制算法，也不只是日志器，而是负责：

- 定义任务与公开观测契约；
- 在技能边界请求计划、检查准入、签发和撤销计划版本；
- 将获准技能展开为固定运动基元，并在每一步下发前由 Gate 审核；
- 用 Monitor 根据公开观测判断持物证据，拒绝过期证据、越序样本和越权动作；
- 调用仿真工具，保存请求动作、实发动作、公开观测、规划事件、Monitor/Gate 记录；
- 在回合结束后由独立判分器读取接触与终态信息判定成败。

**跨回合改进** 是在这些轨迹之上运行的一套离线实验协议：能力画像 → 限定范围候选 → 训练/安全性筛选 → 出题与普通对照 → 独立留出验收 → 保留原版、回滚或 opt-in 接受。

本项目把它视为一种**有界 RSI（递归自我改进）工程切片**：系统改进了“下一次任务如何选择检查点顺序之外的监测解释”或“失败后选择怎样复查”的策略，而改进规则、修改空间、候选参数和验收标准仍由人给定。它没有改写自己的源代码，没有更新神经网络权重，也没有证明能自主发明任意新机制。

---

## 2. 全景图：两个循环与一条受控通道

```mermaid
flowchart TB
  subgraph H["循环一 · 单回合执行 Harness（默认路径稳定）"]
    T["TaskSpec / 目标 / 检查点 / 后访要求"] --> L["调度器 harness/loop.py"]
    L --> D["Planning 请求与准入 harness/dispatch.py + admission.py"]
    M["可选路线记忆 RouteMemory（主线为空）"] -.只提供偏好.-> D
    D --> P["GlobalPlanner 提出完整技能后缀"]
    P --> V{"准入与预算检查通过?"}
    V -->|否| S["停机并记录原因（不回退偷跑旧计划）"]
    V -->|是| G["Gate 签发计划版本 / 审核 Intent"]
    G -->|拒绝| S
    G -->|放行| SK["Skill Cursor 生成下一控制步提议"]
    SK --> B{"执行前 Gate.before"}
    B -->|拒绝| S
    B -->|放行| E["harness/fetch.py → MuJoCo FetchPickAndPlace-v4"]
    E --> O["PublicObs（25维观测中的位置与夹指量）"]
    O --> N["Monitor.after 更新持物证据"]
    N --> G
    O --> L
    E -.动作、观测、接触轨迹.-> R["离线判分与轨迹记录（接触真值不进控制环）"]
  end

  subgraph EVO["循环二 · 跨回合改进（离线、冻结、成对、留出）"]
    R --> DS["冻结训练证据（题单、原始轨迹、判分、独立续跑）"]
    DS --> CP["能力画像 capability_profile.py"]
    CP --> CG["候选网格与训练/安全性筛选 evolution_select.py"]
    DS --> TG["出题规则 task_generation.py / feedback_policy.assign"]
    CG --> AD["隔离适配器 evolution_monitor.py 或版本化复查策略 feedback_policy.py"]
    TG --> SU["分层验证套件：训练 / 安全性 / 普通验证 / 定向 / 最终或共同验收"]
    AD --> SU
    SU --> J["独立判分与门禁重放 evolution_grade.py / capability_grade.py / verify_grade.py"]
    J --> RV["版本决定 evolution_release.py / generation_release.py / feedback decide"]
    RV -->|无增益或退化| K["keep_original / 回滚（默认不变）"]
    RV -->|满足全部门槛| A["accept_candidate_opt_in（显式加载才生效）"]
  end

  A -.显式 opt-in 适配器，不改 demo.py 默认.-> AD2["下一次实验入口加载被接受版本"]
  AD2 -.作为隔离 Checks/策略接入.-> N
  S -.停机轨迹.-> DS
```

图中两条虚线反馈值得特别区分：

- **规划器读取的路线记忆**（`harness/experience.py`）在 3.3/3.4 试过文本/规则式路线偏好，但 3.4 因独立验收未胜过最近点规划器而回滚；3.7–3.9 正式主线使用空路线记忆。
- **3.9 的 `axes_2mm` 与 4.1 的 `25.0+stop`** 都不是默认门禁的一部分：前者通过继承 `Checks` 的子类在 `lower` 后重解释特定告警，后者作用于原回合结束后的重置验证与纠正流程。

---

## 3. 循环一：单回合执行 Harness 的数据流

### 3.1 公开观测与“看不见的东西”

`harness/contracts.py` 定义不可变数据结构：

- `TaskSpec(task, goal_xyz_m, reference_z_m, max_steps, max_retries=0)`：任务类型（`place` 或 `hold`）、终点、参考高度、控制步上限和允许重试次数。
- `PublicObs(step, grip_xyz_m, block_xyz_m, finger_joints, goal_xyz_m)`：控制器可见的全部状态，全部来自仿真公开观测 `observation[0:3]`、`observation[9:11]`、`achieved_goal` 与 `desired_goal`。
- `StepResult(obs, terminated, truncated)`：一次控制步后的结果。

仿真环境中每个控制步是 **40 ms**（`dt=0.04 s`），内部含 **20 个 2 ms 物理步**（`n_substeps=20`）。门禁与 Monitor 的运行输入只有公开观测、阶段和计划版本；**接触真值、奖励、`info["is_success"]`、故障注入标签都不进入控制器或 Monitor**。

`harness/fetch.py` 是环境所有权边界：

- `open_fetch(...)` 上下文管理器负责一次 `reset`、限制 `max_steps`（50 或 80）与 `max_retries`（0 或 1），退出后禁止继续使用旧回调或旧快照。
- `checked_action(proposal)` 在转成 `float32` 前检查形状为 4、数值有限且在 `[-1, 1]`，避免舍入掩盖越界指令。
- 故障夹具（如首次抓空 `--miss first`、搬运单步张爪 `--drop-step`）在工具层替换实际夹爪通道，同时把请求值与实发值都写入事件日志；Monitor 只看到故障造成的物理后果。
- `episode.result(reason)` 只能在环境关闭后调用，把完整轨迹交给离线判分。

### 3.2 规划、准入、签发与撤销

以双检查点搬运为例，目标是在最终落点之前依次访问空中检查点 A `(1.32, 0.63)`、B `(1.27, 0.81)`（`harness/checkpoints.py`），顺序可为 AB 或 BA，另有后访约束 `visit_last`。判到站要求一段搬运末尾连续两个公开样本满足 Monitor `held` 且三维位置误差均不超过 `25 mm`（`radius_m=0.025`）。

流程如下：

1. **请求与隔离**（`harness/dispatch.py: Planning`）：在技能边界把 `DecisionContext`（或带后访更新的 `UpdatedContext`）深拷贝到独立线程队列，设置超时（默认 `2 s`，合法范围 `(0, 60]` 秒）。规划器拿不到仿真环境、执行器或判分器句柄。
2. **生成提议**（`harness/planner.py`）：规划器实现协议 `propose(context) -> Proposal`。`Proposal` 带 `request_id`、`plan_version`、`attempt_id`、`based_on_step`、`skill`、`target`、完整后缀 `plan` 和可选距离估计 `estimates_m`。`GlobalPlanner` 基于公开几何估计 AB/BA 全程长度。
3. **准入审核**（`harness/admission.py`）：核对请求号、计划版本、attempt、步号、合法技能、目标、完整后缀、当前持物证据、剩余预算和门禁状态。`allow_revision` 只控制被拒提议的有限纠错重问；外部新约束触发的重问是另一条路径。
4. **版本提交与撤销**（`harness/loop.py`）：只有调度器能把回复变成 `Decision` 并调用 `Gate.new_plan()` 签发版本。
   - 在 3.2.3 / 3.7 的后访场景中，第 21 步原 `CarryTo` 计划先签发（例如 v2），在创建搬运 `Cursor` 之前公开 `OrderUpdate`。
   - 调度器立即 `Gate.revoke()`，并用旧版本发一个 `Intent("carry", ...)` 给 `Gate.review` 做不运动探测；只有返回 `stale_plan` 才继续。
   - 随后向规划器发送带 `OrderUpdate` 的新上下文，核验新回复后签发 v3。**如果修订失败，旧路线不会接管，任务停止。**

### 3.3 技能展开、逐步门禁与 Monitor 状态机

`harness/skills.py` 只把获准技能映射为固定基元序列，不让规划器直接输出关节力矩：

- `Pick`：`approach(6) → descend(5) → grasp(3) → lift(7)`，共 21 步；
- `CarryTo(target)`：`carry(13)` 到指定检查点；
- `Place`：`lower(6) → release(3) → retract(6)`，共 15 步；
- `Hold`：`hold(5)`。

`Cursor` 用 smoothstep（三次 Hermite 插值）在当前 `Move` 的起点与终点间插值，`arm.command` 再按当前位置误差生成四通道控制量。每执行一步前，`loop.py` 先构造 `Intent(stage, based_on_step, attempt_id, plan_version)`，经 `Checks.before` / `Gate.review` 审核；拒绝则记录 `gate_blocked`、`blocked_stage` 和 `rejected_step`，**被拒绝的下一步不会调用环境 `step`**。

`harness/checks.py` 中默认 `Monitor` 的关键判据（`Limits`）：

- 试提确认：手相对抓取时升高至少 `8 cm`；若方块高度相对初始参考上升不超过 `1 cm` 判为 `empty`（抓空）；若方块上升不足 `8 cm` 或相对夹爪漂移达到 `10 mm` 判为 `unknown / inconsistent_lift`；其余满足条件的试提判为 `held / lift_followed`。
- 搬运/下放/持稳锚点固定为试提确认时的 `anchor`，不逐帧重置锚点，防止慢滑移“洗白”。
- `possible_slip`：相对锚点的三维总漂移 `drift >= 10 mm`，且尚未达到失物判据时，`Monitor` 给出 `unknown / possible_slip`。Gate 对非 `held` 的持物状态拒绝继续搬运或释放。
- 强失物保护：`drift >= 50 mm`，或 `drift >= 20 mm` 同时开度变化绝对值 `>= 15 mm`，锁存为 `lost / relative_motion_lost`。
- 开度变化绝对值 `>= 15 mm` 但未达强失物判据：`unknown / aperture_changed`；之后未重新确认试提则保持 `needs_new_lift`。

3.9 的候选正是在这个接口上做的窄修改：原版把下放过程中的正常横向跟随误差与真实滑移都汇聚到同一个 10 mm 总量警戒线上，而候选只在 `lower` 阶段把特定 `following / possible_slip / needs_new_lift` 重解释为水平 `<12 mm`、竖直 `<4 mm`、开度提示 `<2 mm` 的阈值组合，再交回原 Gate。

---

## 4. 循环二：跨回合改进与版本治理

### 4.1 3.7 → 3.8 → 3.9：从监测误拦到 opt-in 接受

这条链路的每一步都有独立程序和机器可读产物：

1. **能力基线**（`capability_baseline.py`）：冻结 10 类任务 × 8 实例。执行前冻结题单、种子与终点，失败实例不删不换；离线判分 `capability_grade.py` 重放门禁、核对到站与终态。
2. **能力画像**（`capability_profile.py`）：只读训练证据，按预声明规则找“至少 2 次失败、每个失败题型有成对正反例、检查点和搬运持物合规、独立续跑全部成功、规划与后访无失败证据”的故障簇。3.8 唯一选中 `lower_monitor`。
3. **候选生成与选择**（`evolution_select.py` + `evolution_monitor.py`）：候选只改下放偏移解释。训练上要求 80/80、4 次挽回、0 退化；开发安全性上要求持稳组零误拦、原及时报警不新增迟/漏、共同窗口迟/漏严格减少。1 / 1.5 / 2 mm 前序指标相同，按声明顺序取较大的 `2 mm`。
4. **分层验证与拒绝**（`evolution_suite.py`、`evolution_safety.py`、`evolution_grade.py`、`evolution_release.py`）：`axes_2mm` 通过训练与独立安全性验证，但普通新验证批原版和候选都 80/80，触发 `keep_original`，最终测试保持封存（0 次运行）。
5. **按缺口出题**（`task_generation.py`、`generation_suite.py`）：只读 3.7 训练档和 3.8 画像，从公开复位几何选出 `west_x_leg_m2 >= 0.048660727894975234`，按风险侧与近边界外侧配额生成 80 题。与普通题组在相同 160 次执行预算下比较；定向组产生 11 个基线失败和 4 个混合组，达到打开新最终测试的条件。
6. **独立最终与 opt-in 发布**（`generation_cells.py` v2 混合组修正、`generation_compare.py`、`generation_release.py`）：新独立最终批 `69 → 80`，11 挽回、0 失去，写入 `accept_candidate_opt_in`，`defaults_changed` 不变（默认入口仍原版）。候选哈希、题单哈希、原始记录哈希和规则哈希被绑定到发布证据。

### 4.2 4.1：反馈驱动的两轮策略更新

4.1 把“修改”从下放监测换成了释放后重置验证策略。底层在线监测、门禁、原回合任务都没有被替换；每次策略在诊断后请求重置验证（原样复跑、密集回读、每 2 ms 快速纠正或组合），评分看最后一次重置验证是否达到严格受控放置。

- **修改空间**（`feedback_policy.py: CUTS, options`）：开度阈值候选 `25.805 mm（base）/ 25.5 / 25.0 / 24.5 mm / 全查`，以及附加 `+stop` 停机取证。规则只允许把开度阈值往更低方向调（或切全查），或在未加 `+stop` 时加一次 `+stop`；每轮最多改变一项，不强制一定更新。
- **反馈读取**（`feedback_policy.py: choose`）：程序只读取**本组、本轮**的公开诊断与重置回执逐例指标，不读任务 ID、注入参数或另一组成绩。候选必须让写入时视角（0 ms 初诊）挽回数大于 0，且两个视角（0 ms 与 38 ms）相对本轮起始版和原回合成功都没有退化。
- **排序**：依次按 0 ms 挽回多、38 ms 挽回多、两视角验证执行总数少、回读数少、声明选项顺序早。
- **出题**（`assign`）：定向组用本组剩余失败按残差扰动类别均衡分配（某类耗尽后轮换）；随机组在全部 16 种扰动类别上均衡分配并用固定种子打乱。两组每轮都有 80 题，其中 40 题为无扰动正常题。
- **共同验收**：两组从同一个 `base`（`layered`）出发，各自产生两轮版本路径并冻结到 `versions.json` 后，才在同一个 120 题共同批上评估初版 `base`、4.0.1 的参考 `inspect_all`（记作 `all`）和两组候选版本。所有版本在相同动作请求上共享物理执行，按最后一次验证评分。

### 4.3 判分边界与共享执行

两套案例使用不同的“成功”定义，架构上故意分开：

| 口径 | 使用位置 | 判定要点 |
|---|---|---|
| 完整任务成功（3.7 / 3.8 / 3.9） | 原回合在线执行 | 计划走完、两站按约束访问、搬运持物、终态位置与稳定、按要求释放/持稳；判分器重放门禁，不把 `plan_complete` 当作充分条件。诊断用独立续跑单独存档，不改原成绩 |
| 原回合环境成功（4.1 `original`） | 第 66 步扰动下的第一次原始执行 | 仿真终局满足环境放置目标与基础检查；**不**保证释放前最后 10 ms 一直有双指接触 |
| 严格受控放置（4.1 `controlled`） | 每次原始或重置验证尝试 | 任务成功，释放前最后 10 ms（五个积分采样点）持续双指接触、位置误差 ≤25 mm、未提前触桌且按要求释放。原回合后每个策略每视角最多两次验证，原样复跑也计入 |

在 4.1 中，写入时（0 ms）初诊和延迟 38 ms 初诊是**同一物理任务上的两个诊断视角**，每个起点只算一个任务实例，不能把两个视角相加成 240 个独立起点。两种视角的动作计划或纠正路径可以不同，因此回读数和验证执行数按视角分别报告。

---

## 5. 世界模型、轨迹预测与事后改进的区别

项目中容易混淆的三种“预测/推演”：

1. **几何路线估算**：`GlobalPlanner` 用当前方块/夹爪位置和目标点算欧氏距离与顺序代价，不做接触动力学推演，不是世界模型。
2. **物理动作重放 / 反事实分支**：另开相同种子的 MuJoCo 环境，按记录动作或候选策略推进，用来检验前缀是否一致、继续原技能能否完成、候选门禁会如何决策。它依赖环境本身，不是学出来的世界模型，且结果只供离线评估或重置验证。
3. **决策前世界模型**：在动作执行前预测未来状态分布并用于规划。本项目机械臂主线**没有训练或使用这种模型**；它采用的是“执行后从轨迹、门禁与对照实验提取规则/策略，再经独立验收用于后续版本”的路径。

同样，这里的“经验”有两种含义：3.3/3.4 的路线偏好文本/规则属于显式记忆注入，已回滚；3.8–3.9 与 4.1 保留下来的则是**版本化的代码参数与局部决策规则**（例如 `CandidateChecks` 配置和 `25.0+stop` 策略标识），通过显式入口加载。

---

## 6. 人决定什么，程序决定什么

| 环节 | 程序自动完成 | 人仍然决定 |
|---|---|---|
| 单回合任务与预算 | 按 TaskSpec、剩余步数和技能长度检查预算与重抓条件 | 任务类型、检查点位置、后访语义、50/80 步上限、是否允许一次重抓 |
| 计划与准入 | GlobalPlanner 提出后缀与顺序；准入器检查结构、版本、约束与预算 | 可用技能集、规划器类型、超时上限、是否允许修订重问、约束优先级 |
| 逐步安全 | Monitor 根据公开观测算持物/漂移/开度；Gate 按规则放行或拒绝 | 10 mm / 15 mm 等保护阈值的设计、哪些信号算强失物、故障注入方式 |
| 能力画像 | 从冻结训练证据筛故障簇、匹配正反轨迹、列出排除项与反证条件 | 什么算一个能力簇、入选阈值（如至少两次失败）、必须满足的续跑与反证规则 |
| 修改候选 | 在候选网格中按排序规则选出候选；在 4.1 中按反馈指标选择下一版本 | 候选参数网格（0.75–3 mm、25.5–24.5 mm 等）、允许修改的组件（监测或重置策略）、禁止修改的安全边界 |
| 出题与采样 | 按学习到的几何阈值或剩余失败分布生成配额、做起点去重与历史排除 | 风险规则允许用的特征类型、风险/对照配额（40+40）、每组 40 正常题等结构 |
| 验收与发布 | 检查配对得失、安全性、起点隔离、哈希、预算和重复轮次，输出机器可读决定 | 各层通过门槛（如“有增益且零退化”“胜过全部对照”）、留出集何时开封、是否允许 opt-in |
| 默认切换与公开 | 代码中默认入口保持原版；opt-in 只写入独立适配器/版本记录 | 是否在生产/新任务中显式加载候选、是否把候选合到一起、是否公开代码或发布新仓库 |

---

## 7. 关键文件与接口速查

下表路径均相对于项目根目录。冻结实验证据中的 `sources` / `runtime.sha256` 记录了这些文件在对应实验时的 SHA-256；改动其中任何一个被钉住的文件，相关历史发布核验会拒绝把新代码冒充旧证据。

| 文件 | 主要类 / 函数 | 职责与边界 |
|---|---|---|
| `arm.py` | `plan`、`command`、`sample`、`evaluate` | 基础运动规划、控制量生成、轨迹采样与离线终局判分；`ENV_ID = "FetchPickAndPlace-v4"` |
| `harness/contracts.py` | `TaskSpec`、`PublicObs`、`StepResult`、`InvalidAction` | 控制器与环境之间共享的不可变值对象 |
| `harness/fetch.py` | `open_fetch`、`public_obs`、`checked_action`、`reset_fetch` | 独占仿真环境、公开观测裁剪、动作范围校验、事件与接触记录；接触只供离线判分 |
| `harness/loop.py` | `execute`、`run` | 调度技能 `Cursor`、处理 `OrderUpdate` 撤销与重签发、调用 Gate 前后审核、保存决策事件 |
| `harness/planner.py` | `Planner` Protocol、`Proposal`、`DecisionContext`、`UpdatedContext`、`GlobalPlanner` | 技能边界规划接口；回复不携带执行权限 |
| `harness/dispatch.py` | `Planning.choose`、`Planning.executed` | 深拷贝上下文、超时隔离、提案序列化、调用准入、记录规划事件 |
| `harness/admission.py` | `available`、`rejection` | 核对计划后缀、技能可用性、预算、持物证据、版本与后访约束 |
| `harness/skills.py` | `Skill`、`STEPS`、`Cursor`、`recovery_steps` | 把技能展开为固定 `Move` 序列并做重抓步数预估 |
| `harness/checkpoints.py` | `CheckpointTask`、`OnlineCheckpointTask`、`OrderUpdate`、`arrival` | 双检查点定义、后访更新对象和连续两样本到站确认 |
| `harness/checks.py` | `Limits`、`Monitor`、`Gate`、`Check`、`Intent`、`Checks` | 持物状态机、计划版本撤销、重抓审核、逐步放行/拒绝 |
| `harness/route_score.py` | `score_route` | 离线核对声明顺序、物理到站顺序和后访约束 |
| `evolution_monitor.py` | `configs`、`warning`、`CandidateChecks`、`execute_layout`、`physical` | 3.8/3.9 隔离候选：`CandidateChecks` 继承 `Checks`，仅在 `lower` 后替换三类偏移告警解释；显式加载 |
| `capability_profile.py` | 画像入口 | 只读 3.7 训练证据选择故障簇（3.8 选中 `lower_monitor`） |
| `evolution_select.py` / `evolution_release.py` | 选择与发布入口 | 候选网格筛选、训练/安全/普通验证分层门槛；产生 `keep_original` 等决定 |
| `task_generation.py` / `generation_suite.py` | 规则学习与题单生成 | 从训练复位几何学习风险阈值，冻结风险/对照配额与历史排除 |
| `generation_cells.py` / `generation_release.py` | v2 判分与发布入口 | 按实际组大小判混合组（`0 < current < 实际组实例数`），输出 `accept_candidate_opt_in` |
| `feedback_policy.py` | `options`、`first`、`next_action`、`choose`、`assign`、`decide` | 4.1 单因素候选集、重置请求/后续动作、按本组反馈排序、出题和共同验收比较 |
| `feedback_run.py` | `manifest`、`batch`、`experiment` | 冻结互斥起点与源文件哈希，执行 R1/R2 两组更新与共同验收；支持 `run` / `verify` / `replay` |
| `recount_41.py` / `results/*/audit/recount.json` | 独立复算入口与存档复算结果 | `recount_41.py` 在白名单根目录源码内；各阶段历史 `recount.json` 在白名单证据内。部分 `results/*/audit/recount.py` 脚本仅保留于开发工作区，完整包内统一用 `python v1.py audit --out NEW` 重算 |

---

## 8. 为什么不把候选直接写进默认控制器

默认控制器不变是实验设计的一部分，而不是发布未完成的小疏漏：

1. **归因清晰**：如果默认入口被悄悄改掉，后续对照就分不清收益来自被测候选还是夹带改动。3.8/3.9 通过子类适配器只替换一处规则，3.7 原版轨迹才能作为严格前缀对照。
2. **接受范围有限**：3.9 的接受限于定向构造的搬运任务族；普通随机任务上本来就可能满分，候选的额外行为（如下放继续走）在别的接触条件下可能带来风险。opt-in 要求使用者明确知道自己在测哪一个候选。
3. **回滚可追溯**：`keep_original`（3.8）和回滚（3.4）与 `accept_candidate_opt_in`（3.9、4.1）走同一类版本记录。保留失败决定可以防止下一轮换题或调阈值反复撞同一个门槛。
4. **两者不能默认叠加**：`axes_2mm` 改变的是原回合下放门禁解释；`25.0+stop` 改变的是释放后重置验证流程。一个减少了原回合停机，另一个通常在第 66 步扰动后的重置回合里评分，合并后分母、故障暴露率和评分口径都会改变，必须重新预注册并独立验收。
