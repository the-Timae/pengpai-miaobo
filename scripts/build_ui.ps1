# 编译并打包界面（需要 JDK 17+）
param(
  [string]$Jdk = "C:\Program Files\Microsoft\jdk-21.0.13.102-hotspot\bin",
  [string]$Root = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = "Stop"
$src = Join-Path $Root "src"
$build = Join-Path $Root "build"
New-Item -ItemType Directory -Force -Path $build | Out-Null
& "$Jdk\javac.exe" -encoding UTF-8 -d $build (Join-Path $src "MiPlay4.java")
Copy-Item (Join-Path $src "icon.png") $build -Force
$mf = Join-Path $Root "manifest.txt"
Set-Content -LiteralPath $mf -Value "Main-Class: MiPlay4" -Encoding ASCII
Push-Location $Root
& "$Jdk\jar.exe" cfm MiPlay4.jar $mf -C $build .
Pop-Location
Write-Host "已生成 $Root\MiPlay4.jar"
