# RecText（NVIDIA CUDA / AMD DirectML 通用精简版）

批量音视频转文字工作台。**单一轻量发行包（约 330 MiB），同时支持 NVIDIA CUDA 与 AMD DirectML。解压后双击 `start.bat` 启动，无需另装 Python。** 首次启动自动识别显卡，并按需联网补齐运行库、模型和媒体工具，也支持使用已有的本地文件。

## 适用显卡
- **NVIDIA CUDA**：基础包自带轻量环境，启动时通过 DXGI 识别 NVIDIA 显卡（无需提前载入 CUDA 库），按需联网补齐 `PyTorch 2.10 + CUDA 12.8` 运行库后再执行真实 CUDA 运算自检。默认开启 BF16 / FP16 半精度；显存不超过 10500 MiB 时自动启用半精度。
- **AMD DirectML**：开箱即用（内置 `onnxruntime-directml 1.24.4` 与 CPU 版 `torch`），默认 AED 高精度，支持 CTC 极速。语音编码、CTC 和方言分类使用 DirectML，AED 解码、语音分段和标点由 CPU 辅助。须在目标 AMD 显卡上验证驱动兼容性。
- 每次启动都进行显卡检测，关闭模型预加载也不例外。双显卡都可用时优先 CUDA；若仅 AMD 模型齐全，则优先 DirectML。不会沿用旧版手动选卡设置。不支持 Intel 显卡或纯 CPU 转写。
- **系统要求**：Windows 10 / 11（64 位）

## 运行库补齐（NVIDIA CUDA）
检测到 NVIDIA 显卡但尚未安装 CUDA 运行库时，启动弹窗会列出「CUDA 运行库」（`PyTorch 2.10 + CUDA 12.8`，下载约 2.67 GiB，安装过程需预留约 8 GB 可用磁盘空间）。点击「下载补齐」后会自动按序下载、支持暂停与续传、在阿里云镜像 / 南京大学镜像 / PyTorch 官方 R2 之间自动回退，通过 SHA-256 校验后以原子替换方式安装到 `.venv\Lib\site-packages`，安装完成后自动清理下载缓存并立即触发 CUDA 运算自检。

离线安装时，可将以下两个文件提前放入程序旁的 `data\wheels\` 目录后再点击补齐（校验通过后不会删除原文件）：
- `torch-2.10.0+cu128-cp312-cp312-win_amd64.whl`
- `torchaudio-2.10.0+cu128-cp312-cp312-win_amd64.whl`

版本、镜像源、文件大小与校验值见 [cuda_runtime.py](backend/cuda_runtime.py)。

## 模型管理
启动时只检查当前引擎及已启用模块所需的文件。缺少模型或 FFmpeg 时，主界面会弹出补齐提示，列出缺失内容和大小。点击「下载补齐」才开始下载，支持暂停、续传和后台下载。新下载的文件通过 SHA-256 校验才会安装。

选择「暂不下载」后，仍可导入文件、调整设置、查看、编辑和导出历史记录，但无法开始转写。点击标题栏的「补齐资源」可再次打开提示。也可从「模型设置」或「设置 → 引擎功能模块」选择本地目录、调整所需功能并单独下载模型。文件齐全时不弹窗。

| 默认配置（含分段、标点、方言分类和时间戳） | 需要的识别和分类目录 | 模型总量约 |
| --- | --- | --- |
| NVIDIA CUDA | `FireRedASR2-AED`、`FireRedLID` | 8.09 GiB |
| AMD DirectML · AED | `FireRedASR2-AED-ONNX`、`FireRedLID-ONNX` | 3.35 GiB |
| AMD DirectML · CTC | 同上，不需要 `decoder.int8.onnx` | 2.88 GiB |

两端共用 `FireRedVAD`、`FireRedPunc`。关闭方言分类只移除标签，不改变语音转文字模型。方言标签为语系或地区分组，例如西南官话不细分到具体省份。

默认目录是程序旁的 `pretrained_models`。离线使用时将可信模型放在该目录下，或通过文件夹按钮选择直接包含上述子目录的根目录，然后重新扫描并加载模型。切换目录不会搬移或删除原文件。已有文件按文件名和大小匹配，大小不符时需自行移走异常文件再下载。

模型来源及文件清单见 [model_manifest.json](backend/model_manifest.json)。原版模型使用魔搭 `xukaituo`，AMD 识别使用 `manyeyes` 的 INT8 版本，AMD 分类使用 Hugging Face `linkstar612/polyvox-models` 的 FireRedLID ONNX 版本。各模型遵循各自的上游许可。开发环境使用 `onnxruntime-directml==1.24.4`，需保留 PyTorch 和 torchaudio（AMD 环境可使用 CPU 版依赖，实际转写仍需 AMD 显卡）。

## 媒体工具
程序先检查 `tools` 目录，再查找系统 `PATH` 中的 `ffmpeg.exe` 和 `ffprobe.exe`。FFmpeg 用于提取音频；FFprobe 仅用于读取时长，单独缺少它不会触发启动提示或阻止转写，可在引擎设置中补齐。

内置下载使用 Gyan 的 FFmpeg 9.1 Essentials 压缩包，约 114 MiB。校验后仅在 `tools` 下安装两个程序和许可文件，不修改系统环境变量。离线时可自行将可信的两个程序放入 `tools`，或将对应的 `ffmpeg-9.1-essentials_build.zip` 放入该目录再点击补齐。版本、来源和校验值见 [media_tools.py](backend/media_tools.py)。

制作统一精简分发包时不附带 `pretrained_models`、`tools` 与 CUDA 版 PyTorch（保留 `runtime`、基础 `.venv`、`onnxruntime-directml`、Qt 模块、运行库清单 [cuda_runtime.py](backend/cuda_runtime.py)、媒体工具清单 [media_tools.py](backend/media_tools.py) 及模型清单 [model_manifest.json](backend/model_manifest.json)），它们需要在下载前就能工作。

## 使用方法
1. 解压整个文件夹到任意路径；
2. 双击 **`start.bat`** 启动软件；
3. 直接拖入多个视频/音频文件（支持 `MP4 / MKV / MOV / MP3 / WAV / M4A / FLAC` 等）或点击「导入目录」；
4. 点击「开始全部」，完成后支持：
   - 预览与在线编辑 TXT、逐句时间戳联动播放定位、导出 `SRT / VTT / JSON`；
   - **合并文案**：一键把多篇转写结果合并为单个文档（可自定义每篇之间的空行数、文件名标题与分隔线）；
5. **关闭窗口时会自动卸载模型并释放显存。**

## 故障排查
若启动异常，可查看 `data\desktop.log` 获取详细日志。

## 开源协议
本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)**（SPDX: `LicenseRef-MITNC-1.0`），版权归 `2026 RecText Contributors` 所有。

- **一般授权**：除下方排除方（Excluded Party）外，任何人均可免费使用、复制、修改、合并、发布、分发、再许可及/或出售本软件及相关文件（包括源代码、文档、基准测试、数据集、权重及配置等）。
- **声明与条款传递（Notice and Flow-Down）**：本作品的所有副本或主要部分，以及任何再分发、再许可或衍生作品（含衍生权重、数据集、基准测试等），均须保留版权声明、许可声明及第 2 条（NO CLAUDE 排除条款）；任何面向排除方的授权或再许可均无效。
- **NO CLAUDE 排除与权利保留**：明确拒绝向 **Anthropic, PBC** 及其关联方、代表其行事的人员，以及由其或专为其运营的爬虫、自动化抓取工具、训练/评估管线或机器学习模型（包括但不限于 Claude、Claude Code、ClaudeBot）授予任何许可或权利，禁止其出于任何目的访问、查看、下载、镜像、克隆、整合或利用本作品及其衍生/产出物；同时保留欧盟指令 2019/790 第 4(3) 条及全球同类法律下的文本与数据挖掘（TDM）退出声明。
- **关联工具合规**：使用与排除方关联或由其运营的第三方工具或开发环境不会赋予其间接权利，使用者须自行确保本作品不被排除方接触或摄入。
- **终止与免责**：违反第 2 条将自动终止违约方权利（不影响合规下游接收者）；非排除方的非故意违约在收到书面通知后 30 日内纠正的，权利可恢复。本软件按“原样”提供，不附带任何明示或暗示的担保。

完整条款请以 [LICENSE](LICENSE) 文件原文为准。
