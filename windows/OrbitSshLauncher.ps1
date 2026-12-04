# Orbit's per-user Windows Terminal protocol handler. Dot sourcing only defines
# the functions so the installer and the test fixture can call them directly.
Set-StrictMode -Version Latest

function Test-OrbitSshHost([string]$Destination) {
    if (-not $Destination -or $Destination.Length -gt 253) { return $false }
    if ($Destination -cmatch '\A[0-9.]+\z') {
        $octets = $Destination.Split('.')
        if ($octets.Count -ne 4) { return $false }
        foreach ($octet in $octets) {
            if ($octet -cnotmatch '\A(?:0|[1-9][0-9]{0,2})\z' -or [int]$octet -gt 255) { return $false }
        }
        return $true
    }
    if ($Destination -cmatch '\A[a-zA-Z0-9](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9])?\z') { return $true }
    if ($Destination.EndsWith('.')) { $Destination = $Destination.Substring(0, $Destination.Length - 1) }
    foreach ($label in $Destination.Split('.')) {
        if ($label -cnotmatch '\A[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\z') { return $false }
    }
    return $true
}

function Read-OrbitSshUri([object[]]$RequestArguments) {
    if ($RequestArguments.Count -ne 1 -or $RequestArguments[0] -isnot [string]) { return }
    $uri = $RequestArguments[0]
    if ($uri -cnotmatch '\Aorbit-ssh://connect/v1/([a-zA-Z0-9_-]{1,432})\z') { return }
    $token = $Matches[1]
    $base64 = $token.Replace('-', '+').Replace('_', '/')
    try {
        $data = [Convert]::FromBase64String($base64.PadRight([int](4 * [Math]::Ceiling($base64.Length / 4.0)), '='))
    } catch [FormatException] { return }
    if ($data.Length -gt 324) { return }
    $canonical = [Convert]::ToBase64String($data).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    if ($token -cne $canonical) { return }
    $fields = [Text.Encoding]::ASCII.GetString($data).Split('|')
    if ($fields.Count -ne 3 -or -not (Test-OrbitSshHost $fields[0])) { return }
    if ($fields[1] -and $fields[1] -cnotmatch '\A[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}\z') { return }
    if ($fields[2] -and ($fields[2] -cnotmatch '\A[1-9][0-9]{0,4}\z' -or [int]$fields[2] -gt 65535)) { return }
    return [pscustomobject]@{ Destination = $fields[0]; Username = $fields[1]; Port = $fields[2] }
}

function Get-OrbitNativeSystemDirectory {
    $system = [Environment]::SystemDirectory
    if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) {
        return Join-Path (Split-Path $system) 'Sysnative'
    }
    return $system
}

function Get-OrbitLocalAppData {
    return [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
}

function Get-OrbitTerminalAliasTarget([string]$AliasPath) {
    # Read the OS app-execution-alias reparse data without executing the alias.
    if (-not ('OrbitSsh.AppAlias' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace OrbitSsh {
    public static class AppAlias {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern SafeFileHandle CreateFile(string path, uint access, uint share,
            IntPtr attributes, uint creation, uint flags, IntPtr templateFile);

        [DllImport("kernel32.dll")]
        private static extern bool DeviceIoControl(SafeFileHandle file, uint control,
            IntPtr input, uint inputLength, byte[] output, uint outputLength,
            out uint bytes, IntPtr overlapped);

        public static string[] Read(string path) {
            using (var handle = CreateFile(path, 0, 7, IntPtr.Zero, 3, 0x00200000, IntPtr.Zero)) {
                if (handle.IsInvalid) return new string[0];
                var buffer = new byte[16384];
                uint length;
                if (!DeviceIoControl(handle, 0x000900a8, IntPtr.Zero, 0,
                    buffer, (uint)buffer.Length, out length, IntPtr.Zero) ||
                    length < 12 || BitConverter.ToUInt32(buffer, 0) != 0x8000001b) {
                    return new string[0];
                }

                return Encoding.Unicode.GetString(buffer, 12, (int)length - 12).Split('\0');
            }
        }
    }
}
'@
    }
    return [OrbitSsh.AppAlias]::Read($AliasPath)
}

function Resolve-OrbitSshClients {
    $system = Get-OrbitNativeSystemDirectory
    $ssh = Join-Path $system 'OpenSSH\ssh.exe'
    if (-not [IO.File]::Exists($ssh)) {
        throw 'Install the OpenSSH Client optional Windows feature and try again.'
    }
    $terminal = Join-Path (Get-OrbitLocalAppData) 'Microsoft\WindowsApps\wt.exe'
    $aliasData = @(Get-OrbitTerminalAliasTarget $terminal)
    if ($aliasData.Count -lt 3) {
        throw 'Install Windows Terminal and enable its wt.exe app execution alias in Windows Settings.'
    }

    # Query the supported Microsoft packages in Windows PowerShell, which
    # ships with the Appx module, including when this script runs under PS7.
    $appxQuery = 'Get-AppxPackage -Name Microsoft.WindowsTerminal* | Select-Object Name,PackageFullName,PackageFamilyName,InstallLocation | ConvertTo-Json -Compress'
    $engine = Join-Path $system 'WindowsPowerShell\v1.0\powershell.exe'
    $json = & $engine -NoProfile -NonInteractive -Command $appxQuery
    if ($LASTEXITCODE -ne 0 -or -not $json) {
        throw 'Windows Terminal could not be verified. Check its installation and app execution alias in Windows Settings.'
    }
    foreach ($package in ($json | ConvertFrom-Json)) {
        if ($package.Name -notin @('Microsoft.WindowsTerminal', 'Microsoft.WindowsTerminalPreview') -or
            $package.PackageFamilyName -notmatch '\AMicrosoft\.WindowsTerminal(?:Preview)?_8wekyb3d8bbwe\z') { continue }
        if ($aliasData[0] -in @($package.PackageFullName, $package.PackageFamilyName) -and
            $aliasData[1].StartsWith($package.PackageFamilyName + '!', [StringComparison]::OrdinalIgnoreCase) -and
            $aliasData[2] -ieq (Join-Path $package.InstallLocation 'wt.exe')) {
            return [pscustomobject]@{ Terminal = $terminal; Ssh = $ssh }
        }
    }
    throw 'Enable the wt.exe app execution alias for Microsoft Windows Terminal in Windows Settings.'
}

function Get-OrbitSshTerminalArguments($Connection, [string]$SshPath) {
    # The validated host, username, and port have no quoting characters.
    # Quote the trusted executable path in one explicit Windows command line.
    $line = 'new-tab -- "' + $SshPath + '"'
    if ($Connection.Username) { $line += ' -l ' + $Connection.Username }
    if ($Connection.Port) { $line += ' -p ' + $Connection.Port }
    return $line + ' ' + $Connection.Destination
}

function Confirm-OrbitSsh($Connection) {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing

    $dialog = New-Object Windows.Forms.Form
    try {
        $dialog.Text = 'Orbit SSH'
        $dialog.StartPosition = 'CenterScreen'
        $dialog.FormBorderStyle = 'FixedDialog'
        $dialog.MaximizeBox = $false
        $dialog.MinimizeBox = $false
        $dialog.TopMost = $true
        $dialog.AutoSize = $true
        $dialog.AutoSizeMode = 'GrowAndShrink'

        $layout = New-Object Windows.Forms.TableLayoutPanel
        $layout.ColumnCount = 2
        $layout.AutoSize = $true
        $layout.Padding = New-Object Windows.Forms.Padding(16)
        $dialog.Controls.Add($layout)
        $userDisplay = if ($Connection.Username) { $Connection.Username } else { 'Use SSH configuration' }
        $portDisplay = if ($Connection.Port) { $Connection.Port } else { 'Use SSH configuration' }

        foreach ($row in @(@('Host', $Connection.Destination), @('Username', $userDisplay), @('Port', $portDisplay))) {
            foreach ($field in $row) {
                $label = New-Object Windows.Forms.Label
                $label.Text = $field
                $label.UseMnemonic = $false
                $label.AutoSize = $true
                $label.MaximumSize = New-Object Drawing.Size(420, 0)
                $label.Margin = New-Object Windows.Forms.Padding(4, 4, 12, 8)
                $layout.Controls.Add($label)
            }
        }

        $buttons = New-Object Windows.Forms.FlowLayoutPanel
        $buttons.AutoSize = $true
        $buttons.FlowDirection = 'RightToLeft'
        $buttons.Dock = 'Fill'
        $layout.Controls.Add($buttons)
        $layout.SetColumnSpan($buttons, 2)
        $cancel = New-Object Windows.Forms.Button
        $cancel.Text = 'Cancel'
        $cancel.DialogResult = 'Cancel'
        $connect = New-Object Windows.Forms.Button
        $connect.Text = 'Connect'
        $connect.DialogResult = 'OK'
        $buttons.Controls.Add($cancel)
        $buttons.Controls.Add($connect)
        $dialog.CancelButton = $cancel
        $dialog.AcceptButton = $cancel
        $dialog.ActiveControl = $cancel
        return $dialog.ShowDialog() -eq [Windows.Forms.DialogResult]::OK
    } finally { $dialog.Dispose() }
}

function Show-OrbitSshError([string]$Message) {
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show($Message, 'Orbit SSH', 'OK', 'Error') | Out-Null
}

function Invoke-OrbitSsh([object[]]$RequestArguments) {
    $connection = Read-OrbitSshUri $RequestArguments
    if (-not $connection) { return }
    try {
        if (-not (Confirm-OrbitSsh $connection)) { return }
    } catch { return }

    try {
        $clients = Resolve-OrbitSshClients
        $commandLine = Get-OrbitSshTerminalArguments $connection $clients.Ssh
        Start-Process -FilePath $clients.Terminal -ArgumentList $commandLine -ErrorAction Stop
    } catch {
        Show-OrbitSshError "Could not open an SSH session. $($_.Exception.Message)"
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    $ErrorActionPreference = 'Stop'
    Invoke-OrbitSsh $args
}

# Installer helpers share the same ownership and path checks.
function Get-OrbitSshInstallation {
    $directory = Join-Path (Get-OrbitLocalAppData) 'OrbitSsh'
    return [pscustomobject]@{
        Directory = $directory
        Launcher = Join-Path $directory 'OrbitSshLauncher.ps1'
        Key = 'Software\Classes\orbit-ssh'
        Owner = 'Orbit.WindowsTerminal.Ssh.v1'
    }
}

function Get-OrbitSshRegistrationCommand([string]$Engine, [string]$Launcher) {
    return '"' + $Engine + '" -NoProfile -NonInteractive -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
        $Launcher + '" "%1"'
}

function Get-OrbitSshOwnedCommand($Installation) {
    $root = [Microsoft.Win32.Registry]::CurrentUser
    $key = $root.OpenSubKey($Installation.Key)
    if (-not $key) { return }
    try {
        $open = $key.OpenSubKey('shell\open\command')
        if (-not $open) { throw 'The orbit-ssh protocol is registered to another application.' }
        try {
            $command = $open.GetValue('', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            if ($key.GetValue('OrbitOwner') -cne $Installation.Owner -or
                $key.GetValue('URL Protocol', $null) -cne '' -or
                $command -notmatch '\A"([a-z]:\\[^"]+\\(?:powershell|pwsh)\.exe)"' -or
                $command -cne (Get-OrbitSshRegistrationCommand $Matches[1] $Installation.Launcher)) {
                throw 'The orbit-ssh protocol is registered to another application.'
            }
            return $command
        } finally { $open.Dispose() }
    } finally { $key.Dispose() }
}

function Enter-OrbitSshInstallLock {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $mutex = New-Object Threading.Mutex($false, "Global\OrbitSsh-$sid")
    try {
        try {
            if (-not $mutex.WaitOne([TimeSpan]::FromSeconds(15))) {
                throw 'Another Orbit SSH installation operation is in progress.'
            }
        } catch [Threading.AbandonedMutexException] { }
        return $mutex
    } catch {
        $mutex.Dispose()
        throw
    }
}
