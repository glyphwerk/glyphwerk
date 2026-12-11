param(
    [string] $Python = 'python',
    [string] $Name = 'Glyphwerk Studio',
    [switch] $BrowserWindow
)

$ErrorActionPreference = 'Stop'
$executable = & $Python -c 'import sys; print(sys.executable)'
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $executable -PathType Leaf)) {
    throw 'Python konnte nicht gefunden werden.'
}
$checkout = Split-Path -Parent $PSScriptRoot
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
$shortcutPath = Join-Path $desktop "$Name.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$windowless = Join-Path (Split-Path -Parent $executable) 'pythonw.exe'
$shortcut.TargetPath = if (Test-Path -LiteralPath $windowless -PathType Leaf) { $windowless } else { $executable }
$shortcut.Arguments = '-m glyphwerk.desk.app'
if ($BrowserWindow) { $shortcut.Arguments += ' --browser-window' }
$shortcut.WorkingDirectory = $checkout
$shortcut.Description = 'Glyphwerk Studio starten'
$shortcut.Save()
Write-Output $shortcutPath
