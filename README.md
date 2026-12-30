# Robot Arm Harness

A CPU-only Fetch robotics project that uses failed pick-and-place runs to test new monitoring rules. Replay the same observation under two policies and see exactly why one stops and the other proceeds.

**[Offline demo · 3.63 MB](https://github.com/AtreideJZ/robot-arm-harness/releases/download/v1.0.0/robot-arm-harness-v1.0-demo.zip) · [中文成果展示](SHOWCASE.md) · [Technical report (中文)](lab/docs/TECHNICAL_REPORT.md) · [Release](https://github.com/AtreideJZ/robot-arm-harness/releases/tag/v1.0.0) · [MIT](LICENSE)**

| 21 · Lift | 64 · Check the grip | 75 · Release |
|:---:|:---:|:---:|
| ![Fetch lifts the orange cube](docs/assets/step-21.webp) | ![Both fingers still touch the cube above the target](docs/assets/step-64.webp) | ![The revised policy releases the cube inside the green ring](docs/assets/step-75.webp) |

**Would you stop at step 64?** In run `9800275`, the cube has shifted 10.15 mm relative to the gripper. The original monitor flags a possible slip and blocks step 65. The revised monitor accounts for the direction of motion and finger opening. It allows the arm to finish placing the cube with 11.52 mm of final position error.

## Results

| Experiment | Outcome | What changed |
|---|---|---|
| Ordinary validation | 80/80 → 80/80 | Both monitors completed every task. The system kept the original. |
| Targeted holdout | **69/80 → 80/80** | The revised monitor recovered 11 tasks with zero regressions and 124 extra steps in total. |
| Two rounds of feedback | **94 → 109 → 120** of 120 | Both task selection methods chose the same two updates and tied on controlled placements after reset and verification. |

The first two experiments score the original episode. The third allows resets and measures a different outcome. Both updates are opt-in and were evaluated separately. All runs use local rules in MuJoCo simulation, with no model training, API calls or physical robot. [Evaluation limits](lab/docs/LIMITATIONS.md)

## Try it

**Just watching?** Unzip the [offline demo](https://github.com/AtreideJZ/robot-arm-harness/releases/download/v1.0.0/robot-arm-harness-v1.0-demo.zip) and open `index.html`. If you cloned this repository, open `lab/index.html` directly. The interactive viewer is in Chinese.

**Running the simulation?** With [uv](https://docs.astral.sh/uv/) installed, run these commands from the repository root.

```bash
uv sync --locked --python 3.11
uv run --locked python v1.py demo --live --out out-demo
```

Open `out-demo/replay.html` and select step 64. Try the control run `9800037` to see both policies finish together. Each command requires a new output directory.

```bash
# Recompute decisions from the frozen evidence
uv run --locked python v1.py audit --out out-audit

# Rerun the targeted holdout and both rounds of feedback
uv run --locked python v1.py reproduce --out out-reproduce
```

## Explore the project

- [Harness](lab/harness/) · planning, skill admission, monitoring and action gating
- [Evaluation](lab/delivery/reproduce.py) · scoring, replay checks and physical reproduction
- [Frozen evidence](lab/results/) · per-case outcomes and [validation summary](lab/validation/summary.json)
- [Architecture](lab/docs/ARCHITECTURE.md) · [Reproduction guide](lab/docs/REPRODUCING.md) · [Third-party notices](lab/docs/THIRD_PARTY_NOTICES.md)

The [v1.0.0](https://github.com/AtreideJZ/robot-arm-harness/tree/v1.0.0) release is preserved byte for byte under `lab/`. Paths in its Chinese guides are relative to that directory. To verify a clean checkout, run `python -B -X utf8 lab/delivery/public_check.py lab` before writing anything inside it.

Related work · [Robot RSI Lite](https://github.com/AtreideJZ/robot-rsi-lite) explores how a navigation agent reuses spatial experience across tasks.
