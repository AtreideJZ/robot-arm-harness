# 第三方来源与许可说明（THIRD PARTY NOTICES）

> **范围与核对责任声明**：本文件列出 Robot Arm Harness v1.0 锁文件 `uv.lock` 中的全部第三方包版本、上游来源、本机安装 wheel 元数据（`License-Expression` / `License` / License Classifier）以及 wheel 内附带许可证文件所反映的许可信息，并说明 MuJoCo 与 Fetch 机器人模型的来源。
>
> 本文件**不收录所有第三方许可证的完整正文**，也不替代各包发行物内的 `LICENSE` / `COPYING` / `NOTICE` / `LICENSES_THIRD_PARTY.md` 原文。许可证元数据字段为空时，结论来自 wheel 内许可证文件首行或 License Classifier，已在表中注明核对方式。再分发前，你（发布者）有责任以实际分发的 wheel 版本重新核对这些文件并保留所需版权声明、许可证文本与第三方归属。本文不构成法律意见。

核对基准：项目 `pyproject.toml`（`requires-python = ">=3.11,<3.12"`，`uv` 配置 `package = false`）与 `uv.lock`（`requires-python = "==3.11.*"`）。`uv.lock` 固定了每个包的 sdist 与 wheel URL 及 SHA-256；复现时使用 `uv sync --locked` 可验证安装字节未被替换。项目自身的源码采用**白名单源码导出**，正常情况下**不包含 `.venv` 或上述第三方二进制文件**，而是由使用者在本地通过 `uv` 从 PyPI 安装。

---

## 1. 直接依赖（`pyproject.toml`）

| 包 | 锁定版本 | 用途 | 核对到的许可证信息 | 上游来源与备注 |
|---|---:|---|---|---|
| `gymnasium` | 1.4.0 | RL/机器人环境接口与 `FetchPickAndPlace-v4` 容器 | MIT（元数据 `License: MIT License`；wheel `dist-info/licenses/LICENSE` 为 MIT） | <https://github.com/Farama-Foundation/Gymnasium> |
| `gymnasium-robotics` | 1.4.2 | Fetch 机器人环境与模型资产入口 | 代码包 MIT（元数据 `License: MIT License`；wheel `dist-info/licenses/LICENSE`）；**资产目录另有来源说明，见第 3 节** | <https://github.com/Farama-Foundation/Gymnasium-Robotics> |
| `mujoco` | 4.2.0 | MuJoCo Python 绑定入口 | Apache-2.0（元数据 `License-Expression: Apache-2.0`；wheel 含 `LICENSE` 与 `LICENSES_THIRD_PARTY.md`） | <https://github.com/google-deepmind/mujoco> |
| `numpy` | 2.4.6 | 向量与数值计算 | 复合 SPDX 表达式：`BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`（来自 `License-Expression`；wheel 还包含多项子组件 LICENSE/COPYING） | <https://github.com/numpy/numpy>；再分发二进制需保留随附各子组件许可文本 |
| `imageio-ffmpeg` | 0.6.0 | 视频编码辅助与随 wheel 下载的 FFmpeg 可执行文件 | 包装器 Python 代码为 BSD-2-Clause（元数据 `License: BSD-2-Clause`，wheel `LICENSE` 首行 `BSD 2-Clause License`）；**随附 FFmpeg 可执行文件另有 GPL 许可，见第 2 节** | <https://github.com/imageio/imageio-ffmpeg> |
| `pillow` | 13.0.0 | 图像处理 | `MIT-CMU`（元数据 `License-Expression: MIT-CMU`；wheel `LICENSE`） | <https://github.com/python-pillow/Pillow> |

`pyproject.toml` 声明 `dependencies` 共以上 6 项；运行时启动时若看到上游关于 AdroitHand 环境奖励版本的提示，它来自 `gymnasium-robotics` 导入时的通知，本项目实际使用的是 `FetchPickAndPlace-v4`，与 AdroitHand 无关。

---

## 2. `uv.lock` 中全部第三方包（21 个）

下表覆盖 `uv.lock` 除根包 `robot-arm-lab` 之外的全部 **21 个第三方包**（包含第 1 节 6 个直接依赖，便于一次核对完整闭包）。“元数据未填 License 字段”表示 wheel METADATA 里没有 `License` 文本或 `License-Expression`，表中相应结论依据同 wheel 的 LICENSE 文件和/或 License Classifier。锁文件中的版本必须与上表一致。

| 包 | 版本 | 依赖关系 / 被谁引入 | 本机 wheel 核对到的许可 | wheel 内许可文件位置（典型）与注意事项 |
|---|---:|---|---|---|
| `cloudpickle` | 3.1.3 | 传递依赖（`gymnasium`） | BSD-3-Clause（`License-Expression`；LICENSE 文件开头说明源自 `cloud` 项目） | `cloudpickle-3.1.3.dist-info/licenses/LICENSE` |
| `farama-notifications` | 0.0.6 | 传递依赖（`gymnasium`） | MIT（License Classifier `MIT License`；LICENSE 文件首行 `MIT License`，版权 Farama Foundation 2023） | `farama_notifications-0.0.6.dist-info/licenses/LICENSE` |
| `glfw` | 2.11.1 | 传递依赖（`mujoco`） | MIT（元数据 `License: MIT`，Classifier MIT；LICENSE.txt） | `glfw-2.11.1.dist-info/licenses/LICENSE.txt`；pyGLFW 包装器 MIT，若二进制包内含 GLFW 动态库还应核对 GLFW 自身 zlib/libpng 许可（以 wheel 内实际文件为准） |
| `gymnasium` | 1.4.0 | 直接依赖 | MIT | `gymnasium-1.4.0.dist-info/licenses/LICENSE` |
| `gymnasium-robotics` | 1.4.2 | 直接依赖 | 代码 MIT | `gymnasium_robotics-1.4.2.dist-info/licenses/LICENSE`；模型资产来源另见第 3 节 |
| `imageio` | 2.38.2 | 传递依赖（`gymnasium-robotics`） | BSD-2-Clause（`License-Expression`；wheel LICENSE） | `imageio-2.38.2.dist-info/licenses/LICENSE` |
| `imageio-ffmpeg` | 0.6.0 | 直接依赖 | 包装器 BSD-2-Clause；**随附 FFmpeg 二进制为 GPL 构建** | `imageio_ffmpeg-0.6.0.dist-info/licenses/LICENSE` 只覆盖包装器代码，不能用它替代 FFmpeg 二进制的许可 |
| `jinja2` | 3.1.6 | 传递依赖（`gymnasium-robotics`） | BSD-3-Clause（Classifier `BSD License`；LICENSE.txt 为标准 BSD 三条款结构，版权 2007 Pallets） | `jinja2-3.1.6.dist-info/licenses/LICENSE.txt` |
| `markupsafe` | 3.0.4 | 传递依赖（`jinja2`） | BSD-3-Clause（`License-Expression`） | `markupsafe-3.0.4.dist-info/licenses/LICENSE.txt` |
| `mujoco` | 4.2.0 | 直接依赖 | Apache-2.0（`License-Expression`） | `mujoco-4.2.0.dist-info/licenses/LICENSE` 与同目录 `LICENSES_THIRD_PARTY.md` |
| `mujoco-core` | 4.2.0 | 传递依赖（`mujoco`） | Apache-2.0（`License-Expression`） | `mujoco_core-4.2.0.dist-info/licenses/LICENSE` 与同目录 `LICENSES_THIRD_PARTY.md` |
| `mujoco-studio` | 4.2.0 | 传递依赖（`mujoco` 4.2.0 声明） | Apache-2.0（`License-Expression`） | `mujoco_studio-4.2.0.dist-info/licenses/LICENSE` 与 `LICENSES_THIRD_PARTY.md`；另依赖 `mujoco-studio-wasm` 和 `websockets` |
| `mujoco-studio-wasm` | 4.2.0 | 传递依赖（`mujoco-studio`） | Apache-2.0（`License-Expression`） | `mujoco_studio_wasm-4.2.0.dist-info/licenses/LICENSE` 与 `LICENSES_THIRD_PARTY.md`；wasm 包内第三方组件须看其附带清单 |
| `numpy` | 2.4.6 | 直接依赖 | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | `numpy-2.4.6.dist-info/licenses/` 下除主 `LICENSE.txt` 外还有 `libdivide`、`pythoncapi-compat` 等多个许可文件，再分发 wheel/二进制时必须整体保留该目录 |
| `packaging` | 26.4 | 传递依赖（`gymnasium-robotics`） | `Apache-2.0 OR BSD-2-Clause`（`License-Expression`，二选一） | `packaging-26.4.dist-info/licenses/` 内含 `LICENSE`、`LICENSE.APACHE`、`LICENSE.BSD`；选择其中一种许可再分发时遵守对应条款 |
| `pettingzoo` | 1.28.0 | 传递依赖（`gymnasium-robotics`） | MIT（元数据 `License: MIT License`） | `pettingzoo-1.28.0.dist-info/licenses/LICENSE` |
| `pillow` | 13.0.0 | 直接依赖（也被 `imageio` 依赖） | `MIT-CMU`（`License-Expression`） | `pillow-13.0.0.dist-info/licenses/LICENSE`；若二进制轮子捆绑图像编解码库，以该文件中的第三方说明为准 |
| `pyopengl` | 4.0.0 | 传递依赖（`mujoco`） | BSD-3-Clause（`License-Expression`） | `pyopengl-4.0.0.dist-info/licenses/license.txt`；该文件开头含明确的非容错/不应用于危及生命财产安全场景的警示，进一步说明不能把本仿真栈直接当作安全认证的硬件控制栈 |
| `setuptools` | 84.2.1 | 传递依赖（`gymnasium-robotics`） | MIT（`License-Expression`）；**内含 vendored 子包许可** | `setuptools-84.2.1.dist-info/licenses/LICENSE`，以及 `setuptools/_vendor/*-*.dist-info/LICENSE`；若分发 setuptools 包需保留 vendored 许可 |
| `typing-extensions` | 4.16.0 | 传递依赖（`gymnasium`、`pettingzoo`） | PSF-2.0（`License-Expression`） | `typing_extensions-4.16.0.dist-info/licenses/LICENSE`（文件含历史许可说明段落） |
| `websockets` | 17.4 | 传递依赖（`mujoco-studio`） | BSD-3-Clause（`License-Expression`） | `websockets-17.4.dist-info/licenses/LICENSE` |

### 2.1 为什么不逐字复制许可证正文

1. 本项目以源码形式白名单导出，不捆绑上述 wheel；用户在自己的机器上通过 `uv sync --locked` 从 PyPI 下载原 wheel，原 wheel 自带许可证文件和 `LICENSES_THIRD_PARTY.md` 会原样落到本地 `.venv`。
2. 有些包的许可由**多个子组件许可证叠加**组成（典型如 NumPy、setuptools vendored 目录、MuJoCo 的 `LICENSES_THIRD_PARTY.md`、Pillow 二进制轮子捆绑库），手工抄一份主许可证正文反而会漏掉子组件归属，造成“看似完整实则缺漏”。
3. 若未来决定把 `.venv` 或某些 `.whl` 作为 release 附件一起上传，应直接从这些 wheel 的 `.dist-info` 目录机械收集并附带全部 LICENSE/NOTICE/third-party 清单，而不是只复制本表中的 SPDX 字符串。

### 2.2 重点风险提示：随 `imageio-ffmpeg` 安装的 FFmpeg 二进制

在本项目当前 Windows x86_64 `.venv` 中实际查询 `imageio_ffmpeg.get_ffmpeg_exe()` 并运行其 `-version`，得到：

- 可执行文件相对路径（在 `imageio_ffmpeg` 包下）：`binaries/ffmpeg-win-x86_64-v7.1.exe`（具体文件名随操作系统、CPU 架构和版本平台标签变化）；
- 版本行：`ffmpeg version 7.1-essentials_build-www.gyan.dev Copyright (c) 2000-2024 the FFmpeg developers`；
- 编译配置包含：`--enable-gpl --enable-version3 --enable-static ... --enable-libx264 --enable-libx265 ...`。

这意味着：

- `imageio-ffmpeg` 的 Python 封装代码是 BSD-2-Clause，**但它携带的这份 FFmpeg 构建启用了 GPL 及 version3 配置并静态链接了 GPL 相关编码器组件**。
- 不要把开发机的 `.venv` 原样压缩上传到公开网盘或 GitHub Release；否则你会把 GPL 二进制连同其他第三方包一起再分发，需要满足相应 GPL 源代码提供和许可文本义务。
- 推荐公开方式：只发布白名单源码（不含 `.venv`），在 README 写明 `uv sync --locked --python 3.11`，由复现者让 `uv` 直接从 `uv.lock` 指定的 PyPI wheel 拉取。若核心复现不需要 MP4 录像（例如 `showcase` 单文件离线页和 `demo` 轨迹回放），更不必把 FFmpeg 可执行文件放进源码包。

---

## 3. MuJoCo 与 Fetch 模型来源

### 3.1 MuJoCo 物理引擎

- 当前锁定版本为 `mujoco==4.2.0`（DeepMind 开源后由 `google-deepmind/mujoco` 维护，PyPI 包名 `mujoco`；4.2.0 wheel 在锁文件中还声明了 `mujoco-core==4.2.0` 和 `mujoco-studio==4.2.0` 等依赖）。代码许可证按 wheel 元数据与附带 LICENSE 为 **Apache-2.0**，并附带 `LICENSES_THIRD_PARTY.md`。
- 项目早期模型资产来源链中曾出现 MuJoCo 1.40（`roboti.us`）字样，那属于历史模型来源注释，不代表当前运行引擎版本；当前实际安装版本以 `uv.lock` 的 `4.2.0` 和 `manifest` 中记录的 runtime 版本为准。
- MuJoCo 物理引擎模拟刚体动力学，本项目不修改引擎二进制，也不把引擎源码放进白名单源码包。

### 3.2 Fetch 机器人模型（FetchPickAndPlace-v4）

- 环境来自 `gymnasium-robotics==1.4.2` 的 `MujocoFetchPickAndPlaceEnv`（环境注册 ID `FetchPickAndPlace-v4`），模型 XML 位于安装包 `gymnasium_robotics/envs/assets/fetch/`（`pick_and_place.xml` 引入 `shared.xml`、`robot.xml`，网格位于 `../stls/fetch`，纹理位于 `../textures`）。
- 上游包内 `gymnasium_robotics/envs/assets/LICENSE.md` 对 **Fetch Robotics** 的原说明为：Fetch 模型基于 Fetch 提供的模型（链接指向 `https://github.com/fetchrobotics/fetch_ros/tree/indigo-devel/fetch_description`，上游仓库为 `fetchrobotics/fetch_ros`），并由 **OpenAI** 改编和优化（adapted and refined by OpenAI）。
- **重要核对点**：该 `LICENSE.md` 中紧随 Fetch 段落后的完整 Apache-2.0 正文位于 **ShadowHand** 小节，其版权与说明明确写的是 ShadowHand 相关代码与 Vikash Kumar / University of Washington。因此：
  - 我们**不**据此断言 Fetch 机器人模型本身适用同一个 Apache-2.0 文本，也不虚构它的 SPDX 标识；
  - `gymnasium-robotics` 发行包的 Python 代码许可证是 MIT，这不自动等于其中每一个第三方机器人模型的网格与描述文件都可独立按 MIT 自由再授权；
  - 本项目的白名单源码导出**不复制** `.venv` 中的 Fetch XML/STL/纹理资产文件，复现时由 `gymnasium-robotics` 官方 wheel 提供，避免脱离原发行包单独再分发模型文件。
- 如果未来要在公开仓库里直接附带 `envs/assets/fetch/` 下的 XML、STL、PNG 纹理或模型再导出文件，应先核对：
  1. `gymnasium-robotics` 仓库当前 `envs/assets/LICENSE.md` 和相关环境文档是否补充了 Fetch 资产许可；
  2. 上游 `fetchrobotics/fetch_ros`（以及历史 OpenAI gym/robotics 改编仓库）中的模型许可声明；
  3. 若截图/视频/内嵌回放帧被单独提取用于宣传物料，确认画面中模型外观素材的使用没有超出相应条款。一般学术研究展示中渲染得到的场景截图与把原始网格资产重新打包再分发是不同情形，但如有疑问应向权利人或许可文件确认。

---

## 4. Python 运行时、标准库与系统字体

- 本项目要求 **Python 3.11.x**。Python 解释器本身采用 PSF License（CPython 及其部分包含组件有各自附加许可文本，见 <https://docs.python.org/3/license.html>）。源码交付不捆绑 Python 解释器；若制作自带 Python 运行时的便携包，需附带 Python 安装目录中的 `LICENSE.txt`。
- 项目代码仅使用 Python 标准库和 `pyproject.toml` 声明的依赖；单元测试使用标准库 `unittest`，离线回放使用浏览器原生 HTML/CSS/JavaScript 能力（若某些历史页面内嵌了第三方前端脚本，需在导出该 HTML 前单独检查内嵌库的许可注释）。
- 历史录像或截图若使用 Windows 自带字体（如微软雅黑、Segoe UI）进行栅格化排版，字体文件属于操作系统，不在源码仓库分发范围内；不要把 `.ttf` / `.ttc` 系统字体文件复制进仓库。

---

## 5. 公开前逐项核对动作（给发布者）

- [ ] 打开交付包的 `uv.lock`，确认表中 21 个第三方包的版本与 lock 一致；若你之后升级了任何依赖，运行 `uv lock` 后必须重新生成本表许可核对，而不是沿用旧版本结论。
- [ ] 在用于公开构建的临时环境中执行 `uv sync --locked --python 3.11`，抽查每个第三方包 `.dist-info` 下的 `licenses/` 或 `LICENSE*` 文件都存在；特别是 `mujoco*` 的 `LICENSES_THIRD_PARTY.md`、`numpy` 的子许可目录、`setuptools/_vendor/` 许可。
- [ ] 确认准备上传的源码目录**不含 `.venv`**，因此不会把 `ffmpeg-win-x86_64-v7.1.exe`（GPL 配置构建）或 Fetch 模型资产意外传上去。
- [ ] 若导出页面内嵌了第三方 JS 库或截取了外部界面，逐一查看内嵌文件头部 license banner 与包内声明。
- [ ] 添加你自己选定的项目 `LICENSE` 后，确保本 `THIRD_PARTY_NOTICES.md` 与项目许可证同时保留在公开仓库中；不要把第三方依赖许可误写成对第三方代码授予你项目许可证。
