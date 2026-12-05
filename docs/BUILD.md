# 构建

## 引擎

无需构建，直接跑：

```
pip install -r requirements.txt
python src\engine.py loop "<Loopback CABLE Input (VB-Audio Virtual Cable) (4 channels)>" --ch 4
```

前台运行会打印完整日志；生产用建议重定向到文件，并避免同时开两个引擎（会互相抢设备会话，表现为“卡死 + 音对不上”）。

## 界面

只有一个源文件，用 JDK 17+ 编译：

```
javac -encoding UTF-8 -d build src\MiPlay4.java
copy src\icon.png build\icon.png
jar cfm MiPlay4.jar manifest.txt -C build .
```

`manifest.txt` 内容：

```
Main-Class: MiPlay4
```

也可以直接用 `scripts\build_ui.ps1`。

## 调试开关

| 开关 | 作用 |
| --- | --- |
| `-Dmiplay.home=<目录>` | 指定配置根目录（默认为程序所在目录） |
| `-Dshot=<png>` | 启动后自动截一张界面图并退出，用于回归对比 |
| `-Dscan=1` | 只扫描设备并打印结果，不显示界面 |

## 图标

`src/icon.png` 是 256×256，同时会被打进 jar 作为窗口/任务栏图标。需要 `.ico` 时用任意工具从 1024×1024 版本导出多尺寸即可。
