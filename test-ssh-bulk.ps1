# 测 X240 回传数据在 SSH 通道上的可靠吞吐（找出可用载荷上限）
$key = "$env:USERPROFILE\.ssh\id_ed25519_yp_x240"
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$tok = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
$sshOpts = @('-i', $key, '-p', '2222', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10')

function Try-Remote($label, $cmd) {
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $out = & ssh @sshOpts yp@100.75.42.122 $cmd 2>&1
  $sw.Stop()
  $text = ($out | Out-String)
  Write-Output ("{0}: bytes={1} exit={2} ms={3}" -f $label, $text.Trim().Length, $LASTEXITCODE, $sw.ElapsedMilliseconds)
  if ($text.Length -gt 0) { Write-Output ("   head: " + $text.Substring(0, [Math]::Min(120, $text.Trim().Length))) }
}

Try-Remote 'A 1KB' "head -c 1024 /dev/urandom | base64 -w0"
Try-Remote 'B 4KB' "head -c 3072 /dev/urandom | base64 -w0"
Try-Remote 'C 16KB' "head -c 12288 /dev/urandom | base64 -w0"
Try-Remote 'D compact-gzip-b64' "curl -s -H 'X-Fleet-Token: $tok' 'http://127.0.0.1:8790/sessions?compact=1' | gzip -9 | base64 -w0"
Try-Remote 'E plain-json' "curl -s -H 'X-Fleet-Token: $tok' 'http://127.0.0.1:8790/sessions?compact=1'"
