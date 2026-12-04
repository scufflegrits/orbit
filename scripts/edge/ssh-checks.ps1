# Isolated contract and install tests. Run through ssh-checks.sh.
param([switch]$ContractOnly, [ValidateSet('Capture', 'Dialog', 'Live')][string]$Desktop)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'OrbitSshLauncher.ps1')
$fixture = Get-Content (Join-Path $PSScriptRoot 'ssh.json') -Raw | ConvertFrom-Json
$prefix = 'orbit-ssh://connect/v1/'

function Assert($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
function Encode([string]$Text) {
    return $prefix + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Text)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}
function Optional($Object, [string]$Property) {
    $value = $Object.PSObject.Properties[$Property]
    if ($value) { return $value.Value }
}
function Get-KeySnapshot([string]$Path) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($Path)
    if (-not $key) { return }
    try {
        foreach ($name in ($key.GetValueNames() | Sort-Object)) {
            [pscustomobject]@{ Key = $Path; Name = $name; Value = $key.GetValue($name); Kind = $key.GetValueKind($name) }
        }
        foreach ($child in ($key.GetSubKeyNames() | Sort-Object)) { Get-KeySnapshot "$Path\$child" }
    } finally { $key.Dispose() }
}
function Get-RdpSnapshot {
    $rdp = Join-Path (Get-OrbitLocalAppData) 'Orbit'
    $hashes = if (Test-Path $rdp) {
        Get-ChildItem -LiteralPath $rdp -File -Recurse | Sort-Object FullName | Get-FileHash
    }
    return @{ Key = @(Get-KeySnapshot 'Software\Classes\orbit-rdp'); Files = @($hashes) } | ConvertTo-Json -Depth 10 -Compress
}

function Get-LiveHost { return (Split-Path $PSScriptRoot -Leaf).ToLowerInvariant() }

function Find-OrbitSshDialog {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $desktopRoot = [Windows.Automation.AutomationElement]::RootElement
    $property = [Windows.Automation.AutomationElement]::NameProperty
    $name = New-Object Windows.Automation.PropertyCondition($property, 'Orbit SSH')
    for ($n = 0; $n -lt 50; $n++) {
        $window = $desktopRoot.FindFirst([Windows.Automation.TreeScope]::Children, $name)
        if ($window) { return $window }
        Start-Sleep -Milliseconds 200
    }
    throw 'No Orbit SSH confirmation dialog in the signed-in desktop'
}

if ($Desktop) {
    $output = Join-Path $PSScriptRoot "$Desktop.txt"
    $trace = Join-Path $PSScriptRoot "$Desktop.log"
    Add-Content -LiteralPath $trace 'Desktop task started'
    try {
        $clients = Resolve-OrbitSshClients
        Add-Content -LiteralPath $trace 'Resolved clients'
        if ($Desktop -eq 'Live') {
            $livePort = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'live-port') -Raw).Trim()
            Start-Process (Encode "$(Get-LiveHost)|orbitfixture|$livePort")
            $dialog = Find-OrbitSshDialog
            $name = [Windows.Automation.AutomationElement]::NameProperty
            $condition = New-Object Windows.Automation.PropertyCondition($name, 'Connect')
            $connect = $dialog.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
            Assert $connect 'The live test confirmation does not offer Connect'
            $connect.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
            $known = Join-Path $PSScriptRoot 'test-known-hosts'
            for ($n = 0; $n -lt 50 -and -not (Test-Path -LiteralPath $known); $n++) {
                Start-Sleep -Milliseconds 200
            }
            $hostKey = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'test-host-key') -Raw
            Assert ((Get-Content -LiteralPath $known -Raw).Contains($hostKey)) 'OpenSSH did not verify the loopback host key'
            Set-Content -LiteralPath $output 'Connected'
            return
        }
        if ($Desktop -eq 'Dialog') {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class OrbitSshFixtureKeys {
    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
}
'@
            foreach ($method in @('Cancel', 'Close', 'Escape')) {
                Add-Content -LiteralPath $trace "Invoking a registered URI for $method"
                Start-Process (Encode '127.0.0.1|FixtureUser|65432')
                Add-Content -LiteralPath $trace 'Request returned'
                $dialog = Find-OrbitSshDialog
                Add-Content -LiteralPath $trace 'Confirmation window found'
                $name = [Windows.Automation.AutomationElement]::NameProperty
                foreach ($field in @('127.0.0.1', 'FixtureUser', '65432', 'Connect', 'Cancel')) {
                    $condition = New-Object Windows.Automation.PropertyCondition($name, $field)
                    Assert ($dialog.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)) "Confirmation is missing $field"
                }
                $cancel = $dialog.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
                if ($method -eq 'Cancel') {
                    $cancel.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
                } elseif ($method -eq 'Escape') {
                    $handle = [IntPtr]$cancel.Current.NativeWindowHandle
                    Assert ([OrbitSshFixtureKeys]::PostMessage($handle, 0x100, [IntPtr]27, [IntPtr]::Zero)) 'Could not send Escape'
                } else {
                    $dialog.GetCurrentPattern([Windows.Automation.WindowPattern]::Pattern).Close()
                }
                Start-Sleep -Milliseconds 600
                $title = New-Object Windows.Automation.PropertyCondition($name, 'Orbit SSH')
                Assert (-not [Windows.Automation.AutomationElement]::RootElement.FindFirst(
                    [Windows.Automation.TreeScope]::Children, $title)) "The dialog stayed open after $method"

            }
            Set-Content -LiteralPath $output 'Confirmed'
            return
        }
        $capture = Join-Path $PSScriptRoot 'Capture Argv.exe'
        $code = 'using System.IO; public class Capture { public static void Main(string[] args) { File.WriteAllLines(@"' + $output + '", args); } }'
        Add-Type -TypeDefinition $code -OutputAssembly $capture -OutputType ConsoleApplication
        $connection = Read-OrbitSshUri @(Encode '192.0.2.1|Dev|2222')
        Start-Process -FilePath $clients.Terminal -ArgumentList (Get-OrbitSshTerminalArguments $connection $capture)
    } catch { Set-Content -LiteralPath $output -Value $_.ToString() }
    return
}

foreach ($case in $fixture.valid) {
    $fields = $case.saved
    $user = Optional $fields username
    $port = Optional $fields port
    $uri = Encode "$($fields.host)|$user|$port"
    $connection = Read-OrbitSshUri @($uri)
    Assert $connection "Rejected fixture $uri"
    $actual = '{0}|{1}|{2}' -f $connection.Destination, $connection.Username, $connection.Port
    Assert ($actual -ceq "$($fields.host)|$user|$port") "Changed fields for $uri ($actual)"
    $token = Optional $case token
    if ($token) { Assert ($uri -ceq ($prefix + $token)) 'Wire example changed' }
}
foreach ($case in $fixture.invalid) {
    $hostValue = [string](Optional $case host)
    $user = Optional $case username
    $port = Optional $case port
    # Nulls and JSON types are tested at the map boundary. The wire is text.
    if (($case.PSObject.Properties['username'] -and $null -eq $user) -or
        ($case.PSObject.Properties['port'] -and ($null -eq $port -or $port -is [string]))) { continue }
    Assert (-not (Read-OrbitSshUri @(Encode "$hostValue|$user|$port"))) "Accepted invalid fields: $($case | ConvertTo-Json -Compress)"
}
$uri = Encode 'build-lab||'
$badUris = @(
    "$uri=", "${uri}?q=1", "${uri}#x", "$uri/extra", "$uri`n", "$uri ", ($uri + '%20'),
    $uri.Replace('//connect', '//name@connect'), $uri.Replace('//connect', '//connect:22'),
    $uri.Replace('/v1/', '/v2/'), $uri.Replace('orbit-ssh:', 'orbit-rdp:'),
    ($prefix + 'YnVpbGQtbGFifHx'), ($prefix + ('A' * 433)),
    (Encode 'host|user'), (Encode 'host|user|22|'), (Encode 'host|user|022'), (Encode ' host||')
)
foreach ($bad in $badUris) { Assert (-not (Read-OrbitSshUri @($bad))) "Accepted invalid URI: $bad" }
Assert (-not (Read-OrbitSshUri @())) 'Accepted zero arguments'
Assert (-not (Read-OrbitSshUri @($uri, 'extra'))) 'Accepted extra arguments'
$maxHost = ('a' * 63), ('a' * 63), ('a' * 63), ('a' * 60) -join '.'
$maxUri = Encode ($maxHost + '.|' + ('a' * 64) + '|65535')
Assert (Read-OrbitSshUri @($maxUri)) 'Rejected maximum wire payload'
Assert ((Get-OrbitSshTerminalArguments (Read-OrbitSshUri @($uri)) 'C:\Program Files\OpenSSH\ssh.exe') -ceq
    'new-tab -- "C:\Program Files\OpenSSH\ssh.exe" build-lab') 'Host-only argv changed'
& {
    $script:launches = 0
    $script:resolutions = 0
    $script:confirmations = 0
    $script:errors = 0
    function Start-Process { $script:launches++ }
    function Resolve-OrbitSshClients {
        $script:resolutions++
        return [pscustomobject]@{ Terminal = 'C:\WindowsApps\wt.exe'; Ssh = 'C:\Windows\System32\OpenSSH\ssh.exe' }
    }
    function Show-OrbitSshError { $script:errors++ }
    function Confirm-OrbitSsh { $script:confirmations++; return $false }
    Invoke-OrbitSsh @($uri)
    function Confirm-OrbitSsh { $script:confirmations++; throw 'Fixture dialog failure' }
    Invoke-OrbitSsh @($uri)
    Invoke-OrbitSsh @($badUris[0])
    Assert ($script:confirmations -eq 2) 'Invalid input reached confirmation'
    Assert ($script:resolutions -eq 0 -and $script:launches -eq 0) 'Discovered or started a client without confirmation'
    function Confirm-OrbitSsh { return $true }
    Invoke-OrbitSsh @($uri)
    Assert ($script:launches -eq 1) 'Confirmed URI did not start exactly one Terminal request'
    function Resolve-OrbitSshClients { throw 'Fixture missing prerequisites' }
    Invoke-OrbitSsh @($uri)
    Assert ($script:launches -eq 1 -and $script:errors -eq 1) 'Missing prerequisites did not prevent launch and report an error'
}
Write-Output "PASS SSH01 SSH02 SSH04 PowerShell $($PSVersionTable.PSVersion)"
if ($ContractOnly) { return }

$install = Get-OrbitSshInstallation
$root = [Microsoft.Win32.Registry]::CurrentUser
$windowsPs = Join-Path $PSHOME 'powershell.exe'
$installer = Join-Path $PSScriptRoot 'Install-OrbitSsh.ps1'
$uninstaller = Join-Path $PSScriptRoot 'Uninstall-OrbitSsh.ps1'
$task = 'Orbit-SSH-' + [guid]::NewGuid().ToString('N')
if ((Get-KeySnapshot $install.Key) -or (Test-Path -LiteralPath $install.Directory) -or $root.OpenSubKey($install.Key)) {
    throw 'The fixture requires a VM without an existing Orbit SSH registration or install folder.'
}
$rdp = Get-RdpSnapshot
$pwsh = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'PowerShell\7\pwsh.exe'
if (Test-Path (Join-Path $PSScriptRoot 'pwsh.zip')) {
    $portable = Join-Path $PSScriptRoot 'PowerShell 7'
    Expand-Archive -LiteralPath (Join-Path $PSScriptRoot 'pwsh.zip') -DestinationPath $portable
    $pwsh = Join-Path $portable 'pwsh.exe'
}
Assert (Test-Path -LiteralPath $pwsh) 'PowerShell 7 is required. Supply ORBIT_PWSH_ZIP to use a portable ZIP.'

$config = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh\config'
$configChanged = $false
$configWasPresent = [IO.File]::Exists($config)
$desktopModes = @('Capture', 'Dialog')
try {
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'live-port')) {
        # Give the one fixture alias a temporary identity and fresh known_hosts file.
        $identity = (Join-Path $PSScriptRoot 'test-identity').Replace('\', '/')
        $known = (Join-Path $PSScriptRoot 'test-known-hosts').Replace('\', '/')
        $section = @"
Host $(Get-LiveHost)
    HostName 127.0.0.1
    IdentitiesOnly yes
    IdentityFile "$identity"
    UserKnownHostsFile "$known"
    StrictHostKeyChecking accept-new
    BatchMode yes
Host *
"@
        $originalConfig = if ($configWasPresent) { [IO.File]::ReadAllBytes($config) } else { [byte[]]@() }
        $configChanged = $true
        [IO.File]::WriteAllBytes($config, ([Text.Encoding]::ASCII.GetBytes($section + "`n") + $originalConfig))
        $desktopModes += 'Live'
    }

    & $pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $PSCommandPath -ContractOnly
    Assert ($LASTEXITCODE -eq 0) 'PowerShell 7 contract failed'

    $foreign = $root.CreateSubKey($install.Key)
    try { $foreign.SetValue('', 'Test foreign protocol') } finally { $foreign.Dispose() }
    $before = Get-KeySnapshot $install.Key | ConvertTo-Json -Compress
    foreach ($script in @($installer, $uninstaller)) {
        $rejected = $false
        try { & $script } catch { $rejected = $_.Exception.Message -like '*another application*' }
        Assert $rejected "Unexpected handling of foreign registration by $script"
    }
    Assert ((Get-KeySnapshot $install.Key | ConvertTo-Json -Compress) -ceq $before) 'Changed foreign registration'
    $root.DeleteSubKeyTree($install.Key)

    # Simulate an unavailable registered alias while leaving the Windows app
    # execution alias and the test VM's OpenSSH installation intact.
    & {
        $previousPath = $env:PATH
        $previousLocation = Get-Location
        $decoy = Join-Path $PSScriptRoot 'decoy'
        [IO.Directory]::CreateDirectory($decoy) | Out-Null
        Set-Content -LiteralPath (Join-Path $decoy 'wt.exe') -Value 'decoy'
        Set-Content -LiteralPath (Join-Path $decoy 'ssh.exe') -Value 'decoy'
        try {
            $env:PATH = $decoy + ';' + $env:PATH
            Set-Location -LiteralPath $decoy
            $clients = Resolve-OrbitSshClients
            Assert (-not $clients.Terminal.StartsWith($decoy) -and -not $clients.Ssh.StartsWith($decoy)) 'Resolved a decoy executable'
            function Get-OrbitTerminalAliasTarget { return }
            $missingAlias = $false
            try { Resolve-OrbitSshClients | Out-Null } catch { $missingAlias = $_.Exception.Message -like '*wt.exe app execution alias*' }
            Assert $missingAlias 'Missing alias was not reported'
            function Get-OrbitNativeSystemDirectory { return $decoy }
            $missingSsh = $false
            try { Resolve-OrbitSshClients | Out-Null } catch { $missingSsh = $_.Exception.Message -like '*OpenSSH Client optional Windows feature*' }
            Assert $missingSsh 'Missing OpenSSH was not reported'
        } finally {
            $env:PATH = $previousPath
            Set-Location -LiteralPath $previousLocation
        }
    }
    Write-Output 'PASS SSH15 trusted executable discovery and missing prerequisites'

    & $installer
    Assert ((Get-OrbitSshOwnedCommand $install).StartsWith('"' + $windowsPs + '"')) 'Windows PowerShell registration mismatch'
    Add-Content -LiteralPath $install.Launcher -Value '# Existing launcher marker'
    $oldHash = (Get-FileHash -LiteralPath $install.Launcher).Hash
    $oldCommand = Get-OrbitSshOwnedCommand $install
    $locked = [IO.File]::Open($install.Launcher, 'Open', 'Read', 'None')
    try {
        $failed = $false
        try { & $installer } catch { $failed = $true }
        Assert $failed 'Reinstall succeeded without a readable backup source'
    } finally { $locked.Dispose() }
    Assert ((Get-OrbitSshOwnedCommand $install) -ceq $oldCommand) 'Backup failure changed the registered command'
    Assert ((Get-FileHash -LiteralPath $install.Launcher).Hash -ceq $oldHash) 'Backup failure changed the launcher'

    # Inject an exception in a copy of the installer immediately after it
    # updates the launcher and the command. Run the unchanged rollback path.
    $injected = Join-Path $PSScriptRoot 'Install-OrbitSshRollbackFixture.ps1'
    $source = Get-Content -LiteralPath $installer -Raw
    $boundary = '$open.SetValue('''', (Get-OrbitSshRegistrationCommand $engine $install.Launcher))'
    Assert ($source.Contains($boundary)) 'Rollback fixture needs the registration update statement'
    $alternate = "'" + $pwsh.Replace("'", "''") + "'"
    $changedCommand = $boundary.Replace('$engine', $alternate)
    Set-Content -LiteralPath $injected -Value $source.Replace($boundary,
        $changedCommand + "`r`n            throw 'fixture update failure'")
    $failed = $false
    try { & $injected } catch { $failed = $_.Exception.Message -eq 'fixture update failure' }
    Assert $failed 'Did not reach the injected partial-update failure'
    Assert ((Get-OrbitSshOwnedCommand $install) -ceq $oldCommand) 'Rollback changed the previous registration'
    Assert ((Get-FileHash -LiteralPath $install.Launcher).Hash -ceq $oldHash) 'Rollback did not restore the launcher'

    & $pwsh -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $installer
    Assert ($LASTEXITCODE -eq 0) 'PowerShell 7 reinstall failed'
    Assert ((Get-OrbitSshOwnedCommand $install).StartsWith('"' + $pwsh + '"')) 'PowerShell 7 registration mismatch'
    $backup = Get-ChildItem -LiteralPath $install.Directory -Directory -Filter 'backup-*' |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'OrbitSshLauncher.ps1') } | Select-Object -First 1
    Assert $backup 'Reinstallation did not back up the previous helper'
    Assert ((Get-FileHash -LiteralPath (Join-Path $backup.FullName 'OrbitSshLauncher.ps1')).Hash -eq $oldHash) 'Launcher backup changed'
    Assert ((Get-Content -LiteralPath (Join-Path $backup.FullName 'orbit-ssh.reg') -Raw).Contains('orbit-ssh')) 'Missing registration backup'

    foreach ($mode in $desktopModes) {
        $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -Desktop ' + $mode
        $action = New-ScheduledTaskAction -Execute $windowsPs -Argument $arguments
        $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
        $desktopTask = "$task-$mode"
        Register-ScheduledTask -TaskName $desktopTask -Action $action -Principal $principal | Out-Null
        Start-ScheduledTask -TaskName $desktopTask
        $output = Join-Path $PSScriptRoot "$mode.txt"
        $trace = Join-Path $PSScriptRoot "$mode.log"
        for ($n = 0; $n -lt 75 -and -not (Test-Path -LiteralPath $output); $n++) { Start-Sleep -Milliseconds 400 }
        if (Test-Path -LiteralPath $trace) { Get-Content -LiteralPath $trace }
        Assert (Test-Path -LiteralPath $output) "No $mode result from the signed-in desktop"
        $actual = (Get-Content -LiteralPath $output) -join '|'
        if ($mode -eq 'Capture') {
            Assert ($actual -ceq '-l|Dev|-p|2222|192.0.2.1') "Unexpected Terminal child arguments: $actual"
            Write-Output 'PASS SSH14 Windows Terminal child argv with IPv4'
        } elseif ($mode -eq 'Dialog') {
            Assert ($actual -ceq 'Confirmed') "Native confirmation failed: $actual"
            Write-Output 'PASS SSH18 repeated registered URI confirmation with Cancel, Escape, and Close'
        } else {
            Assert ($actual -ceq 'Connected') "Live connection failed: $actual"
            Write-Output 'PASS SSH19 Windows OpenSSH wrote the expected host key'
        }
    }

    & $uninstaller
    & $uninstaller
    Assert (-not $root.OpenSubKey($install.Key)) 'SSH registration remains'
    Assert (-not (Test-Path -LiteralPath $install.Launcher)) 'SSH launcher remains'
    Assert (Test-Path -LiteralPath $backup.FullName) 'Uninstall removed backups'
    Assert ((Get-RdpSnapshot) -ceq $rdp) 'RDP files or registration changed'
    Write-Output 'PASS SSH16 installation and uninstallation under both engines'
    Write-Output 'PASS SSH17 foreign registration, backup failure and partial update rollback'
} finally {
    foreach ($mode in $desktopModes) {
        Stop-ScheduledTask -TaskName "$task-$mode" -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName "$task-$mode" -Confirm:$false -ErrorAction SilentlyContinue
    }
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -in @('powershell.exe', 'pwsh.exe') -and $_.CommandLine -and
        $_.CommandLine.Contains('"' + $install.Launcher + '"') -and $_.CommandLine.Contains('orbit-ssh://connect/v1/')
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
    $root.DeleteSubKeyTree($install.Key, $false)
    if ($configChanged) {
        if ($configWasPresent) { [IO.File]::WriteAllBytes($config, $originalConfig) }
        else { [IO.File]::Delete($config) }
    }
    if (Test-Path -LiteralPath $install.Directory) { Remove-Item -LiteralPath $install.Directory -Recurse -Force }
}
Assert ((Get-RdpSnapshot) -ceq $rdp) 'RDP snapshot changed'
Write-Output 'PASS SSH20 isolated install artifacts cleaned up'
