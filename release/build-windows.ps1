# Build the Windows installers into release\windows\.
#
#   release\build-windows.ps1            # .msi (MSI) + NSIS .exe installer
#   release\build-windows.ps1 -Debug     # fast un-bundled build
#
# Run this on Windows. (Windows installers cannot be cross-built from Linux;
# the GitHub Actions workflow .github/workflows/desktop.yml builds them on
# windows-latest on request / on every pushed version tag.)
#
# Rebuilds from source every time, so feature changes in backend\ and frontend\
# are always inside the produced installer.
param([switch]$Debug)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $Root "release\windows"

if ($Debug) {
  & (Join-Path $PSScriptRoot "..\desktop\build.ps1") -Debug
  exit $LASTEXITCODE
}

& (Join-Path $PSScriptRoot "..\desktop\build.ps1")
if ($LASTEXITCODE -ne 0) { throw "desktop build failed" }

Write-Host "==> collecting artifacts into release\windows"
New-Item -ItemType Directory -Force $Out | Out-Null
Get-ChildItem -Path $Out -Include *.msi,*.exe -File -ErrorAction SilentlyContinue |
  Remove-Item -Force

$bundle = Join-Path $Root "desktop\src-tauri\target\release\bundle"
Get-ChildItem -Path $bundle -Recurse -File -Include *.msi,*.exe |
  Copy-Item -Destination $Out -Force

$commit = ""
if (Get-Command git -ErrorAction SilentlyContinue) {
  $commit = (git -C $Root rev-parse --short HEAD 2>$null)
}
@(
  "Research Scout - Windows build"
  ("built_at: " + [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"))
  ("commit: " + $commit)
  ("host: " + [System.Environment]::OSVersion.VersionString)
  "bundles: msi,nsis"
) | Set-Content -Path (Join-Path $Out "BUILD_INFO.txt") -Encoding utf8

Write-Host ""
Write-Host "Artifacts in $Out:"
Get-ChildItem $Out | Format-Table Name, Length -AutoSize
