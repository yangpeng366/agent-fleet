# 启动本机 agentd（主力机）
$ErrorActionPreference = 'Stop'
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
Set-Location $dir
New-Item -ItemType Directory -Force -Path (Join-Path $dir 'logs') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dir 'state') | Out-Null
$codex = 'D:\npm-global\node_modules\@openai\codex\node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin\codex.exe'
# token 从 hosts.json 读（该文件不入库）；也可用环境变量 FLEET_TOKEN 覆盖
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$fleetToken = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
if (-not $fleetToken) { throw 'hosts.json 缺 fleet_token（或未设 FLEET_TOKEN）' }
$argList = @(
  'agentd.py',
  '--host-name', 'main',
  '--bind', '127.0.0.1',
  '--port', '8790',
  '--sessions-root', "$env:USERPROFILE\.codex\sessions",
  '--codex-bin', $codex,
  '--token', $fleetToken,
  '--state-dir', ('"' + (Join-Path $dir 'state') + '"'),
  '--allow-root', 'D:\gitAll',
  '--allow-root', ('"' + 'D:\BaiduSyncdisk\Obsidian Vault\当前项目' + '"')
)
$p = Start-Process -FilePath 'python' -ArgumentList $argList -WorkingDirectory $dir -WindowStyle Hidden `
     -RedirectStandardOutput (Join-Path $dir 'logs\agentd.out') `
     -RedirectStandardError (Join-Path $dir 'logs\agentd.err') -PassThru
Write-Output ("agentd pid=" + $p.Id)
Start-Sleep -Seconds 3
try {
  $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8790/health' -TimeoutSec 8
  Write-Output ("health: " + ($h | ConvertTo-Json -Compress))
} catch {
  Write-Output ("health failed: " + $_.Exception.Message)
}
