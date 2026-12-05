# 澎湃妙播 · Pengpai Miaobo

把 **4 台小米音箱**（Xiaomi Sound / Sound Move 等支持妙播投屏的设备）组成一套 **真 4.0 声道** 无线音响系统：电脑上只暴露一张 4 声道虚拟声卡，浏览器、网易云、PotPlayer、游戏直接选它，四个方向各自出声。

四台音箱各走一条独立的投屏会话，每台只收自己那一个声道的单声道流（64 kbps AAC-LC）。多出来的不是"立体声复制四份"，而是真的 FL / FR / RL / RR。

> Turn four Xiaomi smart speakers into a real 4.0 wireless surround system on Windows, with one 4-channel virtual sound card, sub-100 ms latency and automatic re-alignment.
>
> 本项目是对一套**未公开协议**的个人研究性实现，与小米公司无任何关系，未获其授权或背书。仅供学习研究与个人使用。

---

## 特性

- **真 4.0**：FL / FR / RL / RR 分别送到四台设备，不是把立体声复制四份
- **严格对齐**：绝对 RTP 时间戳打底 + RTCP SR 周期校时 + 起播锁定的 trim；整场不漂
- **不丢音频**：积压靠"提前送"（每帧最多提前 1.5 ms）消化，绝不 `popleft()` 抛帧
- **抗系统卡顿**：检测到电脑卡顿超过阈值，四台**一起**重建会话（宁可 3 秒空档，也不要永久错位）
- **失败自愈**：单台未就绪会自动重连；长期播放有日志滚动，不会把磁盘写满
- **轻 CPU**：46.875 fps 定拍，引擎单核约 20%，界面几乎不占
- **一张虚拟声卡**：只保留 4.0，不掺 2.0 / 5.1 / 7.1
- **可自证**：`tap.flag` 能把真正送出的 4 声道 PCM 落盘，逐样本验证"到底是不是我们丢了帧"

## 架构

```
 任意播放器 / 浏览器 / 游戏
        │  选 4 声道虚拟声卡
        ▼
   VB-CABLE (4ch loopback)
        │  WASAPI loopback 抓取
        ▼
   engine.py            ← 分帧(1024/48k)、声道拆分、增益、trim、高通、锚点
        ├── pc_cast.py → 192.168.x.a   FL   (RTSP/WFD 会话 + RTP over TCP)
        ├── pc_cast.py → 192.168.x.b   FR
        ├── pc_cast.py → 192.168.x.c   RL
        └── pc_cast.py → 192.168.x.d   RR
                 │
                 ▼
        4 × 小米音箱（各 20–40 ms 设备缓冲）
```

细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)；协议与抓包笔记见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

## 系统要求

| 项 | 要求 |
| --- | --- |
| 系统 | Windows 10 / 11（用到 WASAPI 回环与 `SetPriorityClass`） |
| 运行环境 | Python 3.10+（64 位，需 `numpy` `av` `sounddevice` `pycryptodome`）；JDK 17+ 仅编译界面时需要 |
| 虚拟声卡 | [VB-CABLE](https://vb-audio.com/Cable/)，需要能开 **4 声道**（VB-CABLE A+B / Hi-Fi Cable 均可） |
| 网络 | 电脑与音箱同一局域网，**电脑走有线**最佳 |
| 音箱 | 支持妙播投屏的小米/小爱设备，2–4 台 |

## 快速开始

1. 安装 **VB-CABLE**，在 Windows 声音设置里把它设成 4 声道（16 位 / 48 kHz），确认出现 `CABLE Input`。
2. 安装依赖：

```
pip install -r requirements.txt
```

3. 复制配置模板并按自己的设备改：

```
copy config\layout.example.json  config\layout.json
copy config\trim.example.json    config\trim.json
copy config\app_ctrl.example.json config\app_ctrl.json
```

`layout.json` 里填每台音箱的名字、IP、MAC 和声道号（`0=FL 1=FR 2=RL 3=RR`，`ch:-1` 表示不参与）。

4. 编译界面（可选，仓库不含 jar）：

```
powershell -ExecutionPolicy Bypass -File scripts\build_ui.ps1
```

5. 启动引擎（前台跑，方便看日志）：

```
python src\engine.py loop "<Loopback CABLE Input (VB-Audio Virtual Cable) (4 channels)>" --vol 27 --front 0.00 --rear 0.00 --ch 4
```

6. 播放器输出设备选这张虚拟声卡，界面里点「开始播放」。

## 设备与环境优化指南

这套东西的瓶颈**不在带宽**：四路单声道 64 kbps 加起来只有 32 KB/s，随便一个 2.4G 都能扛。真正决定听感的是三件事：**网络抖动、设备侧缓冲被吐空、前后音量差**。按下面的顺序调，收益最大。

### 1. 先保网络，别调软件

- **电脑走网线**。这是最有效的一步，Wi-Fi 上行抖动会让所有对齐算法徒劳。千兆网卡足够，四路总流量 < 1 Mbps。
- **音箱尽量挂 5 GHz**。2.4 GHz 在同层邻居多的环境里延迟尖峰能到 100 ms 以上，远超设备 20–40 ms 的缓冲。
- 路由器的 **QoS / 智能限速 / 家长控制** 对着这四台设备一律关掉；**节能以太网（EEE）**、**WMM 省电（U-APSD）** 也关掉——它们会让包在关键时刻晚一拍。
- 别让手机/平板同时连着这四台音箱投屏，一台音箱同一时刻只能服务一个会话。
- 弱信号比高带宽重要：拿手机测一下四台各自所在位置的信号强度，-65 dBm 以上算安全。

### 2. 再保系统，别让电脑抖

- 电源计划选 **高性能**；关掉"PCI Express 链接状态电源管理""USB 选择性暂停"。
- 杀毒软件把 `python.exe` 和引擎目录加入实时扫描排除项（每帧 21 ms，一次扫描就是一次顿）。
- 播放期间别跑重负载（大型游戏、编译、虚拟机）。卡顿超过 170 ms 会触发四台重建，出现约 3 秒空档。
- 引擎内部已经做了：`HIGH_PRIORITY_CLASS` + `THREAD_PRIORITY_HIGHEST`、`gc.disable()`、`TCP_NODELAY`、512 KB 发送缓冲，不用你再动。

### 3. 音量与前后配平

- **系统音量别开满**，20–30% 最合适。VB-CABLE 是纯数字链路，源端削顶了后面所有增益都救不回来。
- **前置 / 后置增益分开设**（界面里两个滑杆，写 `app_ctrl.json`）。常见的舒服档位是前置 27%、后置 21%，即后置比前置低约 5–6 dB——后置贴耳且近墙，主观响度更高。
- **后置高通 120 Hz**（`--xhpf 120`）。低音只从前面两只出来，能明显减轻"低音拖沓"和低频相位打架；这在 4.0 摆位里是常规做法。
- 设备自身的音量是引擎直接下发并回读确认的，界面上看到的百分比就是音箱实际值；四台回读不一致时以回读为准。

### 4. trim 校准（只做一次）

`trim_ms` 是逐台的发送时间补偿，用来吃掉设备硬件与缓冲差异，装机时校准一次即可：

```
python src\tools\list_loops.py        # 确认回环设备名
copy config\trim.example.json config\trim.json
```

然后放一段**鼓点清晰**的曲子，站在四台中间偏前的位置，逐台 ±2 ms 微调，直到鼓点"啪"的一下是一个声音而不是"啪啦"。默认示例是前置 `24 / 24 / 0 / 0`，即后置不垫、前置垫 24 ms——如果你的设备反过来，就左右对调。

> 注意：trim 只补偿**固定**偏移。播放中出现的漂移由 RTCP 锚点自动拉回，不需要你反复调 trim。

### 5. 出现顿感时怎么定位（别瞎猜）

1. 在引擎目录放一个空文件 `tap.flag`，播放 30 秒，会生成 `tap_out.wav`（4 声道实际送出音频，最长 90 秒）。
2. 用 Audacity 打开看波形：**有洞就是我们丢了帧**（去查 CPU / 采集），**没洞就是链路或设备吐空了**（去查网络 / 换 5G / 关 QoS）。
3. 日志里 `[抖动] 最长循环 xx ms | 最长等管道 xx ms（chN）| 补帧 N` 会直接告诉你是不是某一台写管道堵塞。

## 参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--vol` | 30 | 前置音量百分比（引擎直接下发到设备并回读） |
| `--front` / `--rear` | 0 / 0 | 前/后增益，单位 dB |
| `--g0..--g3` | 1.0 | 逐台线性增益，默认不动 |
| `--xhpf` | 120 | 后置高通分频（Hz），0 关闭 |
| `--anchor` / `--anchor_gap` | 120 / 0.26 | 安静段统一重锚间隔（秒）与触发门限 |
| `--abspts` / `--absoff` | 1 / 60 | 绝对时间戳模式与时钟基偏移 |
| `--ch` | 0 | 抓取声道数，0 = 自动 |

## 界面

`src/MiPlay4.java` 是单文件 Swing 程序，按 Apple HIG 做的浅色界面：左栏设备列表（点击设主箱），右栏声道平面图与音量/输入控制。编译打包见 [docs/BUILD.md](docs/BUILD.md)。界面与引擎共用同一套 `config/*.json`。

## 已知限制

- **偶发顿感**：传输走 RTP over TCP，链路一次重传就可能让设备 20–40 ms 的小缓冲吐空。我们已验证送出音频本身连续（tap 实测 36 秒：零空洞、零跳变、零重复帧），要彻底消除只能加缓冲，代价是延迟——本项目选择不加。
- **元数据推不上去**：RTSP 的 `SET_PARAMETER` 对未知键静默丢弃（四种写法、四台设备，连 400/501 都不回）。"正在播放"走的是妙享私有 CMD 通道，尚未实现。
- **设备发现**：8899 端口扫描 + ARP 匹配 MAC，非小米设备可能识别不出型号。
- **每路单声道**：立体声配对投同一台设备只有主箱出声（实测），所以横向声像是靠摆位而不是靠立体声实现。
- 仅在 Xiaomi Sound / Sound Move / Sound Move 2 上验证过。

## 排错

| 现象 | 处理 |
| --- | --- |
| 有设备一直"未就绪" | 该台被别的会话占用，拔电重启音箱再扫描；确认没有残留 `python.exe` 占着 8899 |
| 起播后整体慢半拍 / 有回声 | 点「重新对齐」，四台一起重建（约 3 秒空档） |
| 前后音量不一致 | 看 `app_ctrl.json` 的 `front`/`rear`，界面滑杆读的就是它 |
| 听到周期性"咔" | 开 tap 诊断，先判断是我们丢帧还是链路 |
| 引擎启动即退出 | 看 `engine_last.log`；多半是虚拟声卡名没对上，用 `tools\list_loops.py` 拿准确名字 |

## 免责声明

- 本项目**不是**小米官方软件，与小米公司无关联；协议细节来自对公开网络行为的观察与学习，仅供研究与个人使用。
- 请勿用于商业发行、二次售卖或任何绕过版权保护的用途。
- **VB-CABLE 需用户自行安装**，本项目不分发、不打包、不静默安装任何第三方驱动，请遵守其自身许可协议。
- 使用本软件造成的设备异常、音量突变等风险由使用者自行承担。

## 贡献

欢迎 issue / PR，尤其是：新机型的兼容性报告、非 Windows 平台的移植思路、元数据通道（8899 CMD）的 schema 补齐。见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

MIT，见 [LICENSE](LICENSE)。