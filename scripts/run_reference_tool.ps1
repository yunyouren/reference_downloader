param(
  [string]$Config = "reference_tool.config.json",
  [string]$Python = "python",
  [switch]$Help
)

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptDir
Push-Location $root

if (-Not (Test-Path $Config)) {
  if (Test-Path "config/reference_tool.config.example.json") {
    Copy-Item "config/reference_tool.config.example.json" $Config
    Write-Host "已生成 $Config，请先编辑 input/output 等参数后再运行。"
    Pop-Location
    exit 0
  }
}

$source = Join-Path (Get-Location) "reference_tool.py"
$binary = Join-Path (Get-Location) "reference_tool.exe"
if (Test-Path $source) {
  & $Python $source --config $Config $(if ($Help) { "--help" }) @args
} elseif (Test-Path $binary) {
  & $binary --config $Config $(if ($Help) { "--help" }) @args
} else {
  Write-Error "找不到 reference_tool.py 或 reference_tool.exe。"
  Pop-Location
  exit 1
}
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
