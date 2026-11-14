# monitor-x

推特 + 新闻 + 交易所公告实时监控，三种看法：

- **资讯页面**（网页）：所有消息按时间实时滚动，可以按类型筛选、搜索，关键词命中会高亮 + 声音提醒。手机电脑都能看。
- **Bot 1【消息快推】**（Telegram，可选）：新消息一到就原样推给你。
- **Bot 2【AI 分析】**（Telegram，**默认关闭**）：Grok 给每条消息打「交易价值分」，页面上补一枚徽章，只把高分、去重后的推到 Telegram。也可以改回 Claude。

适合「有消息才下单」的事件驱动交易。

```
推特 (twitterapi.io) ─┐              ┌─► 资讯页面（实时推送到浏览器）
新闻 RSS ─────────────┼─► 去重/存库 ─┼─► Bot 1 消息快推（Telegram，立刻，原文）
交易所上币/下架公告 ──┘              └─► Grok 打分 ─► 页面徽章 + ≥阈值 ─► Bot 2（默认关闭）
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

## 数据源

| 类型 | 来源 | 频率 | 费用 |
|---|---|---|---|
| 推特 | `config.yaml` 里的账号列表（默认 23 个：交易所官方、CZ、马斯克、特朗普、快讯号、链上/安全号） | 30 秒 | twitterapi.io 按量 |
| 交易所 | Binance 新币上线 + 下架、OKX、Bybit 公告 | 15 秒 | 免费 |
| 加密新闻 | CoinDesk、Cointelegraph、The Block、Decrypt、PANews（中文） | 60 秒 | 免费 |
| 宏观/监管 | 美联储新闻稿、SEC 新闻稿 | 120 秒 | 免费 |

账号、关键词搜索、RSS 都在 `config.yaml` 里增删，账号后面的 `note` 会告诉 AI 这个号的分量。

## AI 分析（默认关闭，用 Grok）

默认提供方是 xAI 的 Grok。Claude 的实现还在：把 `analysis.provider` 改成 `claude` 并填写 `ANTHROPIC_API_KEY` 就能切回去。

AI 不挡消息快推。新消息先入库、先上资讯页面、先推 Bot 1，打分在后面异步进行。同一张卡片会在几秒后补上分数徽章；分数 ≥ `alert_min_score` 且不是重复事件的，再推到 Bot 2。

每条消息给出：分数 0-10、利多/利空、类别（上币/黑客/监管/宏观…）、影响的币种、时效（分钟/小时/天）、一句话标题、影响逻辑、风险点（是否传闻、是否已 price in）。它还会对照最近 6 小时已推送的事件判断「是不是同一件事」，避免 5 家媒体报同一条新闻时刷屏。

### 怎么拿 xAI 的 key

1. 打开 https://console.x.ai ，创建一个 API key。
2. **Grok 的网页订阅（SuperGrok / X Premium）不包含 API 额度**，要在 console.x.ai 里另外充值，API 才会通。
3. 把 key 写进 `.env` 的 `XAI_API_KEY`。不要写进 `config.yaml`，也不要提交 `.env`。
4. `config.yaml` 里把 `analysis.enabled` 改成 `true`，然后重启。

没填 key 时只打一条警告，资讯页面和 Bot 1 照常运行。启动日志和 Bot 2 的上线消息会写明提供方和模型名。

### 用的哪个模型

默认 `grok-4.20-0309-non-reasoning`（2026-11-14 查的 [模型与价格](https://docs.x.ai/developers/models)）。

公开文本模型里，它和 `grok-4.3` 同为最低档：提示词不到 20 万 token 时，输入 **$1.25** / 百万 token，缓存输入 **$0.20**，输出 **$2.50**。超过 20 万 token 后整次请求按两倍计；我们一批只有几条消息，用不到这个档。它是非推理型号，官方说明强调速度，并且支持[结构化输出](https://docs.x.ai/developers/model-capabilities/text/structured-outputs)（`response_format.type = json_schema`）。当前模型若拒绝这种格式，程序会自动改用 JSON object 再请求一次。

没选 `grok-build-0.1`（略便宜，但是编程模型），也没选 `grok-4.7`（更强，输入 $2、输出 $6，而且默认会推理，更慢也更贵）。

想换型号：`.env` 里设 `XAI_MODEL`（优先于配置文件），或者把 `analysis.model` 写成模型名。留空就用上面的默认值。Claude 用 `CLAUDE_MODEL`，例如 `claude-haiku-5-5`。

### 大概费用

按默认批处理（大约 2 秒攒一批，每批最多 12 条），每天几百条消息时，花费大约是 **每天 $1 上下、每月 $20–40**。这是按短上下文单价做的粗算，实际以 console.x.ai 的账单为准。

`analysis.max_calls_per_hour` 默认 120。超过就跳过这一批（只打日志，每 10 分钟最多警告一次），避免配置错误时把额度打光。想少花钱还可以把 `analysis.kinds` 里的 `news` 去掉，新闻多半是二手转述。

切回 Claude 时，按以前的粗算（每天约 700 条）：Opus 5.5 大约每月 $100–200，Sonnet 5.5 大约一半，Haiku 5.5 大约 $5。

### 页面上怎么看

- 分数徽章：8 分及以上红色，6–7 分橙色，5 分及以下灰色。旁边是方向（利多绿、利空红、中性或不确定灰）、一句话标题和币种。
- 点「分析与风险」看分析正文和风险点。同一事件会标「重复」，整张卡片变淡。
- 筛选栏可以「只看 AI ≥ 6/7/8 分」。没分析过的和分数不够的会隐藏。选择记在这台设备的浏览器里。
- 🔔 提醒里可以打开「AI ≥ 8 分时响铃」。
- 刷新之后，已经分析过的条目仍然带徽章（存在 SQLite 里，不是只靠当时的推送）。

AI 只做信息分析，不替你下单，也不构成投资建议。

不需要真 key 时，可以看徽章长什么样：

```bash
uv run python scripts/fake_ai_demo.py
# 打开 http://127.0.0.1:8765
# 新消息先出现，大约 1–3 秒后同一张卡片上出现分数徽章。Ctrl+C 停止。
```

## 部署到云服务器

**服务器选址：新加坡 / 东京 / 香港。** 不要用中国大陆（推特、Telegram、Claude 都访问不了），也尽量避开美国（Bybit 接口拒绝美国 IP，OKX 在美国只返回美区公告）。1 核 1G 的 VPS 就够。

### 1. 准备 key

1. **xAI**（AI 分析默认关闭，可以先不弄）：https://console.x.ai → API Keys，并单独充值。网页订阅不含 API 额度。要改回 Claude 再去 https://console.anthropic.com/ 拿 `ANTHROPIC_API_KEY`。
2. **twitterapi.io**：https://twitterapi.io 注册 → dashboard 拿 API key，充值（新号送约 $1 试用）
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
nano .env          # 必填：WEB_PASSWORD、TWITTERAPI_IO_KEY；可选：Telegram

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
uv run pytest          # 不需要 API key
```

## 成本估算（粗略，取决于消息量）

| 项目 | 默认配置下大约 | 怎么调 |
|---|---|---|
| twitterapi.io | 约 $27/月（2 组账号 × 每 30 秒一次；每次请求最少 $0.00015，推文 $0.15/千条） | 调大 `twitter.interval_seconds` 或 `group_size` |
| Grok（AI 分析关闭时为 $0） | 开启后大约 $20–40/月（默认 `grok-4.20-0309-non-reasoning`，每天几百条、有批处理） | `analysis.kinds` 去掉 `news`，或调低 `max_calls_per_hour` |
| Claude（可选，`provider: claude`） | Opus 5.5 约 $100–200/月；Haiku 5.5 约 $5/月 | `CLAUDE_MODEL` |
| VPS | $5–10/月 | |

建议先用默认的 Grok 跑几天，在 xAI Console 里看实际花费，再决定要不要换型号。其他省钱办法：`ignore_keywords` 过滤垃圾内容、`max_item_age_minutes` 调小、删掉噪音多的账号或新闻源。

## 调参

- `raw_feed.kinds`：Bot 1 推哪些类型。新闻每天几百条，嫌吵可以只留 `[tweet, exchange]`。
- 推得快不快主要看轮询间隔：推特 `twitter.interval_seconds`（默认 30 秒，调到 15 秒成本翻倍）、交易所 `exchanges.interval_seconds`（默认 15 秒，免费）。
- `analysis.alert_min_score`：默认 6。推送太多就调到 7，怕漏就调到 5。页面上「只看 AI ≥ N 分」是另一套，只影响你这台浏览器。
- `analysis.provider`：`xai`（默认）或 `claude`。
- `analysis.kinds`：哪些类型送去打分。新闻太多就写成 `[tweet, exchange]`。
- `analysis.max_calls_per_hour`：默认 120。超出的批次直接跳过。
- `analysis.effort`：只对 Claude 生效。`low` 最快；`medium` 分析更深但更慢更贵。
- `twitter.searches`：用 twitterapi.io 高级搜索语法加关键词监控，例如 `'"will list" (binance OR upbit) min_faves:50'`。
- `twitter.exclude_replies`：默认不看回复。CZ、马斯克有时在回复里放消息，想要可以改成 `false`（量会变大）。

## 目录结构

```
monitor/
  __main__.py       入口：启动所有数据源 + 分析流水线
  sources/          twitter.py / rss.py / exchanges.py，每个源独立轮询，出错自动退避重试
  analysis_common.py  Claude / Grok 共用的评分规则和 JSON 结构
  analyzer.py       Claude 分析器（provider: claude）
  analyzer_xai.py   xAI / Grok 分析器（默认）
  market.py         OKX 现货价格快照
  notifier.py       Telegram 推送格式
  store.py          SQLite 去重 + 消息历史 + 分析记录
  web.py            资讯页面后端（历史接口 + 实时推送 + 密码）
  static/index.html 资讯页面
config.yaml         账号、新闻源、阈值
```

## 已知限制 / 后续可以加的

- 推特是轮询（默认 30 秒延迟以内）。要秒级可以换 twitterapi.io 的 WebSocket 推送（Twitter Stream），需另外开通。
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
