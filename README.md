<div align="center">

# 谛听 · FaceGuard

**以静听万象，以慧辨真伪。**

在本机逐脸检查照片的 AI 生成与面部篡改，回看视频里的可疑片段。

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Windows](https://img.shields.io/badge/Desktop-Windows_10%2F11-355349?logo=windows&logoColor=white)](#快速开始)
[![License: MIT](https://img.shields.io/badge/License-MIT-b59b65.svg)](LICENSE)
[![Status](https://img.shields.io/badge/Status-Development_Preview-729786)](#版本与获取方式)

[快速开始](#快速开始) · [功能介绍](#功能介绍) · [能力边界](#能力边界) · [项目文档](#项目文档) · [参与贡献](#参与贡献)

</div>

![谛听工作台左侧导入媒体，中央为水墨湖面与谛听，右侧展示两项检测结果](docs/images/workbench.webp)

<p align="center"><em>谛听工作台的早期预览。截图保留了当时的庭景与按钮布局，当前界面以运行结果为准。</em></p>

## 这是什么？

FaceGuard 分别回答两个问题。一张脸是否由 AI 整体生成？是否出现换脸或局部篡改的迹象？照片同时检查两项，视频检查采样帧中的面部篡改。结果按人脸和画面定位，方便逐条核对并保存中文报告。

**检测结果只提供复核线索。** 模型分数不能当作真假概率，未检出提示也不能证明文件真实。程序不识别个人身份。

## 本次主分支更新

2026 年 12 月 27 日，[cuixw67](https://github.com/cuixw67) 在[桌面版交付](https://github.com/pocket996/faceguard/tree/codex/faceguard-desktop-20261227)后，为批量检测增加了按筛选范围启动和重试的功能。第十二阶段还可固定一批带来源标注的照片，用两个已安装的整脸生成模型逐张对照，查看新增误报与漏报。命令行支持核对清单指纹、设置验收条件和导出结果。详见[项目日志](LOG.md)和[验收记录](docs/EXPERIMENTS.md#phase12)。

## 功能介绍

| 想做什么 | 操作方式 |
| --- | --- |
| [批量预检与检测](docs/TEAM_QUICKSTART.md#batch) | 拖入照片和视频，按 `Ctrl+B` 打开队列，按名称、媒体类型和状态筛选，按需暂停、继续或重试 |
| [双模型回归评测](docs/TEAM_QUICKSTART.md#regression) | 在队列中点「回归评测」，保存本机照片清单、比较两个模型的判定，或用 `scripts/run_regression.py` 自动复跑 |
| 查看检测依据 | 点击照片人脸框或视频风险时间轴。按住看原图，切换 Grad-CAM 热力图，回放采样点前后的画面 |
| [视频时序复核](docs/TEAM_QUICKSTART.md#sequence) | 在视频结果页点「时序复核」，按人脸位置跟随轨迹、核对触发片段的两帧，慢放原片并标记需要补采的区间 |
| [人工复核](docs/TEAM_QUICKSTART.md#manual-review) | 记录误报、漏报和定位问题。可补标漏脸、重新定位或补采视频区间，保留初次判分 |
| [检测报告与案例](docs/TEAM_QUICKSTART.md#cases) | 在证据图谱里核对画质、判分和复核意见，预览 PDF 或导出 TXT。按 `Ctrl+K` 从统计图回查原批次 |
| [连续复核](docs/TEAM_QUICKSTART.md#case-round) | 按场景或问题筛出待核实的意见，核对原图、视频帧和人脸框。按 `Ctrl+Enter` 保存并进入下一条。可暂停、继续、回看跳过项，结束前可导出本轮 PDF 或 TXT 报告 |
| [检测结果对比](docs/TEAM_QUICKSTART.md#batch-diff) | 按 `Ctrl+H`，点「对比上次」或勾选两批。按变化筛选，点一行定位双栏对照，导出全部 TXT |
| [案例交叉分析](docs/TEAM_QUICKSTART.md#case-analysis) | 按 `Ctrl+K` 进入「统计分析 → 交叉分析」，按场景、任务查看疑似误报、漏报与定位问题。也可从对比页限定两批，分别查看甲、乙的意见 |
| [整理本机数据](docs/TEAM_QUICKSTART.md#phase7) | 在历史中搜索、分类或收藏。在设置里检查原件、重新关联、备份和恢复 |
| 实时取景 | 从摄像头或本机视频预览人脸位置和五点，不录制、不新增历史，不作真假判定 |

### 工作台、设置与隐私

首次空库启动时，右侧会显示可收起的“三步上手”。点击开始检测，谛听会俯耳倾听。结束后仍停留在工作台，点击右侧入口再进入详情。技术信息、减少动态效果和实验模型分别放在设置里。切换候选后需要重新检测。

媒体在本机处理。普通模式保存文件路径、检测结果和复核意见。请在导入敏感素材前进入“设置 → 隐私与文件 → 临时模式”。临时历史保存在内存，预览可能使用临时文件。导出的报告及系统访问记录会保留。**备份未加密，也不包含原片**，请分别妥善保管。

![早期设置界面，当前版新增隐私与文件、备份与恢复和快捷操作分区](docs/images/settings.webp)

### 不检测时，也可以是一只桌宠

将工作台收起为透明小窗口，双击角色即可返回。开启“减少动态效果”时角色保持静止。

<p align="center">
  <img src="docs/images/desktop-pet.webp" alt="谛听透明桌宠，带照片、视频与展开按钮" width="300">
</p>

## 版本与获取方式

| 版本 | 获取方式 |
| --- | --- |
| 当前桌面版 | 从 `main` 获取源码和模型，按下方说明启动。已配置 Miniforge `faceguard` 环境的用户可直接双击 [run_app.cmd](run_app.cmd) |
| 当前 Windows x64 CPU 便携包 | 按[构建说明](docs/BUILD_RELEASE.md)在本机生成。完整解压后运行 `FaceGuard.exe`。本次代码合并未发布新 Release |
| [v0.1.0 Windows CPU 预览版](https://github.com/pocket996/faceguard/releases/tag/v0.1.0) | 旧版界面，功能与当前工作台不同。GitHub 的 Source code 压缩包仅提供源码 |

## 快速开始

以下步骤适用于 Windows 10 / 11 x64 和 Python 3.11。日常检测可使用 CPU，无需训练数据。

### 1. 获取新版源码

```powershell
git clone --branch main https://github.com/pocket996/faceguard.git
cd faceguard
py -3.11 -m venv .venv
```

### 2. 安装依赖

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-cpu.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
```

如果使用兼容的 NVIDIA 显卡，将第一份依赖清单换为 `requirements-gpu.txt`。CUDA / 驱动、FFmpeg 与环境验收步骤见 [环境指南](docs/TEAM_ENV_SETUP.md)。

### 3. 启动应用

```powershell
.\.venv\Scripts\python.exe run_app.py
# 也可以双击根目录 run_app.cmd

# 以透明桌宠模式启动
.\.venv\Scripts\python.exe run_app.py --pet
```

在左侧选择照片或视频，点击“开始检测”，完成后在右侧查看概览。首次检测会加载并核验模型，需要一些等待时间。

稳定资源位于 `weights/runtime/`，实验候选位于 `weights/generation-candidates/`。请保留模型、清单、配置和许可证的原始字节。视频和三维场景仍依赖本机编解码器和图形驱动。首次体验可按[演示流程](docs/TEAM_QUICKSTART.md#demo)核对照片、短片和无脸画面。

### 命令行使用

```powershell
# 照片：分别分析生成与篡改
.\.venv\Scripts\python.exe scripts/predict_official.py "C:\media\photo.jpg" --task both --device cpu --output outputs/photo-result.json

# 视频：采样检查换脸 / 面部篡改
.\.venv\Scripts\python.exe scripts/predict_official.py "C:\media\clip.mp4" --task manipulation --device cpu --output outputs/video-result.json
```

输入应包含可检测的人脸。没有可分析的人脸时，程序会提示无法判断。

## 它如何工作？

```mermaid
flowchart LR
    A["照片 / 视频"] --> B["本机读取与视频采样"]
    B --> C["YuNet 检脸与裁脸"]
    C --> D["整脸生成检测 · 照片"]
    C --> E["换脸 / 面部篡改 · 照片与视频"]
    D --> F["各自阈值与逐脸结果"]
    E --> F
    F --> G["工作台 / 详情 / 热力图"]
    F --> H["本机历史与中文报告"]
```

两项检测使用独立的 ResNet18 分支。稳定生成模型主要覆盖 FLUX / SD3.5，篡改模型主要来自 FaceForensics++ 视频帧。视频按实际采样点分析人脸外观，未采样处不会插值生成结论。

## 能力边界

- **新来源可能漏报，真实照片也可能误报。** 陌生生成器、压缩、侧脸、遮挡、模糊和小脸都可能影响结果。参见[公开场景实测](docs/EXPERIMENTS.md#field-20261227)。
- **热力图只显示相对关注强度。** 无法据此认定红区被修改或划定篡改边界。
- **视频采样有覆盖上限。** 短暂篡改可能漏掉。当前不提供整段 AI 生成视频的通用判定。
- **任务以人脸为主。** 无脸风景、商品图等场景不在已验证范围内。
- **复核意见需要核实。** 案例库按问题筛出的意见数量无法用来估计模型准确率。实验候选需按同一来源和划分对照检出与误报。

## 项目文档

| 想了解什么 | 阅读入口 |
| --- | --- |
| 界面操作、快捷键与常见问题 | [使用说明](docs/TEAM_QUICKSTART.md) |
| CPU / GPU 安装与环境验收 | [环境指南](docs/TEAM_ENV_SETUP.md) |
| 模型来源与适用范围 | [模型卡](docs/MODEL_CARD.md) |
| 数据准备、训练与复现 | [数据准备](docs/data-setup.md) · [训练指南](docs/TRAINING.md) |
| 评测结果与已知不足 | [实验记录](docs/EXPERIMENTS.md) |
| 角色、场景与素材制作 | [资源说明](src/faceguard/ui/assets/README.md) |
| 当前使用限制 | [能力与限制](docs/PROJECT_LIMITATIONS_PLAIN.md) |
| 项目历史 | [LOG.md](LOG.md) |

### 代码结构

```text
run_app.py / run_app.cmd    桌面应用入口
src/faceguard/
  inference/               正式推理与模型解释
  ui/                      QML 界面、三维角色与场景
weights/                   运行模型、候选与配套文件
scripts/                   命令行、训练与审计工具
tests/                     自动化检查
docs/                      使用、环境、模型与实验文档
LOG.md                     项目日志
reference_run/             只读历史归档，仍有部分训练兼容依赖
```

正式桌面应用从根目录启动，推理不依赖参考归档。部分训练和审计脚本仍只读引用归档源码。数据集、虚拟环境和本机 `outputs/`、`artifacts/` 不随仓库分发。项目素材统一放在 `D:\datasets\faceguard`，按[数据准备](docs/data-setup.md)配置。

## 参与贡献

欢迎通过 [Issues](https://github.com/pocket996/faceguard/issues) 提交问题或建议，或从 `main` 新建分支发起 Pull Request。

- **反馈问题**时提供版本、系统、CPU 或 GPU、复现步骤与脱敏日志。人脸示例请使用有权公开的素材，避免提交私人图片和敏感路径。
- **提交改动**时说明行为变化与验证结果。模型改动请附来源、划分、阈值与实验条件。
- **运行检查**时在安装好依赖的项目根目录执行以下命令。涉及界面时，请另外核对实际窗口。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 许可证与致谢

自有代码采用 [MIT License](LICENSE)。第三方模型、训练数据、框架与素材有各自适用的条款。分发前请核对对应授权。

感谢 PyTorch、torchvision、OpenCV / YuNet、Qt / PySide6 以及有关公开数据集和重建工具的贡献者。模型来源、适用范围与许可说明见[模型卡](docs/MODEL_CARD.md)。
