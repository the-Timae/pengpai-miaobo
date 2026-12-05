# 组装「澎湃妙播」一键安装包
# 用法（需在 Windows 上，PowerShell 7）：  .\installer\build.ps1
# 前提：本机已装 Python 3.12（用来给内置运行时装依赖）、JDK 21（javac/jar）、
#       以及一份能正常运行的旧安装目录（用来抄 JRE 与 icon）。
# 产物：build\澎湃妙播安装程序_1.1.0.exe

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot        # 仓库根
$Build = Join-Path $Root 'build'
$Payload = Join-Path $Build 'payload'
$Csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$Py = (Get-Command python).Source

New-Item -ItemType Directory -Force -Path $Payload, "$Payload\app", "$Payload\engine", "$Build" | Out-Null

# 1) 编译 Java 界面
$Jdk = 'C:\Program Files\Microsoft\jdk-21.0.13.102-hotspot\bin'
& "$Jdk\javac.exe" -encoding UTF-8 -nowarn -d "$Build\classes" "$Root\src\MiPlay4.java"
& "$Jdk\jar.exe" --create --file "$Payload\app\MiPlay4.jar" --main-class MiPlay4 -C "$Build\classes" .
Copy-Item "$Root\src\icon.png" "$Payload\app\icon.png" -Force

# 2) 引擎
Copy-Item "$Root\src\*.py" "$Payload\engine\" -Force
Copy-Item "$Root\src\tools\*.py" "$Payload\engine\" -Force
Copy-Item "$Root\src\click.wav" "$Payload\engine\" -Force -ErrorAction SilentlyContinue
Copy-Item "$Root\config\layout.example.json" "$Payload\engine\layout.json" -Force
Copy-Item "$Root\config\app_ctrl.example.json" "$Payload\engine\app_ctrl.json" -Force
Copy-Item "$Root\config\app_cfg.example.json" "$Payload\engine\app_cfg.json" -Force
Copy-Item "$Root\config\trim.example.json" "$Payload\engine\trim.json" -Force

# 3) 内置 Python（embeddable）+ 依赖
if (-not (Test-Path "$Payload\python\python.exe")) {
    $zip = "$Build\python-3.12.10-embed-amd64.zip"
    if (-not (Test-Path $zip)) {
        Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile $zip
    }
    Expand-Archive $zip -DestinationPath "$Payload\python" -Force
    & $Py -m pip install --quiet --target "$Payload\python\Lib\site-packages" `
        numpy av soundcard pycryptodome cffi `
        -i https://pypi.tuna.tsinghua.edu.cn/simple
    # 打开 site 以便加载 site-packages
    $pth = "$Payload\python\python312._pth"
    (Get-Content $pth) -replace '^#\s*import site', 'import site' |
        Where-Object { $_ -ne 'Lib\site-packages' } |
        Set-Content $pth -Encoding ascii
    Add-Content $pth 'Lib\site-packages'
    Get-ChildItem $Payload -Recurse -Directory -Include __pycache__, tests | Remove-Item -Recurse -Force
}

# 4) JRE + 图标（从一份可运行的安装目录里抄，JRE 受其自身许可约束）
$OldApp = Join-Path $env:LOCALAPPDATA 'Programs\小米澎湃妙播'
if (Test-Path "$OldApp\runtime") { Copy-Item "$OldApp\runtime" "$Payload\runtime" -Recurse -Force }
Copy-Item "$OldApp\icon.ico" $Payload -Force -ErrorAction SilentlyContinue
Copy-Item "$Root\src\icon.png" $Payload -Force

# 5) 启动器
& $Csc /nologo /target:winexe /out:"$Payload\澎湃妙播.exe" /win32icon:"$Payload\icon.ico" "$PSScriptRoot\launcher.cs"

# 6) 打包 → 嵌入安装器
$zipPath = "$Build\payload.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($Payload, $zipPath,
    [IO.Compression.CompressionLevel]::Optimal, $false)

$rsp = @"
/nologo
/target:winexe
/out:$Build\澎湃妙播安装程序_1.1.0.exe
/win32icon:$Payload\icon.ico
/resource:$zipPath,payload.zip
/r:C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.IO.Compression\v4.0_4.0.0.0__b77a5c561934e089\System.IO.Compression.dll
/r:C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.IO.Compression.FileSystem\v4.0_4.0.0.0__b77a5c561934e089\System.IO.Compression.FileSystem.dll
$PSScriptRoot\Installer.cs
"@
Set-Content "$Build\build.rsp" $rsp -Encoding utf8
& $Csc "@$Build\build.rsp"

Write-Host "完成：$Build\澎湃妙播安装程序_1.1.0.exe" -ForegroundColor Green