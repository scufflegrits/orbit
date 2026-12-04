# Removes the owned per-user launcher and registration. Backups are kept.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'OrbitSshLauncher.ps1'
if (-not [IO.File]::Exists($source)) { throw 'Keep OrbitSshLauncher.ps1 beside this uninstaller.' }
. $source

$install = Get-OrbitSshInstallation
$lock = Enter-OrbitSshInstallLock
try {
    if (-not (Get-OrbitSshOwnedCommand $install)) {
        Write-Host 'Orbit SSH is already uninstalled.'
        return
    }
    $staged = Join-Path $install.Directory ([guid]::NewGuid().ToString('N') + '.tmp')
    $hasLauncher = [IO.File]::Exists($install.Launcher)
    if ($hasLauncher) { [IO.File]::Move($install.Launcher, $staged) }
    try {
        [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKeyTree($install.Key)
    } catch {
        if ($hasLauncher) { [IO.File]::Move($staged, $install.Launcher) }
        throw
    }
    if ($hasLauncher) { [IO.File]::Delete($staged) }
    if ((Get-ChildItem -LiteralPath $install.Directory -Force -ErrorAction SilentlyContinue | Measure-Object).Count -eq 0) {
        [IO.Directory]::Delete($install.Directory)
    }
    Write-Host 'Orbit SSH was uninstalled for this Windows user.'
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}
