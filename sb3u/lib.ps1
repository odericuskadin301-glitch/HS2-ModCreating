# Minimal host for SB3U script execution (ASCII only on purpose: Windows PowerShell 5.1
# reads BOM-less scripts with the system ANSI code page).
# SB3UtilityScript.exe in the bundled 22.3.5 build starts without loading plugins, so the
# tool drives SB3Utility.ScriptMain directly, loads the plugins and fills the few plugin
# functions/classes which the bundled loader failed to register.
function Start-Sb3uSession {
  param([Parameter(Mandatory = $true)][string]$ExePath)

  $ErrorActionPreference = 'Stop'
  $base = Split-Path -Parent $ExePath

  # Load every managed dependency from the tool folder into this AppDomain so that
  # Assembly.LoadFrom can resolve them later (the default probing path is PowerShell's).
  foreach ($f in (Get-ChildItem -LiteralPath $base -Filter *.dll -File)) {
    try { [void][System.Reflection.Assembly]::LoadFrom($f.FullName) } catch { }
  }
  $pdir = Join-Path $base 'plugins'
  if (Test-Path -LiteralPath $pdir) {
    foreach ($f in (Get-ChildItem -LiteralPath $pdir -Filter *.dll -File)) {
      if ($f.Name -match '^(libfbxsdk|niflib)') { continue }
      try { [void][System.Reflection.Assembly]::LoadFrom($f.FullName) } catch { }
    }
  }

  $sm = New-Object SB3Utility.ScriptMain
  foreach ($p in @('SB3UtilityPlugins.dll', 'UnityBase.dll', 'UnityPlugin.dll', 'SB3UtilityFBX.dll', 'SB3UtilityPP.dll')) {
    $fp = Join-Path $pdir $p
    if (Test-Path -LiteralPath $fp) { $sm.LoadPlugin($fp) }
  }

  # Repair registration of [Plugin] constructors and static methods declared in
  # SB3UtilityPlugins.dll (e.g. ImportFbx, ImportTexture, ImportedEditor).
  $asm = [System.Reflection.Assembly]::LoadFrom((Join-Path $pdir 'SB3UtilityPlugins.dll'))
  try {
    $types = $asm.GetTypes()
  } catch {
    $e = $_.Exception
    while ($e -and -not ($e -is [System.Reflection.ReflectionTypeLoadException])) { $e = $e.InnerException }
    $types = $e.Types
  }
  $funcs = [SB3Utility.PluginManager]::Functions
  $pluginAttr = [SB3Utility.Plugin]
  foreach ($t in ($types | Where-Object { $_ })) {
    if ($t.GetCustomAttributes($pluginAttr, $false).Length -gt 0) {
      $key = $t.Name.ToLowerInvariant()
      $list = $null
      if (-not $funcs.TryGetValue($key, [ref]$list)) {
        $list = New-Object 'System.Collections.Generic.List[SB3Utility.FunctionBase]'
        $funcs[$key] = $list
      }
      foreach ($ctor in $t.GetConstructors([System.Reflection.BindingFlags]'Public,Instance,DeclaredOnly')) {
        $exists = $false
        foreach ($f in $list) {
          if ($f -is [SB3Utility.FunctionClass]) {
            try { if ($f.Method -eq $ctor) { $exists = $true } } catch { }
          }
        }
        if (-not $exists) { $list.Add((New-Object SB3Utility.FunctionClass($ctor, $null))) }
      }
    }
    foreach ($m in $t.GetMethods([System.Reflection.BindingFlags]'Public,Static,DeclaredOnly')) {
      if ($m.GetCustomAttributes($pluginAttr, $false).Length -gt 0) {
        $key = $m.Name.ToLowerInvariant()
        $list = $null
        if (-not $funcs.TryGetValue($key, [ref]$list)) {
          $list = New-Object 'System.Collections.Generic.List[SB3Utility.FunctionBase]'
          $funcs[$key] = $list
        }
        $exists = $false
        foreach ($f in $list) {
          if ($f -is [SB3Utility.FunctionMethod]) {
            try { if ($f.Method -eq $m) { $exists = $true } } catch { }
          }
        }
        if (-not $exists) { $list.Add((New-Object SB3Utility.FunctionMethod($m, $null))) }
      }
    }
  }
  return $sm
}
