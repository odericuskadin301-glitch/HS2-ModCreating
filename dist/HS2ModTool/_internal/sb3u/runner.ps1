param(
  [Parameter(Mandatory = $true)][string]$ScriptPath,
  [Parameter(Mandatory = $true)][string]$ExePath
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

. (Join-Path $PSScriptRoot 'lib.ps1')

try {
  $sm = Start-Sb3uSession -ExePath $ExePath
  $result = $sm.RunScript($ScriptPath)
  if ($null -ne $result) {
    Write-Output ('SB3U OK: ' + $result.GetType().FullName)
  } else {
    Write-Output 'SB3U OK'
  }
  exit 0
} catch {
  $e = $_.Exception
  while ($e.InnerException) { $e = $e.InnerException }
  Write-Output ('SB3U ERROR: ' + $e.ToString())
  exit 1
}
