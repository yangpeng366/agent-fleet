# 注册 Windows 计划任务（登录即起，崩溃自拉起）
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
$user = "$env:USERDOMAIN\$env:USERNAME"

function Register-FleetTask($name, $script, $desc) {
  $act = New-ScheduledTaskAction -Execute 'pwsh.exe' `
        -Argument ('-NoProfile -WindowStyle Hidden -File "' + $script + '"')
  $trg = New-ScheduledTaskTrigger -AtLogOn -User $user
  $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
  try {
    Register-ScheduledTask -TaskName $name -Action $act -Trigger $trg -Settings $set -Description $desc -Force | Out-Null
    Write-Output ("registered: " + $name)
  } catch {
    Write-Output ("FAILED " + $name + ": " + $_.Exception.Message)
  }
}

Register-FleetTask 'FleetAgentd' "$dir\run-agentd.ps1" 'Agent 舰队：主力机会话代理'
Register-FleetTask 'FleetConsole' "$dir\run-fleetd.ps1" 'Agent 舰队：控制台（面板+飞书通知）'

Write-Output '== 任务列表 =='
Get-ScheduledTask -TaskName 'Fleet*' -ErrorAction SilentlyContinue |
  Select-Object TaskName, State | Format-Table -AutoSize
