# Installs the Windows Terminal protocol handler for the current Windows user.
# Run from Windows PowerShell 5.1 or PowerShell 7.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'OrbitSshLauncher.ps1'
if (-not [IO.File]::Exists($source)) { throw 'Keep OrbitSshLauncher.ps1 beside this installer.' }
. $source

$version = $PSVersionTable.PSVersion
if ($version.Major -ge 7) {
    $engine = Join-Path $PSHOME 'pwsh.exe'
} elseif ($version.Major -eq 5 -and $version.Minor -ge 1) {
    $engine = Join-Path $PSHOME 'powershell.exe'
} else { throw 'Orbit SSH requires Windows PowerShell 5.1 or PowerShell 7.' }
if (-not [IO.File]::Exists($engine)) { throw "PowerShell executable not found at $engine" }

$install = Get-OrbitSshInstallation
$root = [Microsoft.Win32.Registry]::CurrentUser
$lock = Enter-OrbitSshInstallLock
try {
    $previous = Get-OrbitSshOwnedCommand $install
    if (-not $previous -and (Test-Path -LiteralPath $install.Launcher)) {
        throw "An unregistered launcher already exists at $($install.Launcher). Move it before installing."
    }
    Resolve-OrbitSshClients | Out-Null
    [IO.Directory]::CreateDirectory($install.Directory) | Out-Null
    $backupLauncher = $null
    if ($previous) {
        $backup = Join-Path $install.Directory ('backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N'))
        [IO.Directory]::CreateDirectory($backup) | Out-Null
        $reg = Join-Path (Get-OrbitNativeSystemDirectory) 'reg.exe'
        & $reg export ('HKCU\' + $install.Key) (Join-Path $backup 'orbit-ssh.reg') | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not back up the Orbit SSH registry key. The installation was left intact.' }
        if ([IO.File]::Exists($install.Launcher)) {
            $backupLauncher = Join-Path $backup 'OrbitSshLauncher.ps1'
            [IO.File]::Copy($install.Launcher, $backupLauncher)
        }
        Write-Host "Existing Orbit SSH installation backed up to $backup"
    }

    $staged = Join-Path $install.Directory ([guid]::NewGuid().ToString('N') + '.tmp')
    $updatedLauncher = $false
    $updatedRegistration = $false
    try {
        [IO.File]::Copy($source, $staged)
        if ($backupLauncher) { [IO.File]::Replace($staged, $install.Launcher, [NullString]::Value) }
        else { [IO.File]::Move($staged, $install.Launcher) }
        $updatedLauncher = $true
        $updatedRegistration = $true
        if (-not $previous) {
            $protocol = $root.CreateSubKey($install.Key)
            try {
                $protocol.SetValue('', 'URL:Orbit SSH')
                $protocol.SetValue('URL Protocol', '')
                $protocol.SetValue('OrbitOwner', $install.Owner)
            } finally { $protocol.Dispose() }
        }
        $open = $root.CreateSubKey($install.Key + '\shell\open\command')
        try {
            $open.SetValue('', (Get-OrbitSshRegistrationCommand $engine $install.Launcher))
        } finally { $open.Dispose() }
    } catch {
        $failure = $_
        try {
            if ($updatedRegistration) {
                if ($previous) {
                    $open = $root.OpenSubKey($install.Key + '\shell\open\command', $true)
                    try { $open.SetValue('', $previous) } finally { $open.Dispose() }
                } else { $root.DeleteSubKeyTree($install.Key, $false) }
            }
        } finally {
            if ($updatedLauncher) {
                if ($backupLauncher) { [IO.File]::Copy($backupLauncher, $install.Launcher, $true) }
                else { [IO.File]::Delete($install.Launcher) }
            }
        }
        throw $failure
    } finally {
        [IO.File]::Delete($staged)
    }
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}

Write-Host 'Orbit SSH is installed for this Windows user.'
