# 对比：直连 Tailscale UDP vs SSH 隧道（TCP）拉取 X240 会话列表
$key = "$env:USERPROFILE\.ssh\id_ed25519_yp_x240"
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$tok = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
$out = "$env:TEMP\x240s_tunnel.json"

Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" | Where-Object { $_.CommandLine -like '*8799*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 1

$tp = Start-Process -FilePath 'ssh' -ArgumentList @(
  '-i', $key, '-p', '2222', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes',
  '-o', 'ServerAliveInterval=30', '-N', '-L', '127.0.0.1:8799:100.75.42.122:8790',
  'yp@100.75.42.122') -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 4
Write-Output ("tunnel pid=" + $tp.Id)

Write-Output '== SSH 隧道 -> 127.0.0.1:8799 =='
curl.exe -m 30 -s -o $out -w "  http=%{http_code} bytes=%{size_download} t=%{time_total}`n" -H "X-Fleet-Token: $tok" http://127.0.0.1:8799/sessions

Write-Output '== 直连 Tailscale -> 100.75.42.122:8790 =='
curl.exe -m 20 -s -o NUL -w "  http=%{http_code} bytes=%{size_download} t=%{time_total}`n" -H "X-Fleet-Token: $tok" http://100.75.42.122:8790/sessions
