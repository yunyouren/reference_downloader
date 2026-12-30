[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Cookies,
  [string[]]$Doi,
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
  } else {
    if (-not $Cookies) {
      Write-Error "Supply -Cookies <path> or use -Help."
      exit 2
    }
    $arguments = @("--cookies", $Cookies)
    foreach ($item in $Doi) {
      $arguments += @("--doi", $item)
    }
    if ($Extra) { $arguments += $Extra }
  }
  if (Test-Path -LiteralPath "./check_cookie.py" -PathType Leaf) {
    & $Python "./check_cookie.py" @arguments
  } elseif (Test-Path -LiteralPath "./check_cookie.exe" -PathType Leaf) {
    & "./check_cookie.exe" @arguments
  } else {
    Write-Error "Cannot find check_cookie.py or check_cookie.exe."
    exit 1
  }
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
