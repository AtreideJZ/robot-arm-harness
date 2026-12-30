# 机械臂为什么在放下方块前停住了？

[下载离线演示](https://github.com/AtreideJZ/robot-arm-harness/releases/download/v1.0.0/robot-arm-harness-v1.0-demo.zip) · [五分钟讲稿](lab/docs/PRESENTATION.md) · [完整技术报告](lab/docs/TECHNICAL_REPORT.md) · [复现指南](lab/docs/REPRODUCING.md)

双击解压后的 `index.html`。如果已克隆仓库，打开 `lab/index.html`。在双栏回放中选择 **9800275**，暂停在第 64 步。

| 第 21 步 · 试提成功 | 第 64 步 · 准备下放 | 第 75 步 · 候选完成 |
|:---:|:---:|:---:|
| ![夹起方块](docs/assets/step-21.webp) | ![夹指仍接触方块](docs/assets/step-64.webp) | ![方块落在目标圈内](docs/assets/step-75.webp) |

前 64 步，两边执行了完全相同的动作。此时方块相对夹爪偏移了 **10.15 mm**，原版监测器报告可能滑移，门禁拒绝第 65 步。右图只来自候选轨迹。

## 1. 同一个观测，为什么有两种决定？

原版看总偏移。候选把水平与竖直方向分开检查，同时参考夹指开度。这一次的偏移几乎全在水平方向，竖直方向只有约 0.13 mm。候选允许继续下放，最终方块距目标约 11.52 mm。

切换到 **9800037**。两边都在第 75 步放好了方块。这条对照能帮我们区分“规则允许继续”和“每次都需要改动作”。

## 2. 训练有效，为什么还要拒绝升级？

| 阶段 | 原版 | 候选 | 系统决定 |
|---|---:|---:|---|
| 10 类任务，每类 8 个实例 | 76/80 | 80/80 | 找到下放误拦，进入验证 |
| 普通验证批 | 80/80 | 80/80 | 看不出收益，保留原版 |
| 针对弱项另设的独立最终批 | 69/80 | 80/80 | 挽回 11 次，零退化，允许显式启用 |

最后一批合计多走了 124 步。题目特意覆盖容易触发误拦的条件，结果不能直接推广到一般抓放任务。可查看[普通批判定](lab/results/phase3-8-release/assessment.json)与[定向批判定](lab/results/phase3-9-release-v2/assessment.json)。

## 3. 给系统两次根据反馈调整策略的机会

这次换成执行器目标被改写的问题。系统先把复查阈值调到 25.0 mm，第二轮再加入停机取证。定向出题组与均衡随机组走了同一条路径。

| 共同验收的 120 个起点 | 初版 | 第一轮 | 第二轮 |
|---|---:|---:|---:|
| 定向出题 | 94 | 109 | 120 |
| 均衡随机出题 | 94 | 109 | 120 |

这里统计的是**重置验证后受控放置**。原回合有 109 次环境判定成功，其中只有 70 次符合严格受控放置条件。两种出题方式打平，训练例 `13400126` 仍有一次无法用目标冲突解释的停机。[查看两轮判定](lab/results/phase4-1/assessment.json)

## 4. 自己跑一遍

在仓库根目录用 Python 3.11 和 uv 执行以下命令。每次使用新的输出目录。

```bash
uv sync --locked --python 3.11
uv run --locked python v1.py demo --live --out out-demo
```

打开 `out-demo/replay.html` 查看新跑的两组对照。要读代码，可从[调度循环](lab/harness/loop.py)、[监测候选](lab/evolution_monitor.py)和[反馈策略](lab/feedback_policy.py)开始。两个候选分别验证，默认控制保持原样。

[返回英文首页](README.md) · [中文项目说明](lab/README.md) · [实验边界](lab/docs/LIMITATIONS.md)
