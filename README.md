# monitor-x

推特 + 新闻 + 交易所公告实时监控，三种看法：

- **资讯页面**（网页）：所有消息按时间实时滚动，可以按类型筛选、搜索，关键词命中会高亮 + 声音提醒。手机电脑都能看。
- **Bot 1【消息快推】**（Telegram，可选）：新消息一到就原样推给你。
- **Bot 2【AI 分析】**（Telegram，**暂时关闭**）：Claude 给每条消息打「交易价值分」，只推高分、去重后的。

适合「有消息才下单」的事件驱动交易。

```
推特 (X 官方 API) ────┐              ┌─► 资讯页面（实时推送到浏览器）
新闻 RSS ─────────────┼─► 去重/存库 ─┼─► Bot 1 消息快推（Telegram，立刻，原文）
交易所上币/下架公告 ──┘              └─► Claude 打分 ─► ≥阈值 ─► Bot 2 AI 分析（暂时关闭）
```

## 资讯页面

浏览器打开 `http://服务器IP:8080`，输入 `.env` 里的 `WEB_PASSWORD`（用户名随便填）。

- 新消息自动出现在最上面，不用刷新；正在往下看时不会把内容顶走，顶部会提示「↑ N 条新消息」
- 顶部标签切换 全部 / 推特 / 交易所 / 新闻，数字是今天的条数
- 搜索框：搜币种、关键词、账号，会查历史（默认保留 14 天）
- 交易所公告自动标「上币 / 下架 / 合约」
- 🔔 提醒：填关键词（如 `binance will list, upbit, hack, SOL`），命中的消息黄色高亮 + 响一声；交易所公告也可以响。设置存在你这台设备的浏览器里
- 📡 数据源：每个源最后更新时间，出错的会标红并显示原因
- 页面开着在后台标签时，标题会显示未读数 `(3) 资讯流`

桌面通知（系统弹窗）需要 HTTPS，见文末「加 HTTPS」。声音提醒不需要。

Bot 1 的消息长这样：

```
🐦 @cz_binance · 6秒前 · 原文
推文内容……
```

Bot 2 的消息长这样：

```
🚨 [9/10] 🟢 利多 · 上币 · 即时(分钟级)
Binance 宣布上线 XXX 现货交易
💰 XXX $0.0123 (+4.2% 24h)
📊 币安现货上币通常带来短时大幅拉升……
⚠️ 已在 Bybit 上线，部分预期可能已 price in
📡 Binance 新币上线 · 8秒前
「原文片段」
查看原文
```

## AI 研究员（新）

重要消息出现时，自动启动一个多步研究任务：**搜集员 → 核查员 → 分析师 → 主笔 → 审批闸门 → 推送员**。
网页上点「AI 研究员」标签页，可以实时看到每个 agent 在做什么、为什么失败、什么时候需要你确认。

- 交易所公告、命中关键词（hack、will list、ETF……）的消息会自动研究；资讯流里任意一条也可以点「🔬 研究」
- 证据不足、或者优先级 P0 的推送，会停下来等你确认（可以改简报，确认后 5 秒内可撤销）；10 分钟没人管就按「不推送」处理
- 限流、超时会自动重试，每次重试都显示在时间线上；不可重试的失败会告诉你原因和可以做什么（重试 / 跳过 / 取消）
- 有 `ANTHROPIC_API_KEY` 时用 Claude（默认 claude-opus-5-5）；没有时自动用**模拟回放模式**，不花钱也能完整演示

**不需要任何 key 的演示：**

```bash
uv run python -m monitor --demo     # 打开 http://localhost:8080/#/research
```

演示模式不连真实数据源、使用单独的数据库（data/demo.db），启动后自动播放四个场景：上币公告（等你确认）、宏观数据（被限流后自动恢复）、
被盗传闻（证据冲突 → 你选重新核查）、核查故障（认证失败 → 你选重试或跳过）。右上角「▶ 演示」可以随时再跑一遍。

设置在 `config.yaml` 的 `research:` 段；设计说明（信息架构、状态机、异常流程、交互取舍、迭代记录）见 [docs/ai-researcher-design.md](docs/ai-researcher-design.md)。

## 数据源

| 类型 | 来源 | 频率 | 费用 |
|---|---|---|---|
| 推特 | `config.yaml` 里的账号列表（默认 23 个：交易所官方、CZ、马斯克、特朗普、快讯号、链上/安全号） | 30 秒 | X API 按量 |
| 交易所 | Binance 新币上线 + 下架、OKX、Bybit 公告 | 15 秒 | 免费 |
| 加密新闻 | CoinDesk、Cointelegraph、The Block、Decrypt、PANews（中文） | 60 秒 | 免费 |
| 宏观/监管 | 美联储新闻稿、SEC 新闻稿 | 120 秒 | 免费 |

账号、关键词搜索、RSS 都在 `config.yaml` 里增删，账号后面的 `note` 会告诉 AI 这个号的分量。

## AI 分析做什么（暂时关闭）

开启方法：`config.yaml` 里 `analysis.enabled: true`，`.env` 填 `ANTHROPIC_API_KEY`，然后重启。

每条消息输出：分数 0-10、利多/利空、类别（上币/黑客/监管/宏观…）、影响的币种、时效（分钟/小时/天）、一句话标题、影响逻辑、风险点（是否传闻、是否已 price in）。
它还会对照最近 6 小时已推送的事件判断「是不是同一件事」，避免 5 家媒体报同一条新闻时刷屏。

AI 只做信息分析，不替你下单，也不构成投资建议。

## 部署到云服务器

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
scp -r monitor-x root@你的服务器IP:/opt/

ssh root@你的服务器IP
cd /opt/monitor-x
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

## 本地运行（可选）

```bash
uv sync
cp .env.example .env   # 填 key；不填 Telegram 就只有网页
uv run python -m monitor
# 打开 http://localhost:8080 （8080 被占用就用 WEB_PORT=8765 uv run python -m monitor）
```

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

## 目录结构

```
monitor/
  __main__.py       入口：启动所有数据源 + 分析流水线
  sources/          twitter.py / rss.py / exchanges.py，每个源独立轮询，出错自动退避重试
  analyzer.py       Claude 提示词 + 结构化 JSON 输出
  market.py         OKX 现货价格快照
  notifier.py       Telegram 推送格式
  store.py          SQLite 去重 + 消息历史 + 分析记录
  web.py            资讯页面后端（历史接口 + 实时推送 + 密码）
  static/           资讯页面的构建产物（由 web/ 生成，不要手改）
web/                资讯页面源码（React + TypeScript + Vite），见 web/README.md
config.yaml         账号、新闻源、阈值
```

## 改资讯页面（前端开发）

页面源码在 `web/`，用 React 写。构建产物已经放在 `monitor/static/` 里，所以**只跑后端不需要装 Node**；改页面时才需要：

```bash
cd web
npm install
npm run dev        # 打开 http://localhost:5173 ，改代码立即生效；/api 自动转发给 8080 的后端
npm run build      # 改完后构建，产物写进 ../monitor/static
```

后端不在 8080 时：`MONITOR_BACKEND=http://localhost:8765 npm run dev`。Docker 部署会在镜像里自动构建前端，不用手动 build。

## 已知限制 / 后续可以加的

- 推特是轮询（默认 30 秒延迟以内）。要秒级可以换 X API 的 filtered stream（`/2/tweets/search/stream`），需要套餐支持。
- 律动 BlockBeats、金色财经快讯、Upbit 公告的接口在测试环境连不上，没有默认加入；在亚洲服务器上可以再试。
- 下一步可以加：Telegram 指令（/mute、调阈值）、每日复盘（推送过的消息之后币价涨跌了多少，用来校准打分）、每日复盘。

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
