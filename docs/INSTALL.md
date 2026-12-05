# 安装与首次使用

## 一、一键安装包（推荐，普通用户看这里）

**下载**：到 [Releases](https://github.com/the-Timae/pengpai-miaobo/releases) 页面下载 `澎湃妙播安装程序_1.1.0.exe`（约 76 MB）。

这个 exe 是**自包含**的：内置了 Python 3.12 运行时、numpy / PyAV / SoundCard 依赖、Java 运行时（JRE）和全部引擎代码。你的电脑上**不需要**装 Python，也**不需要**装 Java。

### 步骤

1. **装一张 4 声道虚拟声卡**。本项目需要 VB-Audio 的虚拟线（官方免费版），推荐 **VB-CABLE A+B**（4 声道）或 **Hi-Fi Cable**。
   - 官网：<https://vb-audio.com/Cable/>
   - 安装器启动时会自动检测；没检测到会给你官网按钮，装完重启一次再点「重新检测」即可。
   - 本项目**不打包、不静默安装**这个驱动（它的许可不允许再分发）。
2. **双击 `澎湃妙播安装程序_1.1.0.exe`**，确认虚拟声卡显示绿色「已检测到」，点「开始安装」。
   - 默认装到 `%LOCALAPPDATA%\Programs\澎湃妙播`，可改路径。
   - 会自动创建桌面和开始菜单快捷方式。
3. **双击桌面「澎湃妙播」**。
   - 启动即自动扫描局域网里的小米音箱，按发现顺序分配 **FL / FR / RL / RR**，并把结果写进 `engine\layout.json`。
   - 界面上可以拖声道标签改分配，双击名称可重命名。
4. **在 Windows 声音设置里，把「播放」设备选成那张 4 声道虚拟线**（不是你的板载声卡），并把它的格式设为 **4 声道 / 48 kHz**。
5. 回软件里点「系统回环」→「开始播放」，然后随便放点东西。

### 装完之后想听到好声音，请先看

README 的「**设备与环境优化指南**」一节，那里按收益排序列了网络、系统、音量、trim 校准四类调整。**默认配置能出声，但默认配置不是最好听的状态**，尤其是：

- 电脑尽量走网线，音箱走 5 GHz；
- 源端音量 20–30%，后置再比前置低 5–6 dB（界面里的「后置增益」）；
- 如果有"某只箱子慢半拍"，用 trim 校准（README 里有 ±2 ms 的具体做法）。

## 二、卸载

1. 关掉「澎湃妙播」。
2. 删除安装目录（默认 `%LOCALAPPDATA%\Programs\澎湃妙播`）和桌面/开始菜单快捷方式。
3. 虚拟声卡如不再需要，用 VB-Audio 自带的卸载程序移除。

程序不写注册表、不装服务，删目录即净。

## 三、从源码运行（开发者）

见 [BUILD.md](BUILD.md)。要点：

```powershell
pip install -r requirements.txt
javac -encoding UTF-8 -d build src\MiPlay4.java
jar --create --file app\MiPlay4.jar --main-class MiPlay4 -C build .
python engine.py loop --vol 27 --ch 4
```

## 四、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 界面「在线 0 台」 | 电脑和音箱不在同一网段 / 路由器开了 AP 隔离 | 手机小爱 App 里看音箱 IP，`ping` 一下；关 AP 隔离 |
| 只有两只响 | 系统默认播放设备不是你那张 4 声道虚拟线 | 声音设置里改成虚拟线，格式设 4 声道 |
| 声音一卡一卡 | 链路带宽/重传，或系统级卡顿触发四台重建 | 见 README 优化指南；放 `tap.flag` 定位是丢帧还是链路吐空 |
| 前后左右接反 | 自动分配按发现顺序给的 | 界面上拖声道标签换过来，会自动落盘 |
| 某只箱子慢半拍 | 各机型缓冲不同 | trim 校准，±2 ms 试 |
| 安装器提示未检测到 VB-CABLE | 驱动没装或刚装没重启 | 装完重启，点「重新检测」 |

---

安装器源码在 `installer/`：`Installer.cs`（WinForms，payload 以 zip 资源嵌入 exe）、`launcher.cs`（只负责用内置 JRE 拉起 jar）、`build.ps1`（组装 payload + 编译）。License 为 MIT，自建分发请自行确认 VB-Audio 驱动的许可条款。