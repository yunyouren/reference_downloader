[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Config = "config/batch_download.config.json",
  [string]$Python = "python",
  [switch]$Help,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root ".venv/Scripts/python.exe"
if (-not $PSBoundParameters.ContainsKey("Python") -and (Test-Path -LiteralPath $venv -PathType Leaf)) {
  $Python = $venv
}
Push-Location -LiteralPath $root
try {
  if ($Help -or $Extra -contains "--help") {
    $arguments = @("--help")
  } elseif ($PSBoundParameters.ContainsKey("Config") -or (Test-Path -LiteralPath $Config -PathType Leaf)) {
    $arguments = @("--config", $Config)
    if ($Extra) { $arguments += $Extra }
  } elseif ($Extra.Count) {
    $arguments = $Extra
  } else {
    Write-Host "Choose -Config config/batch_download.config.example.json to try the public sample, or pass --input <list.csv>."
    exit 2
  }
  if (Test-Path -LiteralPath "./batch_download.py" -PathType Leaf) {
    & $Python "./batch_download.py" @arguments
  } elseif (Test-Path -LiteralPath "./batch_download.exe" -PathType Leaf) {
    & "./batch_download.exe" @arguments
  } else {
    Write-Error "Cannot find batch_download.py or batch_download.exe."
    exit 1
  }
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
