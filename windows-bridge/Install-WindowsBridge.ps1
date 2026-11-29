#requires -Version 7.0
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Stage','Register','Unregister','Upgrade')][string]$Action,
      [ipaddress]$ServerAddress,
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
        if ((Get-Item -Force -LiteralPath $Dest).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected runtime link.' }
        $newHash=(Get-FileHash -LiteralPath $Source).Hash
        $oldHash=(Get-FileHash -LiteralPath $Dest).Hash.ToLowerInvariant()
        if ($newHash -ne $oldHash) {
            $prior=@{'windows_worker.py'=@('812767a4d1c437d0b2e44ec9620e632f0bd8b7dca0d06ec13a0d74db8cc6bc6b','de26ebaf489399f13651beeeba92b58edc741777f9a029cc1f06dec9ec0fa4a9','53b3bbb5837a0fc0c52e2a477ef22051b6becb4d5e527dcca812b836d5df3d7f','e9cc47752f1d2e464d8bc3303ca70746750c21eaa221e50ef86836d46a06f7ae','6be7d6fb325224c39e10dfb9594e6a10264359b06e4a7632018fa456a6623430')
                     'local_documents.py'=@('df5f723a143c8302dc75231f0074cbd30e06f21a3e4df0981619ba060ae3f254','3ebb5bd5254b397a42475bc3e8dd27bf99d4afe89e517868671ae0adefee20b0','2c3941d159d40a115ed62fe158e0826e400e4d5c7fc74f88ccb5be9e9f06a5fd')
                     'workstation.py'=@('202f41fe5165f01ce6bb6853d3eabfe918e506cf1fd8435876c2404b55820367','3616a8b514a8ce3a6d9ff161fbbe466de577d50942bd7338adb29359fd145fad')}
            $prior['windows_worker.py'] += 'd22b887e27f713b0622da3d6a58e7e274b03c7cd2ebdfa77e1efafa8673df800'
            $prior['workstation.py'] += '1161c269ba10a0cf7f46e4434c9924e8ac2e53f9b7938deb45adcc8839961e41'
            $prior['windows_worker.py'] += 'ac8ada7f7dd0beb786d9563580894e74232d13048c17a10792e7863111f64c26','5cba1f3bb3728691c23263da55b43702434070116c8f3ea558230322bd5352f0'
            $prior['workstation.py'] += '9c15bcd38342b9abf4b7973609e8ff88ee57d75589086c99c149d9af1451a155','9e3b9911b2992c37a097c8ff313efac7182a27b2b1695f03c0dd6afd89fafbce'
            $prior['workstation.py'] += '17bb2cd16c1f49a6b27dc1fed698529c2d5f5926bac669bdc6ba58665f7ab5f9','8488ae437a5949423691956c6f4ae2fde580ed90a48ae418235bc1e48743bcd4'
            $prior['windows_worker.py'] += '34ba27433c89d0a977598f585df6f812582884b9d55684a9874f4e2672f0a27a','27be26c2671a614d401a5dee707d91e987b234862f07ac6dc0a16b94f1d1f5fb'
            $prior['background.js'] = @('6b884cd4d0ca04ea627557e812e85d832bdfdfa7cbbb3a5be7741b2019819213','5e403ba899397059f7b05f339697770a523e63e6408f093eb8a308fcd94ee683')
            $prior['popup.html'] = @('831062f891b7165bc997d716fc1b0bb7e6578592099f3f13a9f86e08b934cd44','40db8dc19e8079fd5dbfe8ba1d97f4a8a65adcf323c9092dc6486b9c404fb4a8')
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
function Prepare-OptionalEdge {
    $dir = Join-Path $runtime 'edge-extension'
    Ensure-Folder $dir
    Ensure-Folder (Join-Path $runtime 'private')
    $pairFile = Join-Path $runtime 'private/edge-channel.token'
    if (!(Test-Path -LiteralPath $pairFile)) {
        $bytes = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        $out = [IO.File]::Open($pairFile, 'CreateNew', 'Write', 'None')
        try { $out.Write([Text.Encoding]::ASCII.GetBytes([Convert]::ToHexString($bytes).ToLowerInvariant())) } finally { $out.Dispose() }
    }
    if ((Get-Item -Force -LiteralPath $pairFile).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected pairing file.' }
    $pair = [IO.File]::ReadAllText($pairFile)
    if ($pair -cnotmatch '^[a-f0-9]{64}$') { throw 'Unexpected existing pairing.' }
    foreach ($name in @('manifest.json','background.js','extract.js','popup.html','popup.js','settings.js')) {
        Copy-Exact (Join-Path "$PSScriptRoot/edge-extension" $name) (Join-Path $dir $name)
    }
    $paired = Join-Path $dir 'pairing.js'
    $code = 'const PAIMON_PAIR = "' + $pair + '";'
    if (!(Test-Path -LiteralPath $paired)) {
        $out = [IO.File]::Open($paired, 'CreateNew', 'Write', 'None')
        try { $out.Write([Text.Encoding]::ASCII.GetBytes($code)) } finally { $out.Dispose() }
    }
    if (((Get-Item -Force -LiteralPath $paired).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        [IO.File]::ReadAllText($paired) -cne $code) { throw 'Browser and bridge pairing differ.' }
    Write-Output "OPTIONAL_EDGE_FOLDER=$dir"
}
if ($Action -eq 'Upgrade') {
    $members = [ordered]@{'public_feeds.py'='../release/paimon-travel/public_feeds.py'
                           'edge_channel.py'='edge_channel.py'
                           'workstation.py'='../release/paimon-travel/workstation.py'; 'windows_worker.py'='windows_worker.py'}
    foreach ($folder in @($runtime, "$runtime/app", "$runtime/state")) {
        if (!(Test-Path -LiteralPath $folder -PathType Container)) { throw 'No existing installation.' }
        Ensure-Folder $folder
    }
    $task = Get-ScheduledTask -TaskName $taskName
    $worker = Join-Path $runtime 'app/windows_worker.py'
    if ($task.Actions.Execute -ne (Get-Command pythonw.exe).Source -or $task.Actions.Arguments -ne ('-B "' + $worker + '"') -or
        $task.Principal.RunLevel -ne 'Limited') { throw 'Unexpected bridge task.' }
    foreach ($name in $members.Keys) {
        $dest = Join-Path $runtime ('app/' + $name)
        if ($name -notin @('public_feeds.py', 'edge_channel.py') -and !(Test-Path -LiteralPath $dest -PathType Leaf)) { throw 'Missing installed module.' }
        Copy-Exact (Join-Path $PSScriptRoot $members[$name]) $dest
    }
    Prepare-OptionalEdge
    Write-Output 'BRIDGE_CODE_VERIFIED files=4'
    return
}
if (!$ServerAddress) { throw 'Stage requires the address of your own server (-ServerAddress).' }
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
Copy-Exact (Join-Path $PSScriptRoot 'edge_channel.py') (Join-Path $runtime 'app/edge_channel.py')
Prepare-OptionalEdge
Copy-Exact (Join-Path $PSScriptRoot '../release/paimon-travel/public_feeds.py') (Join-Path $runtime 'app/public_feeds.py')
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
