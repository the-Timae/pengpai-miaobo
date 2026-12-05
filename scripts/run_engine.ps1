# 前台启动引擎（Ctrl+C 结束）
param(
  [string]$Device = "<Loopback CABLE Input (VB-Audio Virtual Cable) (4 channels)>",
  [int]$Vol = 27,
  [double]$Front = 0.0,
  [double]$Rear = 0.0,
  [string]$Root = (Split-Path -Parent $PSScriptRoot)
)
& python (Join-Path $Root "src\engine.py") loop $Device --vol $Vol --front $Front --rear $Rear --ch 4
