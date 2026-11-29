#requires -Version 7.0
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Stage','Register','Unregister')][string]$Action,
      [Parameter(Mandatory)][ipaddress]$ServerAddress,
      [string]$TrustedHosts=(Join-Path ([Environment]::GetFolderPath('UserProfile')) '.ssh/known_hosts'))
$ErrorActionPreference = 'Stop'
$runtime = if ($env:PAIMON_BRIDGE_HOME) {
    [IO.Path]::GetFullPath($env:PAIMON_BRIDGE_HOME)
} else {
    Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'PaimonQQDesktopBridge'
}
$taskName = 'Paimon QQ Desktop Bridge'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$sshDir = Join-Path $env:SystemRoot 'System32/OpenSSH'
if ($Action -eq 'Unregister') {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        if ($task.Actions.Execute -ne (Get-Command pythonw.exe).Source -or $task.Actions.Arguments -notlike "*$runtime*") {
            throw 'Unexpected task identity.'
        }
        Stop-ScheduledTask -TaskName $taskName
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    return
}
if ($Action -eq 'Register') {
    $worker = Join-Path $runtime 'app/windows_worker.py'
    if (!(Test-Path -LiteralPath $worker -PathType Leaf)) { throw 'Stage first.' }
    $python = (Get-Command pythonw.exe).Source
    $line = '-B "' + $worker + '"'
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (!$task) {
        $run = New-ScheduledTaskAction -Execute $python -Argument $line -WorkingDirectory (Join-Path $runtime 'app')
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
        $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -RunLevel Limited -LogonType Interactive
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        $settings.Priority=5
        Register-ScheduledTask -TaskName $taskName -Action $run -Principal $principal -Trigger $trigger -Settings $settings | Out-Null
    } elseif ($task.Actions.Execute -ne $python -or $task.Actions.Arguments -ne $line -or $task.Principal.RunLevel -ne 'Limited') {
        throw 'Unexpected existing task.'
    } elseif ($task.Settings.Priority -ne 5) {
        $saved=Join-Path $runtime 'state/logon-task-before-normal-priority.xml'
        if (!(Test-Path -LiteralPath $saved)) {
            [IO.File]::WriteAllText($saved,(Export-ScheduledTask -TaskName $taskName),[Text.Encoding]::Unicode)
        }
        $settings=$task.Settings
        $settings.Priority=5
        Set-ScheduledTask -TaskName $taskName -Settings $settings | Out-Null
    }
    Start-ScheduledTask -TaskName $taskName
    Write-Output 'WINDOWS_TASK_REGISTERED run_level=Limited trigger=interactive_logon'
    return
}
function Ensure-Folder([string]$Path) {
    if (!(Test-Path -LiteralPath $Path)) { New-Item -ItemType Directory -Path $Path | Out-Null }
    $folder = Get-Item -Force -LiteralPath $Path
    if (!$folder.PSIsContainer -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe installation location.' }
}
function Copy-Exact([string]$Source,[string]$Dest) {
    if (Test-Path -LiteralPath $Dest) {
        $newHash=(Get-FileHash -LiteralPath $Source).Hash
        $oldHash=(Get-FileHash -LiteralPath $Dest).Hash.ToLowerInvariant()
        if ($newHash -ne $oldHash) {
            $prior=@{'windows_worker.py'=@('812767a4d1c437d0b2e44ec9620e632f0bd8b7dca0d06ec13a0d74db8cc6bc6b','de26ebaf489399f13651beeeba92b58edc741777f9a029cc1f06dec9ec0fa4a9','53b3bbb5837a0fc0c52e2a477ef22051b6becb4d5e527dcca812b836d5df3d7f','e9cc47752f1d2e464d8bc3303ca70746750c21eaa221e50ef86836d46a06f7ae','6be7d6fb325224c39e10dfb9594e6a10264359b06e4a7632018fa456a6623430')
                     'local_documents.py'=@('df5f723a143c8302dc75231f0074cbd30e06f21a3e4df0981619ba060ae3f254','3ebb5bd5254b397a42475bc3e8dd27bf99d4afe89e517868671ae0adefee20b0','2c3941d159d40a115ed62fe158e0826e400e4d5c7fc74f88ccb5be9e9f06a5fd')
                     'workstation.py'=@('202f41fe5165f01ce6bb6853d3eabfe918e506cf1fd8435876c2404b55820367','3616a8b514a8ce3a6d9ff161fbbe466de577d50942bd7338adb29359fd145fad')}
            $prior['windows_worker.py'] += 'd22b887e27f713b0622da3d6a58e7e274b03c7cd2ebdfa77e1efafa8673df800'
            $prior['workstation.py'] += '1161c269ba10a0cf7f46e4434c9924e8ac2e53f9b7938deb45adcc8839961e41'
            if ($oldHash -notin $prior[[IO.Path]::GetFileName($Dest)]) { throw 'Unexpected existing installed file.' }
            $backup=Join-Path $runtime ("state/"+[IO.Path]::GetFileName($Dest)+"-"+$oldHash+".previous")
            if (!(Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $Dest -Destination $backup }
            if ((Get-FileHash -LiteralPath $backup).Hash -ne $oldHash) { throw 'Runtime backup verification failed.' }
            $staged=$Dest+'.'+[Guid]::NewGuid().ToString('N')+'.staged'
            Copy-Item -LiteralPath $Source -Destination $staged
            if ((Get-FileHash -LiteralPath $staged).Hash -ne $newHash) { throw 'Runtime candidate verification failed.' }
            [IO.File]::Move($staged,$Dest,$true)
        }
    } else {
        Copy-Item -LiteralPath $Source -Destination $Dest
    }
}
Ensure-Folder $runtime
$sid = '*' + $identity.User.Value
& icacls.exe $runtime /inheritance:r /grant:r ("${sid}:(OI)(CI)F") '*S-1-5-18:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'NTFS privacy setup failed.' }
$acl = Get-Acl -LiteralPath $runtime
$access = $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
if (!$acl.AreAccessRulesProtected -or @($access | Where-Object { $_.IdentityReference.Value -notin @($identity.User.Value,'S-1-5-18') }).Count) {
    throw 'Unexpected runtime access permissions.'
}
foreach ($sub in @('app','state','private')) { Ensure-Folder (Join-Path $runtime $sub) }
Ensure-Folder (Join-Path $runtime 'outputs')
$indexFolder=Join-Path $runtime 'state/document-index'
Ensure-Folder $indexFolder
& icacls.exe $indexFolder /inheritance:r /grant:r ("${sid}:(OI)(CI)F") '*S-1-5-18:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Document index privacy setup failed.' }
Copy-Exact (Join-Path $PSScriptRoot 'local_documents.py') (Join-Path $runtime 'app/local_documents.py')
Copy-Exact (Join-Path $PSScriptRoot 'windows_worker.py') (Join-Path $runtime 'app/windows_worker.py')
Copy-Exact (Join-Path $PSScriptRoot '../release/paimon-travel/workstation.py') (Join-Path $runtime 'app/workstation.py')
$device = Join-Path $runtime 'private/device'
if (!(Test-Path -LiteralPath $device)) {
    $PSNativeCommandArgumentPassing = 'Standard'
    & (Join-Path $sshDir 'ssh-keygen.exe') -q -t ed25519 -C 'paimon-fixed-apps' -N '' -f $device
    if ($LASTEXITCODE -ne 0) { throw 'Device key creation failed.' }
}
# Windows OpenSSH also gives its generated key an explicit Administrators ACE.
& icacls.exe $device /remove:g '*S-1-5-32-544' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the device key.' }
$privateAcl=Get-Acl -LiteralPath $device
$privateRules=$privateAcl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
if (@($privateRules | Where-Object { $_.IdentityReference.Value -notin @($identity.User.Value,'S-1-5-18') }).Count) {
    throw 'Unexpected private-key access permissions.'
}
$address = $ServerAddress.IPAddressToString
if ($ServerAddress.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork) { throw 'An IPv4 server address is required.' }
$trust = @(& (Join-Path $sshDir 'ssh-keygen.exe') -F $address -f $TrustedHosts | Where-Object { $_ -and !$_.StartsWith('#') })
if ($LASTEXITCODE -ne 0 -or !$trust.Count) { throw 'No pretrusted server key.' }
$trustFile = Join-Path $runtime "private/known_hosts-$address"
if (!(Test-Path -LiteralPath $trustFile)) {
    [IO.File]::WriteAllLines($trustFile,[string[]]$trust,[Text.Encoding]::ASCII)
} elseif ((Compare-Object $trust (Get-Content -LiteralPath $trustFile))) { throw 'Pinned trust differs.' }
$selection = Join-Path $runtime 'private/server_host'
$tmp = Join-Path $runtime ("private/server-" + [guid]::NewGuid().ToString('N'))
[IO.File]::WriteAllText($tmp,$address,[Text.Encoding]::ASCII)
[IO.File]::Move($tmp,$selection,$true)
Write-Output "STAGED server=$address outputs=$runtime\outputs credential=dedicated_ed25519"
