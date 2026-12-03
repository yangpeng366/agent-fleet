# agent-fleet —— 手机上管多个机器上的 Codex 会话

> 在手机浏览器里打开一个面板，就能看到主力机 / 辅助机上的 Codex 会话，**直接给某条会话回话**；
> 也可从飞书里用 `/r <会话id> <话>` 投递。零第三方依赖（仅标准库），Windows / Linux 通用。

**场景关键词**：agent fleet、Codex 会话代理、手机面板、远程投递、飞书机器人、多主机编排、
桌面端 GUI 自动化投递（OpenEyes）、白名单派活、会话看板。

## 它能做什么

| 能力 | 说明 |
| --- | --- |
| 手机会话面板 | `http://<tailnet-IP>:8791/`：按主机分组列出 Codex 会话（状态、工作目录、最后一条消息） |
| 给会话回话 | 面板里每条会话带输入框，**投递到指定会话**（走 `codex exec resume`） |
| 桌面端投递 | 会话正在桌面端跑着时，可改走 GUI：打开桌面端、粘帖、点发送（OpenEyes 驱动） |
| 派新活 | 在白名单目录下起一个新的 Codex 会话跑任务 |
| 飞书通道 | 飞书里 `/r <会话id> <话>` 回话、`/run <主机> <目录> <任务>` 派活、`/s` 看会话 |
| 多主机 | 一个 fleetd 聚合多台 agentd（主力机 + X240 等），弱网链路有压缩与重试 |

## 快速开始

```bash
git clone <this-repo> agent-fleet && cd agent-fleet
cp hosts.example.json hosts.json      # 填 fleet_token / feishu_open_id / 主机列表
python fleetd.py                       # 控制台（面板 + 飞书），默认 0.0.0.0:8791
python agentd.py --host-name main --bind 127.0.0.1 --port 8790 \
    --sessions-root ~/.codex/sessions --codex-bin "$(which codex)" \
    --token <与 hosts.json 相同> --state-dir ./state \
    --allow-root ~/apps --allow-root ~/work
```

Windows 上用 `start-agentd.ps1` / `run-agentd.ps1`（token 从 `hosts.json` 读，不再硬编码）。

要点：

- `fleet_token` 是主机间共享密钥，所有 `/` 接口（除 `/health`）都要带头 `X-Fleet-Token`。
- `hosts.json` **不入库**（见 `.gitignore`）；也可用环境变量 `FLEET_TOKEN` / `FLEET_FEISHU_OPEN_ID` 覆盖。
- `--allow-root` 是派活白名单：不在白名单里的目录一律拒绝，避免聊天里一句话就把活派到任意路径。
- 面板只监听 tailnet（或 `127.0.0.1` + 反代），**别直接暴露到公网**。

## 面向 Agent 的接入方式

接口极简，下游 agent 直接 HTTP 调用即可（凭据只有 `X-Fleet-Token` 一个头）。

### agentd（被控端，单机）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 本机概况（无需 token） |
| GET | `/sessions?compact=1` | 会话清单；`compact=2` 为极简载荷（弱网用），可加 `&limit=N` |
| GET | `/session/<id>` | 会话详情（近若干条消息） |
| POST | `/prompt` | `{session_id, text}` 续接既有会话；`via:"desktop"` 改走桌面端 GUI 投递 |
| POST | `/run` | `{cwd, text, model?}` 在白名单目录新起一个会话 |
| GET | `/task/<id>` | 任务状态与末条回复 |
| POST | `/task/<id>/kill` | 终止任务 |

### fleetd（聚合端）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/state` | 面板数据：各主机会话、状态、最后消息 |
| POST | `/api/prompt` | `{host, session_id, text}` 投递（可带 `via:"desktop"`） |
| POST | `/api/run` | `{host, cwd, text}` 派活 |
| GET | `/api/notify` | 把面板摘要推飞书 |

示例：

```bash
curl -s http://127.0.0.1:8791/api/state | jq '.hosts[].sessions[] | {id,status,cwd_short}'
curl -s -X POST http://127.0.0.1:8790/prompt -H "X-Fleet-Token: $FLEET_TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"session_id":"<uuid>","text":"继续做第 3 步"}'
```

## 架构

```
手机浏览器 ──HTTP──▶ fleetd(8791) ──HTTP──▶ agentd(8790, 主力机) ──▶ codex exec resume <会话>
     │                   │                        │
     └──飞书事件──▶ lark-cli 事件流              └──▶ ~/.codex/sessions/**/rollout-*.jsonl
```

- `fleetd`：聚合、面板、飞书通道。
- `agentd`：单机会话代理（读 rollout 文件判状态、按需续接会话、追踪任务）。
- 两者都只依赖 Python 标准库。

## 实践与调试（症状 → 原因 → 对策）

| 症状 | 原因 | 对策 |
| --- | --- | --- |
| 面板能看到会话，**点发送没反应 / 报超时** | `agentd` 每个请求都 `os.walk` 整棵 `~/.codex/sessions`（数百个 rollout，冷盘 20+ 秒），正好撞上聚合端硬编码的 12 秒 `POST` 超时 | `agentd` 加**会话文件索引缓存**（TTL 60s，未命中强制重建，启动时后台预热）；聚合端 `post()` 超时改为**认 `hosts.json` 里按主机配的 timeout**。实测：投递 13.1s → 0.33s |
| 列表慢、面板转圈 | 同上（`/sessions` 也要全树扫描） | 同上；实测 6.5s → 0.28s |
| 面板一直显示「正在…」，子进程却没起来 | 点击回调里调用了不存在的函数（异常被 WinForms 吞掉），`pending` 卡在 `Proc=$null` | 异常要显式 catch 并落日志；改完用「函数名 grep 位置」复核顶层定义，别只看解析通过（嵌套函数语法也合法） |
| 投递到「运行中」的会话被拒 | 防双写：同一会话不能有两个写入方 | 桌面端在跑时改用 `via:"desktop"`（GUI 投递）；或先在桌面端结束该轮 |
| 面板飞书推送卡 90 秒 | `lark-cli` 子进程同步超时，阻塞了请求线程 | 后续改异步；当前别把推送和投递放同一线程 |
| agentd 起来后首个请求特别慢 | 冷盘首次遍历会话目录 | 启动时后台预热索引（`main()` 内 `_warm` 线程） |

## 配置项（`hosts.json`）

| 键 | 含义 |
| --- | --- |
| `fleet_token` | 主机间共享密钥（32 位十六进制随机串），**不入库** |
| `bind` / `port` | 面板监听地址与端口（默认 `0.0.0.0:8791`） |
| `panel_url` | 面板对外地址（飞书消息里用） |
| `feishu_open_id` | 飞书推送对象（**不入库**） |
| `hosts[]` | 各被控端：`name`/`alias`/`url`/`compact`/`timeout`/`retries`/`limit` |

## 安全

- `hosts.json`、`.env`、日志与状态目录都不入库（`.gitignore` 已排除）。
- 派活目录有白名单（`--allow-root`），避免被诱导在任意路径执行任务。
- 面板务必只开在 tailnet / 内网；公网暴露前请自行加鉴权与 TLS。

## 不做什么

- 不做多用户/权限体系（单机自用工具，一个共享 token）。
- 不托管、不改写 Codex 自身的会话数据（只读 rollout 文件）。
- 不做跨机任务编排与依赖调度（那是 `agent-cloud-harness` 的活）。

## License

MIT © 2026 yangpeng