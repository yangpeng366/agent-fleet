# 常驻运行 fleetd 控制台（崩溃即拉起），供计划任务调用
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
Set-Location $dir
while ($true) {
  $p = Start-Process -FilePath 'python' -ArgumentList @('fleetd.py') -WorkingDirectory $dir -WindowStyle Hidden `
       -RedirectStandardOutput (Join-Path $dir 'logs\fleetd.out') `
       -RedirectStandardError (Join-Path $dir 'logs\fleetd.err') -PassThru
  Write-Output ("fleetd started pid=" + $p.Id + " at " + (Get-Date -Format s))
  $p.WaitForExit()
  Write-Output ("fleetd exited code=" + $p.ExitCode + " at " + (Get-Date -Format s))
  Start-Sleep -Seconds 5
}
