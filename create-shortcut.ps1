# Creates a "Spotify Search" shortcut in this folder and in the Start menu.
# Logi Options+ reads its app list from the Start menu.
# Run it again whenever you move this folder.
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $dir 'spotify_search.py'

# The 'python' command can be the Microsoft Store redirect; find the real install via the py launcher
$pyExe = (& py -c "import sys; print(sys.executable)").Trim()
$pythonw = Join-Path (Split-Path -Parent $pyExe) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found: $pythonw" }

$name = 'Spotify Search'
$lnkPath = Join-Path $dir "$name.lnk"
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = '"' + $script + '"'
$lnk.WorkingDirectory = $dir
$lnk.Description = 'Search Spotify and play on this PC'
$spotifyExe = Join-Path $env:APPDATA 'Spotify\Spotify.exe'
if (Test-Path $spotifyExe) { $lnk.IconLocation = "$spotifyExe,0" }
$lnk.Save()

$programs = [Environment]::GetFolderPath('Programs')
Copy-Item $lnkPath (Join-Path $programs "$name.lnk") -Force

# Remove the shortcut's old name from earlier versions
foreach ($old in @((Join-Path $programs 'Spotify Arama.lnk'), (Join-Path $dir 'Spotify Arama.lnk'))) {
    if (Test-Path $old) { Remove-Item $old -Force }
}

Write-Host "Shortcut created: $lnkPath"
Write-Host "Added to Start menu as '$name'."
Write-Host "In Logi Options+: Actions Ring > empty slot > Open application > '$name'."
