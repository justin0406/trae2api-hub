# Trae2API-Hub

**Trae 国际版 / 国内版 双区多账号 → OpenAI / Anthropic 兼容网关**。单进程多线程，**只依赖 Python 3.11+ 标准库**，零第三方包。

以 [shuishuipingan/trae2api-hub](https://github.com/shuishuipingan/trae2api-hub)（MIT，v1.11.0）为协议与功能基座，按 [raccoon2api-hub](https://github.com/justin0406/raccoon2api-hub) / [workbuddy2api-hub](https://github.com/justin0406/workbuddy2api-hub) 的工程模式重组，并吸收融合了 GitHub 上多个优质 trae2api 项目的被验证做法（见文末「吸收来源」）。

> ⚠️ 本项目是**非官方**自托管网关，与 Trae 官方无隶属关系；仅限**本人拥有合法访问权的账号、个人自用/学习**。请遵守所在地法律与官方服务条款，不要用于商业转售、批量注册、绕过配额或对外中转。使用风险自负。

---

## 核心特性

- 🌐 **双区直连**：国内版（`cn`，`api.trae.com.cn` / `trae-api-cn.mchost.guru`）与国际版（`intl`，`core-normal.traeapi.us`）同池共存；**无需 Trae 桌面版**，Docker / Linux 可直接运行。
- 🔁 **按模型自动换区**：显式 `?realm=` / `X-Realm` 与 Key 绑定出口优先，其余按模型归属/账号可用性自动选出口；响应头 `X-Trae-Realm` 标注实际出口。
- 🧠 **模型目录**：`/v1/models` 使用同区快照 + 网关可用性，保持客户端模型 ID 稳定；`/models/available` 提供面板实时目录诊断。
- 👥 **多账号池**：加权轮转（平滑 WRR）、会话亲和（按 API Key 隔离）、并发闸门、冷却/熔断、刷新失败退避、每日限额护栏（全局 / 分区 / 账号级）；周期刷新令牌（ExchangeToken 轮换式，默认提前 24h）。
- 🧾 **双协议 + 三入口**：OpenAI **Chat Completions**（`/v1/chat/completions`）、OpenAI **Responses**（`/v1/responses`，Codex）、**Anthropic Messages**（`/v1/messages`，Claude Code，支持 `x-api-key`）；流式 SSE、`reasoning_content`、工具调用、DSML/泄漏工具调用回读守卫、SSE 注释心跳。
- 🛰️ **CN SOLO 通道**：`Doubao-Seed-Code`、`deepseek-v4.1-flash`、`glm-5.3`、`kimi-k3` 等 20 个 SOLO 模型走纯 HTTP `llm_utils_chat`，支持增量流式、内联 Base64 图片限额、函数/自由格式工具；另有可选 **Qoder CN** 第三上游（`qoder/<key>`，仅 Chat Completions）。
- 🔐 **账号接入**：浏览器 OAuth 登录（本机环回 / 远程粘贴回调）、refreshToken / PAT 导入、JSON 导入、桌面端扫描导入；企业账号明确隔离（`unsupported_enterprise_account`）。
- 🛡️ **API Key 治理**：多 Key、独立出口绑定、启停、模型通配白名单、Key 级日请求/日 Token 配额、全局封禁模型；按 Key 的用量透视。
- 📊 **额度预警与自动降级**：额度耗尽（4008 → HTTP 429 + `Retry-After`）/ 需升级模型时自动切换备用模型并打 `X-Trae-Degraded`；额度阈值告警。
- 🖥️ **单页管理面板**（`/`）：双区总览、账号池、模型库、路由规则/分组/分层、用量分析、客户端接入、设置与日志；面板口令与 API Key 分离（PBKDF2-SHA256 签名会话、重启不掉登录、登录限速）。
- 💾 **运维**：定时保活 / 用量刷新 / 目录刷新 / 模型探测 / 到期提醒；配置导出/恢复（先写回滚备份）；版本检测与一键更新；Docker / Compose 多架构镜像。

### 本仓新增 / 吸收的增强能力

| 能力 | 说明 | 吸收来源 |
|---|---|---|
| **SOCKS5 / SOCKS5H 出口** | 账号级 / 区域兜底代理真正支持 `socks5://`、`socks5h://`（含账号密码认证、IPv4/IPv6、域名远程解析），纯标准库 RFC 1928/1929 隧道；数据面、模型目录、刷新、签到、SOLO、Webhook 统一生效 | workbuddy2api-hub / raccoon2api-hub（`wb_socks5.py` ← niyou #99） |
| **流式复读守卫** | 思考或正文无限复读同一行/同一片段时终止流并下发标准终止帧（`finish_reason: "stop"`），不误杀正常长文本；可在设置页/环境变量关闭 | xhx2api / rsfree → raccoon2api-hub `raccoon_loopguard.py` |
| **非流式自动续写** | 只产出思考、正文疑似截断或 `finish_reason=length` 时自动追加「请继续」并合并正文/思考/用量，最多 N 次；短回答高度相似时停手；工具调用轮次永不续写 | [wangqi233/trae2api](https://github.com/wangqi233/trae2api) `auto-continue.js` |
| **`model=auto` 自动任务路由** | 未指定模型或 `model=auto` 时，按请求形态选模型：工具/图片/长上下文/代码排障 → 复杂模型，短对话 → 轻量模型；响应头 `X-Trae-Auto-Model` 可观测；显式模型原样透传 | [autumnsentiment/Trae2api-cn](https://github.com/autumnsentiment/Trae2api-cn) |
| **账号级出站节拍** | 同一账号请求按「最小间隔 + 随机抖动」预约发起时刻（建议 400ms + 0~120ms），限流场景下降低撞墙概率；默认关闭，面板可热开启 | [liaohuiwen666/TRAE2API](https://github.com/liaohuiwen666/TRAE2API) v1.3.0 / workbuddy2api-hub |
| **随机签到排程** | 默认关闭；开启后在窗口（默认北京时间 06:00–21:00）内为每个账号随机分配签到时刻，任意两账号间隔 ≥ 最小间隔（窗口装不下自动压缩并如实标注）；每日计划落盘、新账号顺延次日、失败退避补签；`/checkin/plan` 可查 | liaohuiwen666/TRAE2API v1.1.0–1.2.0 |
| **9074 账号隔离设备代际** | 签到命中 9074 风控时只推进命中账号的稳定派生设备代际（`device_generation`）并冷却 30 分钟，不影响其他账号；OAuth 绑定的显式设备标识保持不变 | liaohuiwen666/TRAE2API v1.3.0 |
| **Webhook 告警** | 4015/4019 风控、4008 额度耗尽、4011 限流、登录态失效停用事件推送 JSON / 飞书 / 企业微信机器人；按「事件+账号」去重、异步发送不阻塞；面板可测 | raccoon2api-hub `_alert_webhook` |
| **实时流量指标** | 进程内 60 秒环形桶：RPM、TPM、进行中对话数、失败数、节拍等待数；`GET /usage/live` | raccoon2api-hub `_LiveUsage`（← niyou v2.6.0） |
| **非 root 容器基线** | 镜像使用 `python:3.11-slim` + UID 10001，`/app` 只读运行、仅挂载 `accounts` / `usage` 可写；构建期资源自检 | raccoon2api-hub / workbuddy2api-hub |

---

## 快速开始

### 方式一：本机直接运行

需要 **Python 3.11+**（无任何第三方依赖）。

```bash
# Linux / macOS
chmod +x start-trae2api-hub.sh
./start-trae2api-hub.sh                    # 127.0.0.1:8791
./start-trae2api-hub.sh 9000               # 指定端口

# 或者直接：
python3 trae2api.py --port 8791 --api-key sk-your-key \
  --panel-password 你的管理口令

# 局域网可见（强制生成/要求 API Key，首次随机 Key 打印在日志并保存）
./start-trae2api-hub-lan.sh
```

Windows 双击 `start-trae2api-hub.bat`（局域网用 `start-trae2api-hub-lan.bat`）；旧脚本名 `start-trae-proxy*.bat/.sh` 保留为兼容转发。

- API Base：`http://127.0.0.1:8791/v1`
- 管理面板：`http://127.0.0.1:8791/`
- 面板默认密码：`admin`（登录后请立即修改；LAN 模式务必修改或启动时传 `--panel-password`）

首次使用：打开面板 → 「添加账号」→ 浏览器 OAuth 登录 / 粘贴 refreshToken(PAT) / 导入 JSON / 扫描本机 Trae 客户端 → 在「设置」确认网关与 Key。

### 方式二：Docker Compose

```bash
cp settings.example.json accounts/settings.json   # 可选：预置增强配置
docker compose up -d --build
docker compose logs -f trae2api-hub
# 首次以 LAN 模式启动会生成随机 API Key，打印在日志：
docker compose logs trae2api-hub | grep -i "api key"
```

- 端口：`8791`；持久化：`./accounts`（凭证/设置）、`./usage`（用量流水/任务与签到计划状态）
- 服务以 UID 10001 运行，挂载目录需可写（`chown -R 10001:10001 accounts usage` 或在宿主机放宽权限）

### 方式三：GHCR 预构建镜像

```bash
docker pull ghcr.io/<owner>/trae2api-hub:latest
docker run -d --name trae2api-hub --restart unless-stopped \
  -p 8791:8791 \
  -v $(pwd)/accounts:/app/accounts \
  -v $(pwd)/usage:/app/usage \
  -e TZ=Asia/Shanghai \
  ghcr.io/<owner>/trae2api-hub:latest
```

健康检查：`GET /ping`（永远 200、不需 Key、不查账号池）。

服务器侧参考部署（aliyun-hk，`127.0.0.1:8791`，由 Caddy 反代 `trae.343177.xyz`）见 `deploy/compose.yml`：`accounts/` 与 `usage/` 归属 UID 10001，口令放 `secrets.env`（0600，不进仓库）。

---

## 接口一览

### OpenAI 兼容面（`Authorization: Bearer <API Key>`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/v1/models` | 双区模型目录（`?realm=cn\|intl`）；含上下文/最大输出/思考档位/Free 标记 |
| POST | `/v1/chat/completions` | `stream: true/false`；工具调用、思考内容（`reasoning_content`）透传；`model=auto` 自动任务路由 |
| POST | `/v1/responses` | Codex Responses API（JSON 与流式 SSE、function/custom 工具、namespace） |
| POST | `/v1/agent/chat` | 显式 Agent（SOLO）入口 |
| POST | `/v1/messages` | Anthropic Messages（Claude Code 直连；也接受 `x-api-key`） |
| POST | `/v1/messages/count_tokens` | 本地估算 token，不发上游 |

### 管理面（面板会话 `X-Panel-Token` 或 API Key；敏感端点仅面板会话）

`GET /`（面板）、`POST /panel/login` `/panel/logout` `/panel/password`、`GET /panel/status`、
`GET /accounts` `/accounts/export` `/accounts/credits` `/usage/recent` `/usage/stats` `/usage/live` `/usage/perf` `/usage/daily` `/usage/by-key`、
`POST /accounts/{checkin,refresh,test,set,set-all,delete,import,login/start,login/poll,note,bind-device,checkin-when-disabled}`、
`GET/POST /scheduler` `/tasks` `/settings` `/logs` `/checkin/plan`、
`POST /settings/save`（支持 `features` / `alerts` / `auto_degrade` / `limits` / `api_keys` 等）、`POST /alerts/test`、
`GET /config/export`、`POST /config/restore`、`GET /health`、`GET /agents`、`POST /agents/apply`（本机写客户端配置）、`GET /update/check`。

### 调用示例

```bash
curl http://127.0.0.1:8791/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"model":"glm-5.3","messages":[{"role":"user","content":"用三句话介绍 Trae"}],"stream":true}'

# model=auto：轻量短问答走 deepseek-v4.1-flash；带工具/代码/长上下文走 Doubao-Seed-2.1-Pro
curl http://127.0.0.1:8791/v1/chat/completions \
  -H "Authorization: Bearer YOUR_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"你好"}]}'

# Anthropic（Claude Code）
export ANTHROPIC_BASE_URL=http://127.0.0.1:8791
export ANTHROPIC_AUTH_TOKEN=YOUR_API_KEY

# 模型列表
curl "http://127.0.0.1:8791/v1/models?realm=cn" -H "Authorization: Bearer YOUR_API_KEY"
```

OpenAI Python SDK：

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:8791/v1", api_key="YOUR_API_KEY")
resp = client.chat.completions.create(model="GLM-5.3", messages=[{"role": "user", "content": "你好"}])
print(resp.choices[0].message.content)
```

---

## 账号与双区

- **国内版 `cn`**：`glm-*` / `kimi-*` / `qwen*` / `doubao-*` / `deepseek-*` 等；SOLO 模型自动走纯 HTTP Agent 通道（无需本机 Trae 进程）；每日可签到。
- **国际版 `intl`**：`Gemini-*` / `GPT-*` / `Claude-*` / `Grok-*` 等，使用当前客户端版本头 + `Authorization: Bearer` 直连 `llm_raw_chat`。
- **自动换区**：未显式指定且未绑 Key 时按模型归属与账号可用性自动路由（`X-Trae-Realm-Reason` 给出原因）；模型需升级返回 `upgrade_required` 而不伪装成风控；4008 免费额度耗尽统一转 **HTTP 429 + `Retry-After: 60`**，不冷却账号。
- **企业版**：明确不支持（`docs/ENTERPRISE.md`），导入/刷新/请求前拒绝，不回退个人版协议。
- **Qoder CN（可选第三上游）**：仅显式 `qoder/<key>` 模型走 Qoder Chat Completions，不抢占 Trae 路由；环境变量 `QODER_CN_TOKEN` / `QODER_CN_UID` / `QODER_CN_MACHINE_ID` 配齐才启用。

账号导入方式：浏览器 OAuth（推荐）、粘贴 refreshToken/PAT（`cn` 或 `intl` 需显式选）、账号 JSON 批量导入、扫描本机 Trae 客户端凭证（不自动导入，需面板确认）。导出/导入会写入自动备份；`accounts/` 含明文凭证，**绝不要提交或分享**。

---

## 网关增强配置（`settings.json`）

面板「设置 → 网关增强（吸收特性）」可改，保存后热生效；也可直接编辑 `accounts/settings.json`（示例见 `settings.example.json`）。

### `features`

| 键 | 默认 | 说明 |
|---|---|---|
| `loop_guard` | `true` | 流式思考/正文复读守卫；环境变量 `TRAE_LOOP_GUARD=0` 可强制关闭 |
| `auto_continue.enabled` | `true` | 非流式自动续写开关（流式不适用） |
| `auto_continue.max_continues` | `3` | 单次请求最多续写轮数（0 = 关闭） |
| `auto_continue.text_threshold` / `similarity_threshold` | `200` / `0.5` | 短回答判定阈值与防重复相似度阈值 |
| `auto_model.enabled` | `true` | `model=auto` / 未传 model 时自动选模型 |
| `auto_model.simple` / `complex` | `deepseek-v4.1-flash` / `Doubao-Seed-2.1-Pro` | 轻量 / 复杂模型名（可改成任意 Trae 模型） |
| `auto_model.long_chars` | `12000` | 超过该字符数视为长上下文 → 复杂模型 |
| `account_pacing.min_interval_ms` / `jitter_ms` | `0` / `0` | 同一账号两次出站的最小间隔与随机抖动（毫秒）；建议 `400` / `120` |
| `random_checkin.enabled` | `false` | 随机签到排程（开启后接管定时批量签到） |
| `random_checkin.window_start` / `window_minutes` / `min_gap_minutes` | `06:00` / `900` / `10` | 北京时间窗口起止与账号间最小间隔；窗口装不下自动压缩并在计划中标记 |

### `alerts`

| 键 | 默认 | 说明 |
|---|---|---|
| `webhook_url` | 空 | 告警 Webhook 地址；留空关闭。也可用环境变量 `TRAE_ALERT_WEBHOOK_URL` |
| `webhook_kind` | `json` | `json`（原文）/ `feishu`（飞书机器人）/ `wecom`（企业微信机器人） |
| `dedup_seconds` | `1800` | 同一「事件+账号」去重窗口 |
| `on_risk` / `on_quota` / `on_disable` | `true` | 风控拒绝 / 额度与限流 / 账号停用 告警开关 |

随机签到状态：`GET /checkin/plan` 返回今日计划摘要（日期、窗口、有效间隔、是否压缩、各账号脱敏 uid 与时刻、完成状态、顺延账号）。失败条目保持 pending 并按 10 分钟退避重试。

---

## 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `8791` | 监听地址与端口 |
| `API_KEY` / `TRAE_API_KEY` | 空 | `/v1/*` 的 Bearer Key（也可在面板/`--api-key` 设置；`--lan` 未设时自动生成随机 Key） |
| `TRAE_PANEL_PASSWORD` | 空 | 启动时对齐面板口令（与 `--panel-password` 同义，已一致则不重写哈希）；不设时默认 `admin` 或沿用 `settings.json` |
| `ACCOUNTS_DIR` | `./accounts` | 账号凭证与 `settings.json` 目录（`--accounts-dir` 同义） |
| `TRAE_PROXY_USAGE_DIR` | `./usage` | 用量流水、任务状态、签到计划目录（`--usage-dir` 同义） |
| `TRAE_MAX_PAYLOAD_BYTES` | 50 MiB | JSON 请求体上限（按编码后字节数） |
| `TRAE_MAX_INFLIGHT` | `2` | 单账号并发上限 |
| `TRAE_PROXY` | 空 | 全局出站代理（支持 `http(s)://`、`socks5(h)://`），否则读标准代理环境变量 |
| `TRAE_REFRESH_POLICY` | `rotate` | 刷新策略：`rotate`（ExchangeToken 轮换）或 `readonly`（只读同步桌面端） |
| `TRAE_LOOP_GUARD` | 跟随设置 | `0` 强制关闭流式复读守卫 |
| `TRAE_ALERT_WEBHOOK_URL` / `TRAE_ALERT_WEBHOOK_KIND` | 空 / `json` | 未写 `settings.alerts` 时的告警兜底 |
| `TRAE_SOLO_MAX_IMAGE_BYTES` / `TRAE_SOLO_MAX_TOTAL_IMAGE_BYTES` | 5 MiB / 10 MiB | SOLO 内联图片单图 / 整请求上限 |
| `TRAE_SOLO_CHAT_URL` | 官方地址 | SOLO 通道地址覆盖（私有/测试部署用） |
| `TRAE_CHECKIN_PLAN_FILE` | `<usage>/checkin_plan.json` | 随机签到计划文件路径覆盖 |
| `TRAE_PROXY_PYTHON` | 自动探测 | 启动脚本指定 Python 解释器（需 3.11+） |
| `QODER_CN_TOKEN` / `QODER_CN_UID` / `QODER_CN_MACHINE_ID` / `QODER_DISABLE` | 空 | 可选 Qoder CN 第三上游配置 |
| `TRAE_AGENT_UI_FALLBACK` | 未设 | 仅 `1` 时允许旧 UI 桥回退（需本机 Trae CN CDP 9335） |

数据目录：`settings.json`（面板密码哈希、API Key、增强配置、告警）、`<uid>.json`（账号凭证，0600）、`admin/routing.json`（路由/分层策略）、`config-backup-*.json`（恢复前自动备份）；`usage/` 下为 `usage.jsonl`、`usage-summary.json`、`tasks.json`、`scheduler.json`、`checkin_plan.json`、`model_health.json`。

---

## 测试

```bash
python3 tests/run_all.py          # 全量：新特性 + 基础项目回归 + 面板 JS（有 node 时）
python3 tests/run_all.py -q       # 只打印失败摘要
python3 tests/test_features.py    # 仅本仓新增/吸收特性（26 例）
```

离线性：全部测试使用临时目录、本地假上游 / Mock SOCKS5 / 本地 Webhook 接收器，**不联网、不读真实凭证**。

---

## 目录结构

```
trae2api-hub/
├── trae2api.py            # HTTP 网关：路由、鉴权、流式转发、面板托管、自动续写/守卫/节拍接线
├── trae_client.py         # 双区上游协议层（raw_chat / SOLO / 刷新 / 签到 / 目录 / SOCKS5 opener）
├── trae_accounts.py       # 账号池、冷却熔断、会话亲和、限额护栏、设备代际
├── trae_settings.py       # settings.json 原子读写：密码/API Key/limits/features/alerts/上下文
├── trae_catalog.py        # 双区模型目录解析与快照
├── trae_routing.py        # 路由规则 / 账号分组 / 分层权重策略
├── trae_oauth.py          # 浏览器 OAuth（PKCE + 设备密钥）
├── trae_anthropic.py      # Anthropic Messages ⇄ OpenAI 翻译层
├── trae_agents.py         # 客户端接入配置（Claude Code / Codex / OpenCode / DSH 等）
├── trae_tasks.py          # 签到 / Token 保活 / 用量刷新 / 目录 / 模型探测 / 到期提醒
├── trae_scheduler.py      # 维护任务调度器（随机签到开启时让位给按账号计划）
├── trae_checkin_plan.py   # 随机签到排程（每账号随机时刻、最小间隔、落盘、退避补签）
├── trae_qoder.py          # 可选 Qoder CN 第三上游
├── trae_socks5.py         # 纯标准库 SOCKS5 / SOCKS5H 隧道（RFC 1928/1929）
├── trae_loopguard.py      # 思考/正文复读守卫
├── trae_continue.py       # 非流式自动续写判定/合并（纯函数）
├── trae_automodel.py      # model=auto 请求形态分类与路由
├── trae_alerts.py         # Webhook 告警（json / feishu / wecom，去重、异步）
├── trae_live.py           # 60 秒环形桶实时指标（RPM/TPM/并发/失败）
├── trae_pacing.py         # 账号级出站节拍（最小间隔 + 抖动）
├── trae_fingerprint.py    # 稳定设备指纹派生（支持按账号设备代际）
├── trae_stats.py / trae_pricing.py / trae_probe.py / trae_activity.py / trae_admin.py / trae_cache.py / trae_account_types.py
├── panel.html / panel.css / panel.js / panel-charts.js   # 单页面板（零外链）
├── i18n/ pricing/ trae_catalog_*.json                    # 文案 / 参考价格 / 双区快照
├── tests/                 # 全量离线测试（run_all.py 入口）
├── docs/                  # 企业版边界、OAuth、截图
├── settings.example.json  # 增强配置示例
├── Dockerfile / docker-compose.yml / start-*.sh|.bat / allow-firewall.*
└── .github/workflows/     # 测试 + GHCR 多架构构建
```

---

## 吸收来源

血缘与调研覆盖：

- **基座**：[shuishuipingan/trae2api-hub](https://github.com/shuishuipingan/trae2api-hub)（MIT，v1.11.0）——双区直连协议、账号池、模型目录、SOLO 通道、Qoder 通道、OAuth、Anthropic/Responses 适配、面板与基础测试套件。
- **工程模式**：[raccoon2api-hub](https://github.com/justin0406/raccoon2api-hub)、[workbuddy2api-hub](https://github.com/justin0406/workbuddy2api-hub)（及 niyouqianma/workbuddy2api-hub 的 Python 血脉）——零依赖标准库、单页零外链面板、原子配置层、非 root 容器、假上游测试装置、`wb_socks5`、Webhook 告警、`_LiveUsage`、收编上游 fork 的「取长补短」表格化记录方式。
- **同类 trae2api 项目**：

| 做法 | 来源 | 本仓落点 |
|---|---|---|
| 非流式自动续写（仅思考 / 截断 / `finish_reason=length` 自动追加续写，短回答相似防循环，工具轮次永不续写） | [wangqi233/trae2api](https://github.com/wangqi233/trae2api) `src/auto-continue.js` | `trae_continue.py` + `auto_continue_aggregate`（Chat / Responses / Anthropic 聚合路径 + SOLO 缓冲路径）；`X-Trae-Auto-Model` 之外的续写轮次写入日志与合并 usage |
| `model=auto` 自动任务路由（简单对话轻量模型，工具/代码/文件/图片/长上下文切复杂模型） | [autumnsentiment/Trae2api-cn](https://github.com/autumnsentiment/Trae2api-cn) | `trae_automodel.py` + Chat/Responses/Anthropic/SOLO 入口接入；面板可改模型名 |
| 思考强度档位 `light/high/extra_high` 按模型声明钳制（基础项目已具备 `supported_efforts` / `normalize_reasoning_effort` 等价能力） | autumnsentiment/Trae2api-cn | 沿用基础实现，未重复造轮子 |
| 分账号出口代理 + 代理故障不回退直连 | [liaohuiwen666/TRAE2API](https://github.com/liaohuiwen666/TRAE2API)、[ProjectEio/trae2api](https://github.com/ProjectEio/trae2api) | 账号级 / 区域兜底 `proxy` 字段 + `trae_socks5` 实际生效（含 SOLO / 签到 / 目录 / 刷新 / Webhook；原基础版对 socks5 仅做了 URL 校验） |
| 轻量聊天节奏控制（同账号串行 + ~400ms + 抖动） | liaohuiwen666/TRAE2API v1.3.0 | `trae_pacing.py` + `open_upstream` 发起前预约；默认关闭，面板建议值 400/120 |
| 随机签到排程（窗口内随机时刻、最小间隔、装不下压缩告警、当日计划落盘、新账号顺延次日、失败保持 pending） | liaohuiwen666/TRAE2API v1.1.0 / v1.2.0 | `trae_checkin_plan.py` + `CheckinPlanWorker`；开启后调度器自动跳过批量签到避免重复；`/checkin/plan` 状态 |
| 账号隔离设备身份；9074 风控只推进受影响账号设备代际 | liaohuiwen666/TRAE2API v1.3.0 | `trae_fingerprint` 代际化 + `rotate_device_generation` + 签到链路捕获 9074 并冷却 30 分钟；OAuth 显式设备标识不覆盖 |
| Webhook 告警（风控 / 额度 / 停用，json / 飞书 / 企微，按事件+账号去重，异步） | raccoon2api-hub / workbuddy2api-hub | `trae_alerts.py` + `send_alert` 钩子（`_note_provider_risk` / `_note_provider_terminal` / 会话失效停用 / 4008 配额）+`/alerts/test`+ 面板配置 |
| 流式复读守卫（保守双判据，宁可漏报不可误杀） | xhx2api / rsfree → raccoon2api-hub | `trae_loopguard.py` + `iter_inner_sse`（raw 与 SOLO 双通道，思考/正文各一实例）+ `trae_solo_chat` 缓冲路径 |
| 进程内 60 秒 RPM/TPM/并发指标 | raccoon2api-hub（← niyou v2.6.0） | `trae_live.py` + `record_usage/record_error` + `do_POST` 并发计数 + `GET /usage/live` |
| 非 root 容器 / 资源自检 / 全量离线测试入口 | raccoon2api-hub / workbuddy2api-hub | `Dockerfile`（python:3.11-slim、UID 10001、构建期资源自检）+ `tests/run_all.py` |

明确**没有**照搬的：

- **第三方 TLS 指纹库（`curl_cffi`）**：坚持零 pip 依赖；设备身份用稳定派生 + 按账号代际推进，不引入额外运行时。
- **AES-256-GCM 私有 agent 协议（ProjectEio）**：依赖逆向客户端 DLL 的加密模板，协议随客户端升级易碎；基础项目的 `llm_raw_chat` + SOLO `llm_utils_chat` + Anthropic 翻译层已覆盖同等用途，未引入该通道。
- **Remote / Work 四端点切换（autumnsentiment）**：基础项目未对该链路做真实账号端到端验证，为避免提供不可用/误路由的端点没有搬入；显式模型仍按目录解析走 raw 或 SOLO。
- **把自动续写强加到流式响应**：流式帧已逐帧发给客户端，无法无损重拼；只在非流式聚合路径启用，并在文档写明边界。
- **把 `auto` 等占位模型写死成混元/固定答案**：`auto_model` 两个模型名可在面板修改；未配置或关闭时保持模型原样。
- **猜验证码、绕过风控、伪造成功**：9074 只做单账号设备代际推进与冷却；额度/权限错误如实映射 HTTP 状态，不冷却账号来伪装可重试。

---

## 数据与安全

- `accounts/` 内含 token、refresh token、面板密码哈希、API Key、Webhook 地址；`usage/` 含请求流水与签到计划。**绝不要提交到 Git**（`.gitignore` / `.dockerignore` 已排除）。
- 配置导出文件包含明文密钥，请妥善保管；恢复前自动写 `accounts/config-backup-<时间>.json`。
- 生产建议：修改默认面板密码、强制 API Key、仅监听内网/回环或置于反向代理后；不要在公网开放面板。
- 日志与接口不回显完整 token；账号视图只展示脱敏 uid 与代理地址；用量行只记 API Key 标识而非明文。

## 许可

MIT，见 [LICENSE](LICENSE)。基础项目 [shuishuipingan/trae2api-hub](https://github.com/shuishuipingan/trae2api-hub) 与所吸收思路来源均为 MIT / 公开仓库；Trae 是其所属公司的商标。
