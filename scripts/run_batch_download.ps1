param(
  [string]$Config = "config/batch_download.config.json",
  [string]$Python = "python"
)

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
& $Python "batch_download.py" --config $Config @args
