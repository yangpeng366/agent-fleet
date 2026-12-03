# 常驻运行本机 agentd（崩溃即拉起），供计划任务调用
$dir = "D:\BaiduSyncdisk\Obsidian Vault\当前项目\agent-fleet"
Set-Location $dir
$codex = 'D:\npm-global\node_modules\@openai\codex\node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin\codex.exe'
# token 从 hosts.json 读（该文件不入库）；也可用环境变量 FLEET_TOKEN 覆盖
$cfg = Get-Content (Join-Path $dir 'hosts.json') -Raw | ConvertFrom-Json
$fleetToken = if ($env:FLEET_TOKEN) { $env:FLEET_TOKEN } else { $cfg.fleet_token }
if (-not $fleetToken) { throw 'hosts.json 缺 fleet_token（或未设 FLEET_TOKEN）' }
$argList = @(
  'agentd.py', '--host-name', 'main', '--bind', '127.0.0.1', '--port', '8790',
  '--sessions-root', "$env:USERPROFILE\.codex\sessions", '--codex-bin', $codex,
  '--token', $fleetToken,
  '--state-dir', ('"' + (Join-Path $dir 'state') + '"'),
  '--allow-root', 'D:\gitAll',
  '--allow-root', ('"' + 'D:\BaiduSyncdisk\Obsidian Vault\当前项目' + '"')
)
while ($true) {
  $p = Start-Process -FilePath 'python' -ArgumentList $argList -WorkingDirectory $dir -WindowStyle Hidden `
       -RedirectStandardOutput (Join-Path $dir 'logs\agentd.out') `
       -RedirectStandardError (Join-Path $dir 'logs\agentd.err') -PassThru
  Write-Output ("agentd started pid=" + $p.Id + " at " + (Get-Date -Format s))
  $p.WaitForExit()
  Write-Output ("agentd exited code=" + $p.ExitCode + " at " + (Get-Date -Format s))
  Start-Sleep -Seconds 5
}
