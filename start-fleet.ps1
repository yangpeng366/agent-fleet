# 启动本机 agentd + fleetd 常驻进程（可重复执行）
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
Set-Location $dir

Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*agentd.py*' -or $_.CommandLine -like '*fleetd.py*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process -Filter "Name='pwsh.exe'" |
  Where-Object { $_.CommandLine -like '*run-agentd*' -or $_.CommandLine -like '*run-fleetd*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 2

Start-Process -FilePath 'pwsh' -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-File', ('"' + "$dir\run-agentd.ps1" + '"')) -WindowStyle Hidden
Start-Process -FilePath 'pwsh' -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-File', ('"' + "$dir\run-fleetd.ps1" + '"')) -WindowStyle Hidden
Start-Sleep -Seconds 10

Write-Output '== python procs =='
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Select-Object ProcessId, @{n = 'cmd'; e = { ($_.CommandLine -replace '\s+', ' ').Substring(0, [Math]::Min(70, $_.CommandLine.Length)) } } |
  Format-Table -AutoSize
Write-Output '== agentd health =='
curl.exe -m 10 -s http://127.0.0.1:8790/health
Write-Output ''
Write-Output '== fleetd state (first 600 chars) =='
$s = curl.exe -m 15 -s http://127.0.0.1:8791/api/state
if ($s) { $s.Substring(0, [Math]::Min(600, $s.Length)) } else { 'no response' }
Write-Output ''
Write-Output '== fleetd err tail =='
Get-Content (Join-Path $dir 'logs\fleetd.err') -Tail 12 -ErrorAction SilentlyContinue
