# agentd 端到端自测：派新活 -> 等结果 -> 续接 -> 读详情
$ErrorActionPreference = 'Stop'
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$token = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
$h = @{ 'X-Fleet-Token' = $token }
$base = 'http://127.0.0.1:8790'
$scratch = Join-Path $dir 'scratch'
New-Item -ItemType Directory -Force -Path $scratch | Out-Null

Write-Output '--- 1) 派新活 ---'
$body = @{ cwd = $scratch; text = '只回复这一行：FLEET_PONG' } | ConvertTo-Json -Compress
$r = Invoke-RestMethod -Uri "$base/run" -Method Post -Headers $h -ContentType 'application/json' -Body $body -TimeoutSec 30
$tid = $r.task.id
Write-Output ("task=" + $tid + " pid=" + $r.task.pid)

Write-Output '--- 2) 等任务结束 ---'
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Seconds 5
  $t = Invoke-RestMethod -Uri "$base/task/$tid" -Headers $h -TimeoutSec 20
  if ($t.task.state -ne 'running') { break }
}
Write-Output ("state=" + $t.task.state + " exit=" + $t.task.exit_code)
Write-Output ("last_message=" + ($t.task.last_message -replace "`r?`n", ' | '))
if (-not $t.task.last_message) {
  Write-Output '--- 任务日志尾部 ---'
  Get-Content $t.task.log -Tail 25
}

Write-Output '--- 3) 找新会话并续接 ---'
$s = Invoke-RestMethod -Uri "$base/sessions" -Headers $h -TimeoutSec 40
$new = $s.sessions | Where-Object { $_.cwd -like '*agent-fleet*scratch*' } | Select-Object -First 1
if (-not $new) { Write-Output '未找到新会话'; exit 1 }
Write-Output ("new session=" + $new.id + " status=" + $new.status)
$pbody = @{ session_id = $new.id; text = '再只回复这一行：FLEET_PONG2' } | ConvertTo-Json -Compress
$p = Invoke-RestMethod -Uri "$base/prompt" -Method Post -Headers $h -ContentType 'application/json' -Body $pbody -TimeoutSec 30
$ptid = $p.task.id
Write-Output ("prompt task=" + $ptid)
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Seconds 5
  $pt = Invoke-RestMethod -Uri "$base/task/$ptid" -Headers $h -TimeoutSec 20
  if ($pt.task.state -ne 'running') { break }
}
Write-Output ("prompt state=" + $pt.task.state + " exit=" + $pt.task.exit_code)
Write-Output ("prompt last_message=" + ($pt.task.last_message -replace "`r?`n", ' | '))

Write-Output '--- 4) 读会话详情 ---'
$d = Invoke-RestMethod -Uri "$base/session/$($new.id)" -Headers $h -TimeoutSec 30
Write-Output ("messages=" + $d.session.messages.Count + " status=" + $d.session.status)
$d.session.messages | Select-Object -Last 4 | ForEach-Object { Write-Output ("  [" + $_.role + "] " + (($_.text -replace "`r?`n", ' ') | ForEach-Object { if ($_.Length -gt 160) { $_.Substring(0,160) } else { $_ } })) }
