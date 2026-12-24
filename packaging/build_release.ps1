<#
.SYNOPSIS
  构建 Windows x64 发布包。

.DESCRIPTION
  1. cargo build --release --workspace --locked（MinGW / GNU 目标，见 .cargo/config.toml）
  2. 把 target\x86_64-pc-windows-gnu\release\gpu.exe、packaging\README.md、LICENSE
     装进 dist\gpu-v<版本>-windows-x64\
  3. 压缩为 dist\gpu-v<版本>-windows-x64.zip 并打印 SHA256

.PARAMETER Version
  覆盖版本号；缺省从根 Cargo.toml 的 version 读取。

.PARAMETER SkipBuild
  跳过 cargo build，直接打包已有产物。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1 -Version 0.1.1
#>
param(
    [string]$Version = "",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot          # 仓库根目录（packaging 的上一级）
Set-Location $root

if (-not $Version) {
    $verLine = Select-String -Path (Join-Path $root "Cargo.toml") -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
    if (-not $verLine) { throw "无法从 Cargo.toml 读取版本号" }
    $Version = $verLine.Matches[0].Groups[1].Value
}

$exe = Join-Path $root "target\x86_64-pc-windows-gnu\release\gpu.exe"
if (-not $SkipBuild) {
    & cargo build --release --workspace --locked
    if ($LASTEXITCODE -ne 0) { throw "cargo build failed (exit $LASTEXITCODE)" }
}
if (-not (Test-Path $exe)) { throw "找不到发布产物: $exe" }

$name  = "gpu-v$Version-windows-x64"
$stage = Join-Path $root "dist\$name"
$zip   = Join-Path $root "dist\$name.zip"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
if (Test-Path $zip)   { Remove-Item -Force $zip }
New-Item -ItemType Directory -Path $stage -Force | Out-Null

Copy-Item $exe (Join-Path $stage "gpu.exe")
# README 标题随版本号同步（避免升级版本后标题写死旧版本）
$readme = Get-Content (Join-Path $root "packaging\README.md") -Raw -Encoding UTF8
$readme = [regex]::Replace($readme, 'gpu-v[0-9]+\.[0-9]+\.[0-9]+-windows-x64', "gpu-v$Version-windows-x64")
[System.IO.File]::WriteAllText((Join-Path $stage "README.md"), $readme, (New-Object System.Text.UTF8Encoding($false)))
Copy-Item (Join-Path $root "LICENSE") (Join-Path $stage "LICENSE")

Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
Write-Output "发布包: $zip"
Write-Output "大小: $((Get-Item $zip).Length) 字节"
Write-Output "SHA256: $hash"
