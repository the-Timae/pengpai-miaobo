# 协议笔记

> 以下内容来自对自身网络行为的观察与抓包分析，用于说明本项目的实现依据。协议未公开，字段含义为推测。

## 1. 设备发现

音箱在 **8899/tcp** 上监听，局域网内扫描该端口即可列出候选设备；再用 ARP 表把 IP 映射回 MAC，用 MAC 前缀判断型号（`4c:c6:4c` 为 Sound 系列，`d4:da:21` 为 Sound Move 系列）。

## 2. 控制通道（8899）

建立后先做一次能力握手，之后所有指令都是“加密帧”：

```
[长度][加密后的 TLV]
TLV: cmd_id(2B) | event_id(2B) | seq(4B) | payload
```

已知用到的 cmd/event：

| cmd | event | 用途 |
| --- | --- | --- |
| `0x0036` | - | 版本握手，payload 为字符串 `2.1.xxxx` |
| `0x1400` | - | 发起投屏，payload 为 `0x03 'cmd' 0x1e` + 4 字节长度 + JSON |
| `0x1402` / `0xE002` | - | 同上，带 seq 的加密版本 |
| `0x0040` / `0xE009` | - | 设置媒体源 |
| `0x0000` / `0xE00A` | - | 设置播放 URL |
| `0x000C` / `0xE00C` | - | **音量**，payload 为 4 字节大端百分比 + 12 字节填充 |
| `0x001A` / `0xE010` | - | 保活/心跳 |

`0x03 'cmd' 0x1e` 这个前缀说明存在一条**通用 JSON 指令通道**，理论上可以承载任意 cmd 名（例如妙享里的 `msg_cmd_mediainfo_notify`），但具体 schema 未验证。

## 3. 媒体会话（WFD / RTSP）

按 Wi-Fi Display 的标准流程走，但只用到音频：

```
C→D  OPTIONS            Require: org.wfa.wfd1.0
D→C  OPTIONS
C→D  GET_PARAMETER      wfd_audio_codecs_v2 / wfd_client_rtp_ports / ...
C→D  SET_PARAMETER      wfd_type_encryp, wfd_audio_codecs_v2: 1 <ch>,
                        wfd_client_rtp_ports: RTP/AVP/TCP;interleaved mode=play
C→D  SET_PARAMETER      wfd_trigger_method: SETUP
D→C  SETUP              Transport: RTP/AVP/TCP;interleaved=0-1
D→C  PLAY
C→D  TIME_OFFSET
D→C  回连媒体端口（image_port）→ 之后 RTP 就在这条 TCP 上交错传输
```

要点：

- 媒体走 **RTP over TCP（interleaved）**，不是 UDP。优点是必达，缺点是丢包会变成队头阻塞 + 重传等待；
- 我们的 `wfd_audio_codecs_v2: 1 <ch>` 里 `<ch>` 决定设备按几声道解码，这里恒为 1（单声道）；
- 会话建立后设备会主动回连一个端口，那条连接才是媒体通道，必须设 `TCP_NODELAY` 并放大发送缓冲。

## 4. 时间戳

RTP 时间戳用 **绝对时钟基**：`absoff` 秒（默认 60）的偏移 + `idx * 1024 * 90000 / 48000`。设备按时间戳排播，所以四台只要时间戳一致、起播时刻一致，就不需要任何设备侧反馈也能对齐。

同时每 ~10 秒发一次 **RTCP Sender Report**，给设备一个“RTP 时间戳 ↔ 墙上时间”的锚点。刷新太勤会让设备反复判迟、跳包重缓冲，所以刻意拉长间隔。

## 5. 元数据（未成功）

想让音箱显示“正在播放”的歌名，试过四种写法，全部无效：

| 试探 | 结果 |
| --- | --- |
| `SET_PARAMETER` + `Content-Type: text/parameters`（title/artist/album） | 无任何响应 |
| `SET_PARAMETER` + `Content-Type: application/json` | 无任何响应 |
| `SET_PARAMETER` + `miplay_mediainfo: {...}` | 无任何响应 |
| `GET_PARAMETER` 询问 metadata 能力 | 无任何响应 |

设备对不认识的参数**连 400/501 都不回**，直接静默丢弃。想推送元数据只能走第 2 节那条 JSON 指令通道，需要拿到 `msg_cmd_mediainfo_notify` 的确切 schema。

## 6. 已证伪的假设

- 立体声配对只投 master：只有非 master 出声；
- 用 `rtpPacketNum` 判断播放位置：那是收包计数，不是播放进度；
- 后置设备自报 latency：恒为 0，不可用；
- PC 侧嗅探平板与音箱之间的流量、平板免 root 抓 tcpdump：都拿不到；
- 动态调码率、卡顿就抬延迟：都会把对齐搞坏。
