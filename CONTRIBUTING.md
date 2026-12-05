# 贡献指南

先谢谢你愿意折腾。这个项目是从零逆向一套私有投屏协议做出来的，任何一条"某机型也能跑"的反馈都比十行代码有价值。

## 最有价值的贡献

1. **新机型兼容性报告**：型号、固件版本、是否出声、是否对齐、设备缓冲导致的顿感程度。
2. **8899 私有 CMD 通道的 schema**：尤其是 `msg_cmd_mediainfo_notify`，补上它音箱就能显示正在播放的歌名。
3. **非 Windows 移植思路**：核心只有 WASAPI 回环这一处平台绑定，其余是纯 Python 网络代码。macOS 可用 BlackHole + sounddevice，Linux 可用 PulseAudio monitor。
4. **对齐算法的数学改进**：现在用的是"绝对时间戳 + RTCP 周期校时 + 积压提前送"，欢迎更严谨的 PLL / 时钟域方案。
5. **界面细节**：DPI 缩放、暗色模式、多语言。

## 提 Issue 之前

1. 先看 [README 的排错表](README.md#排错) 和 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
2. 附带日志：`engine_last.log`、`abr.log`（**先把 IP / MAC / 设备名删掉**）。
3. 如果是"卡顿 / 顿感"，请按 README 的 tap 流程录一段 `tap_out.wav`，并说明波形里**有没有洞**——这一句话能省掉十几轮来回。
4. 不要说"不能用了"，要说"第几分钟、哪一台、什么现象"。

## 提 PR

- 一个 PR 只做一件事。格式化改动请单独提交，别混在功能里。
- Python 保持 3.10 语法可运行；不要引入需要编译的重依赖（`numpy` `av` `sounddevice` `pycryptodome` 之外先讨论）。
- 音频路径上的任何改动，必须给出 tap 实测数据：空洞个数、跳变个数、相邻重复帧个数。
- 界面改动请附截图（`-Dshot` 可以无交互出图，见 [docs/BUILD.md](docs/BUILD.md)）。
- 提交信息用中文或英文都行，写清"为什么"而不是"改了什么"。

## 不要做的事

- **不要把 VB-CABLE 或其他第三方驱动打进安装包**。VB-Audio 的许可明确禁止把它集成进其他安装流程。项目只检测、不捆绑、不静默安装。
- 不要提交真实设备信息（IP、MAC、UUID、deviceId、账号）。`config/*.json` 已在 `.gitignore` 里，请用 `*.example.json` 提交模板。
- 不要提交日志、`tap_out.wav`、编译产物（jar / exe）。
- 不要加入任何绕过设备授权、破解账号或 DRM 的逻辑。

## 开发环境

```
pip install -r requirements.txt
python src\tools\list_loops.py     # 找你的回环设备名
python src\engine.py loop "<Loopback ...> " --ch 4 --vol 27
```

界面编译见 [docs/BUILD.md](docs/BUILD.md)，引擎调试开关（`tap.flag`、`RTCP`、`MTST`）也写在那里。

## 行为准则

技术讨论可以很直接，但请对事不对人。伸手党式的"帮我远程调好"不在支持范围内；说清现象、给出日志，这里一定有人帮你看。