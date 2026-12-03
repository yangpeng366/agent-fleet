# 部署 agentd 到 X240（yp-x240，Tailscale 100.75.42.122）
$ErrorActionPreference = 'Stop'
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
$key = "$env:USERPROFILE\.ssh\id_ed25519_yp_x240"
$host_ = 'yp@100.75.42.122'
$ssh = @('-i', $key, '-p', '2222', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10')
$scp = @('-i', $key, '-P', '2222', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10')

Write-Output '--- 1) 远端建目录 ---'
& ssh @ssh $host_ "mkdir -p ~/agent-fleet/logs ~/.fleetd ~/.config/systemd/user && echo ok"

Write-Output '--- 2) 上传 agentd.py 与 unit ---'
& scp @scp "$dir\agentd.py" "${host_}:/home/yp/agent-fleet/agentd.py"
& scp @scp "$dir\agentd-x240.service" "${host_}:/home/yp/agent-fleet/agentd.service"

Write-Output '--- 3) 安装并启动 ---'
& ssh @ssh $host_ "cp ~/agent-fleet/agentd.service ~/.config/systemd/user/agentd.service && chmod +x ~/agent-fleet/agentd.py && systemctl --user daemon-reload && systemctl --user enable --now agentd.service && sleep 3 && systemctl --user is-active agentd.service && tail -5 ~/agent-fleet/logs/agentd.err"

Write-Output '--- 4) 从主力机探测 ---'
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$token = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
try {
  $h = Invoke-RestMethod -Uri 'http://100.75.42.122:8790/health' -TimeoutSec 10
  Write-Output ('health: ' + ($h | ConvertTo-Json -Compress))
  $s = Invoke-RestMethod -Uri 'http://100.75.42.122:8790/sessions' -Headers @{ 'X-Fleet-Token' = $token } -TimeoutSec 30
  Write-Output ('sessions=' + $s.sessions.Count)
  $s.sessions | Select-Object -First 6 @{ n = 'id'; e = { $_.id.Substring(0, 8) } }, status, cwd_short, age_sec | Format-Table -AutoSize
} catch {
  Write-Output ('探测失败: ' + $_.Exception.Message)
}
