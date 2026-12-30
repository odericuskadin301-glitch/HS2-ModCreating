param(
  [Parameter(Mandatory = $true)][string]$ScriptPath,
  [Parameter(Mandatory = $true)][string]$ExePath
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

. (Join-Path $PSScriptRoot 'lib.ps1')

try {
  $sm = Start-Sb3uSession -ExePath $ExePath
  $null = $sm.RunScript($ScriptPath)
  $ie = $sm.ScriptEnvironment.Variables['imported0']

  $meshes = @()
  foreach ($m in $ie.Meshes) {
    $submeshCount = 0
    try { $submeshCount = $m.SubmeshList.Count } catch { }
    $meshes += [ordered]@{ name = [string]$m.Name; submeshes = [int]$submeshCount }
  }
  $materials = @()
  foreach ($m in $ie.Materials) { $materials += [string]$m.Name }

  $payload = [ordered]@{
    frames = [int]$ie.Frames.Count
    meshes = $meshes
    materials = $materials
  }
  Write-Output ($payload | ConvertTo-Json -Depth 5 -Compress)
  exit 0
} catch {
  $e = $_.Exception
  while ($e.InnerException) { $e = $e.InnerException }
  [Console]::Error.WriteLine($e.ToString())
  exit 1
}
