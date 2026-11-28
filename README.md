# zero-distance · 资讯零距离

> 给「有消息才下单」的交易员做的实时资讯监控：推特、交易所公告、新闻汇成一条信息流，重要消息由一组 AI agent 自动研究、核查，**拿不准的时候停下来问人**。

![AI 研究员：多 agent 流水线 + 人工审批](docs/screenshots/research.png)

这个项目想回答一个交互设计问题：**当 AI agent 替你做多步任务时，人怎么看懂它在干什么、在什么时候介入、出错了怎么办？**
所以它的重点不只是「能跑」，而是把 agent 的每一步、每次重试、每个失败都摊开在界面上，并且只在真正需要判断的地方打扰人。

不需要任何 API key，一条命令就能看到完整演示（见[快速开始](#快速开始)）。

## 功能

**资讯流**（网页，手机电脑都能用）

- 推特（X 官方 API）、Binance / OKX / Bybit 公告、加密新闻和宏观 RSS 汇成一条时间线，通过 SSE 实时推送，不用刷新
- 往下翻看时不会被新消息顶走，顶部提示「↑ N 条新消息」
- 按类型筛选、全文搜索历史；交易所公告自动标「上币 / 下架 / 合约」
- 关键词提醒：命中高亮 + 声音；每个数据源的健康状态一目了然，出错的标红并写明原因

**AI 研究员**（多 agent 流水线）

- 重要消息自动启动研究：**搜集员 → 核查员 → 分析师 → 主笔 → 审批闸门 → 推送员**，每一步的输入、推理和耗时都在时间线上
- **人工审批**：证据冲突、置信度不足或 P0 优先级时暂停，给出具体选项（仅存档 / 稍后重新核查 / 仍然推送），可以改简报，确认后 5 秒内可撤销；超时按安全默认「不推送」
- **可见的失败**：限流、超时自动重试并显示每次重试；不可重试的错误（如认证失败）告诉你原因和下一步（重试这一步 / 跳过 / 取消），已完成的步骤不重跑
- 有 `ANTHROPIC_API_KEY` 时用 Claude；没有时自动进入**模拟回放模式**，不花钱也能完整演示

**Telegram 推送**（可选）：Bot 1 原文快推；Bot 2 推 AI 打分后的高分消息（默认关闭）

| 资讯流 | 失败与恢复 |
|---|---|
| ![资讯流](docs/screenshots/feed.png) | ![核查员失败，给出重试 / 跳过 / 取消](docs/screenshots/research-failure.png) |

> 截图来自演示模式，所有币种、项目、消息都是虚构的。

设计说明（信息架构、状态机、异常流程、交互取舍、迭代记录）见 [docs/ai-researcher-design.md](docs/ai-researcher-design.md)。

## 架构

```
推特 (X API) ──────┐                ┌─► 资讯页面（SSE 实时推送）
交易所公告 ────────┼─► 去重 / 存库 ─┼─► Bot 1 消息快推（Telegram，原文）
新闻 RSS ──────────┘   (SQLite)     ├─► AI 研究员：搜集 → 核查 → 分析 → 撰写 → 审批 → 推送
                                    └─► AI 打分 ─► ≥ 阈值 ─► Bot 2（默认关闭）
```

- **后端**：Python 3.12 + asyncio，`httpx` 拉数据、`aiohttp` 提供网页和 SSE、SQLite（WAL）做去重和历史。每个数据源独立轮询，出错自动退避重试；推送路径永远不等 AI。
- **AI 研究员**：`monitor/research/` 里是一个小型任务引擎，每个任务是一个状态机，每一步可重试、可跳过、可暂停等人。Claude 和模拟回放共用同一套接口，所以演示走的是真实代码路径。
- **前端**：React + TypeScript + Vite（`web/`），构建产物放在 `monitor/static/`，只跑后端不需要 Node。

```
monitor/
  __main__.py       入口：启动数据源、分发流水线、网页、研究引擎
  sources/          x_api.py / twitter.py / rss.py / exchanges.py，各自轮询
  research/         engine.py（状态机 + 重试 + 审批）/ agents.py / demo.py（演示场景）
  analyzer.py       AI 打分的提示词与结构化输出
  store.py          SQLite 去重 + 历史 + 研究任务
  web.py            HTTP 接口 + SSE + 密码保护
  notifier.py       Telegram 推送格式
  static/           前端构建产物（由 web/ 生成，不要手改）
web/src/            前端源码：资讯流（components/）、AI 研究员（research/）、hooks
config.yaml         账号、新闻源、阈值、研究员设置
```

## 快速开始

需要 [uv](https://docs.astral.sh/uv/)（Python 包管理器）。

**零配置演示**（不连真实数据源，不需要任何 key，使用单独的 `data/demo.db`）：

```bash
uv sync
uv run python -m monitor --demo
# 打开 http://localhost:8080/#/research
```

启动后会自动播放四个场景：上币公告（等你确认）、宏观数据（被限流后自动恢复）、被盗传闻（证据冲突，你选择重新核查）、核查故障（认证失败，你选择重试或跳过）。右上角「▶ 演示」可以重放。

**接真实数据：**

```bash
cp .env.example .env   # 填 X_BEARER_TOKEN 等，见下方「配置」
uv run python -m monitor
# 8080 被占用时：WEB_PORT=8765 uv run python -m monitor
```

## 配置

密钥放 `.env`（已被 `.gitignore` 忽略，不会提交），其余设置放 `config.yaml`。

| 环境变量 | 用途 | 必填 |
|---|---|---|
| `WEB_PASSWORD` | 网页访问密码（浏览器弹窗，用户名随意） | 部署到服务器时必填 |
| `X_BEARER_TOKEN` | X 官方 API；也可填 `X_API_KEY` + `X_API_SECRET` | 要看推特时 |
| `ANTHROPIC_API_KEY` | AI 研究员 / AI 打分用 Claude；不填则用模拟回放 | 否 |
| `TELEGRAM_RAW_BOT_TOKEN` / `_CHAT_ID` | Bot 1 消息快推 | 否 |
| `TELEGRAM_AI_BOT_TOKEN` / `_CHAT_ID` | Bot 2 AI 分析 | 否 |
| `CLAUDE_MODEL` / `RESEARCH_MODE` | 覆盖模型、研究模式（auto / claude / mock） | 否 |

完整说明见 [.env.example](.env.example)。

`config.yaml` 里可以调：监控的推特账号和搜索词、RSS 源、轮询间隔、AI 研究员的自动触发条件（类型、关键词、每小时上限）、审批规则（置信度阈值、哪些优先级必须人工确认、超时时间、撤销窗口）。

数据源默认值：

| 类型 | 来源 | 频率 |
|---|---|---|
| 推特 | `config.yaml` 里的账号列表（交易所官方、快讯号、链上/安全号等） | 30 秒 |
| 交易所 | Binance 新币上线 + 下架、OKX、Bybit 公告 | 15 秒 |
| 加密新闻 | CoinDesk、Cointelegraph、The Block、Decrypt、PANews | 60 秒 |
| 宏观/监管 | 美联储、SEC 新闻稿 | 120 秒 |

## 前端开发

```bash
cd web
npm install
npm run dev        # http://localhost:5173 ，/api 自动转发到 8080 的后端
npm run build      # 产物写进 ../monitor/static
```

后端不在 8080 时：`MONITOR_BACKEND=http://localhost:8765 npm run dev`。

## 部署到云服务器（Docker）

**服务器选址：新加坡 / 东京 / 香港。** 不要用中国大陆（推特、Telegram、Claude 都访问不了），也尽量避开美国（Bybit 接口拒绝美国 IP，OKX 在美国只返回美区公告）。1 核 1G 的 VPS 就够。

### 1. 准备 key

1. **Claude**（AI 分析暂时关闭，可以先不弄）：https://console.anthropic.com/ → API Keys
2. **X API**：https://console.x.com 建一个 App，拿 **Bearer Token**，填到 `.env` 的 `X_BEARER_TOKEN`。
   也可以填 `X_API_KEY` + `X_API_SECRET`（App 的 API Key 和 Secret），程序启动时会自动换成 Bearer Token。
   用的是最近搜索接口（`GET /2/tweets/search/recent`），App 所在套餐要包含它。
   旧的 twitterapi.io 仍然支持：没填 X 的 key、只填了 `TWITTERAPI_IO_KEY` 时会用它。
3. **Telegram 机器人**（可选；不需要 Telegram 推送就跳过，只看网页）：
   - 找 [@BotFather](https://t.me/BotFather) 发两次 `/newbot`，建两个机器人（比如「快推」和「AI」），拿到两个 token
   - 给两个机器人各随便发一条消息
   - 浏览器打开 `https://api.telegram.org/bot<TOKEN>/getUpdates`，找到 `"chat":{"id":123456789` 这个数字就是 chat id。私聊的话两个 bot 的 chat id 都是你自己的用户 id
   - 想推到群里：把机器人拉进群，在群里发条消息，再看 getUpdates（群 id 是负数）。群里 Telegram 限制每分钟 20 条，消息多时会自动合并发送

### 2. 在服务器上运行

```bash
# 装 docker（Ubuntu/Debian）
curl -fsSL https://get.docker.com | sh

# 把这个项目目录传到服务器，例如
scp -r zero-distance root@你的服务器IP:/opt/

ssh root@你的服务器IP
cd /opt/zero-distance
cp .env.example .env
nano .env          # 必填：WEB_PASSWORD、X_BEARER_TOKEN；可选：Telegram

# 先测一下两个 bot 能不能收到
docker compose run --rm monitor uv run --no-sync python -m monitor --test-telegram

# 正式启动（后台运行，开机/崩溃自动重启）
docker compose up -d --build
docker compose logs -f     # 看实时日志，Ctrl+C 退出查看（不会停止程序）
```

然后浏览器打开 `http://服务器IP:8080`。记得在云服务器的防火墙 / 安全组里放行 8080 端口。

第一次启动会把各个源现有的消息存进历史（页面上能看到），但不会推送到 Telegram；之后出现的新消息才会实时推送。

### 日常操作

```bash
docker compose restart          # 改了 config.yaml 后重启生效
docker compose up -d --build    # 改了代码后重新构建
docker compose logs -f --tail 100
docker compose down             # 停止
```

日志里每条分析都会打印一行 `[分数/10] 来源 | 标题`，可以用来观察打分是否合理、调整阈值。

## 成本估算（粗略，取决于消息量）

| 项目 | 默认配置下大约 | 怎么调 |
|---|---|---|
| X API | 按读取的推文量计费，以 developer console 的实际账单为准（默认 2 组账号 × 每 30 秒一次） | 调大 `twitter.interval_seconds` 或 `group_size` |
| Claude（AI 分析关闭时为 $0） | 开启后 Opus 5.5 约 $100–200/月（每天约 700 条消息） | `.env` 里设 `CLAUDE_MODEL` |
| Claude Sonnet 5.5 | 约为 Opus 的一半 | `CLAUDE_MODEL=claude-sonnet-5-5` |
| Claude Haiku 5.5 | 约 $5/月 | `CLAUDE_MODEL=claude-haiku-5-5` |
| VPS | $5–10/月 | |

建议先用 Opus 跑几天看打分质量，在 Anthropic Console 里看实际花费，再决定要不要换便宜的模型。其他省钱办法：`ignore_keywords` 过滤垃圾内容、`max_item_age_minutes` 调小、删掉噪音多的账号或新闻源。

## 调参

- `raw_feed.kinds`：Bot 1 推哪些类型。新闻每天几百条，嫌吵可以只留 `[tweet, exchange]`。
- 推得快不快主要看轮询间隔：推特 `twitter.interval_seconds`（默认 30 秒，调到 15 秒成本翻倍）、交易所 `exchanges.interval_seconds`（默认 15 秒，免费）。
- `analysis.alert_min_score`：默认 6。推送太多就调到 7，怕漏就调到 5。
- `analysis.effort`：`low` 最快（几秒出结果）；`medium` 分析更深但更慢更贵。
- `twitter.searches`：用 X API v2 搜索语法加关键词监控，例如 `'"will list" (binance OR upbit) -is:reply'`。单条查询最长 512 个字符，账号分组时会自动拆开。
- `twitter.exclude_replies`：默认不看回复。CZ、马斯克有时在回复里放消息，想要可以改成 `false`（量会变大）。

## 已知限制

- 推特是轮询（30 秒内延迟）。要秒级可以换 X API 的 filtered stream，需要套餐支持。
- 律动 BlockBeats、金色财经、Upbit 公告的接口在部分网络环境连不上，没有默认加入。
- AI 只做信息整理和分析，不替你下单，也不构成投资建议。

## 加 HTTPS（可选）

用 HTTP 访问时，密码在网络上是明文传输，而且浏览器不允许桌面通知。有域名的话，最简单是用 Caddy 自动申请证书：

```bash
apt install -y caddy
echo 'news.你的域名.com {
  reverse_proxy localhost:8080
}' > /etc/caddy/Caddyfile
systemctl restart caddy
```

域名的 A 记录指向服务器 IP，放行 80/443 端口，然后用 `https://news.你的域名.com` 访问。

## License

[MIT](LICENSE)
