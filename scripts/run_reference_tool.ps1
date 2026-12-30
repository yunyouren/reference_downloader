[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Config = "reference_tool.config.json",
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
    Copy-Item -LiteralPath "config/reference_tool.config.example.json" -Destination $Config -ErrorAction Stop
    Write-Host "Edit the input and output paths in $Config before running again."
    exit 0
  }
  if (Test-Path -LiteralPath "./reference_tool.py" -PathType Leaf) {
    & $Python "./reference_tool.py" @arguments
  } elseif (Test-Path -LiteralPath "./reference_tool.exe" -PathType Leaf) {
    & "./reference_tool.exe" @arguments
  } else {
    Write-Error "Cannot find reference_tool.py or reference_tool.exe."
    exit 1
  }
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
