# monitor-x 第二期：用 Grok 做 AI 分析（交给 Grok 实现的方案）

> 把这整份文档发给 Grok，并让它能读到整个仓库。它要做的就是本文「任务」里的 4 件事，其他东西不要动。

## 0. 项目现状（Grok 先读这一节）

monitor-x 是一个加密货币消息监控工具，用户是一位**只在有消息时才下单**的交易员。现在已经能跑的部分：

- **数据源**（`monitor/sources/`）：推特（twitterapi.io）、交易所公告（Binance / OKX / Bybit）、RSS 新闻。每个源各自轮询，新条目放进 `inbox` 队列。
- **分发**（`monitor/__main__.py` 的 `Pipeline.dispatch`）：每条新消息依次做三件事：存进 SQLite → 推到网页（SSE）→ 推到 Telegram Bot 1（消息快推）。
- **资讯页面**（`monitor/web.py` + `monitor/static/index.html`）：单文件原生 JS 页面，实时滚动、筛选、搜索、关键词提醒。
- **AI 分析**：`monitor/analyzer.py` 已经有一份用 Claude 写的实现，包括打分规则（`SYSTEM`）、JSON 结构（`SCHEMA`）、批处理（`Pipeline._collect` / `_process`）、Telegram Bot 2（`ai_tg`）和 `analyses` 表。现在是关闭状态（`config.yaml` 里 `analysis.enabled: false`）。

**这一期的目标**：AI 分析改用 **xAI 的 Grok API**，结果既推到 Bot 2，也显示在资讯页面上。

技术栈：Python 3.12、uv、asyncio、httpx、aiohttp、SQLite。运行命令是 `uv run python -m monitor`。

## 1. 硬性约束（不要违反）

1. **消息快推不能被 AI 拖慢**。`dispatch` 里的顺序保持不变：存库 → `web.broadcast` → `raw_tg.push` → 最后才 `ai_queue.put_nowait`。任何地方都不能在推送之前 `await` AI。
2. **不加重依赖**。直接用现有的 `httpx` 调 xAI 的 HTTP 接口，不要引入 openai SDK、langchain 之类。
3. **保留 Claude 实现**。用 `analysis.provider` 在两者之间切换，默认值是 `xai`。
4. **不改现有行为**：去重逻辑、首次启动不推旧消息（warmup / `fresh` 标记）、密码保护、页面现有功能都保持原样。
5. 页面和 Telegram 的文案用中文，代码和注释用英文。
6. 不要提交 `.env`，也不要把任何 key 写进代码或 `config.yaml`。

## 2. 任务

### 任务 1：xAI 分析器

新建 `monitor/analyzer_xai.py`，写一个 `XaiAnalyzer` 类，**接口和现有的 `Analyzer` 完全一致**：

```python
async def analyze(self, items: list[Item], recent_headlines: list[str]) -> list[dict | None]
```

- 接口：`POST https://api.x.ai/v1/chat/completions`，请求头 `Authorization: Bearer $XAI_API_KEY`。这是 OpenAI 兼容格式。
- **直接复用** `analyzer.py` 里的 `SYSTEM`、`SCHEMA`、`CATEGORIES` 等常量和拼 user 消息的逻辑。可以把公共部分抽到 `monitor/analysis_common.py`，两个分析器一起引用，但不要复制粘贴一份。
- 用结构化输出：`response_format = {"type": "json_schema", "json_schema": {"name": "results", "schema": SCHEMA, "strict": true}}`。如果当前模型不支持，就退回 `{"type": "json_object"}`，并在 system 里要求严格按 schema 输出。
- 模型名**不要写死**：优先读环境变量 `XAI_MODEL`，其次读 `config.yaml` 的 `analysis.model`。默认值请查 xAI 文档，选一个**便宜、快、支持结构化输出**的当前型号，并在 README 里写明。
- 后处理和 Claude 版保持一致：分数限制在 0–10，币种代码转大写并去掉开头的 `$`，`index` 越界的结果丢掉，解析失败时返回 `[None] * len(items)`。
- 错误处理：
  - 429 / 5xx：指数退避，最多重试 2 次。
  - 401：打一条清楚的日志「XAI_API_KEY 无效」。
  - 超时设为 30 秒。
- 日志：每批记录条数和 token 用量（取响应里的 `usage`）。

### 任务 2：接进主程序和配置

`monitor/__main__.py`：

- 读取 `analysis.provider`（取值 `xai` 或 `claude`）。
  - `xai` 需要 `XAI_API_KEY`。
  - `claude` 需要 `ANTHROPIC_API_KEY`。
  - 缺 key 时打 warning，不启动 AI 分析，程序其他部分照常运行（现在已有类似逻辑，照着改）。
- 启动日志和 Bot 2 的启动消息里显示 provider 和模型名。

`config.yaml` 的 `analysis` 段新增以下配置：

```yaml
analysis:
  enabled: false          # 用户拿到 xAI key 后自己改成 true
  provider: xai           # xai | claude
  model: ""               # 留空 = 用代码里的默认型号；也可用环境变量 XAI_MODEL 覆盖
  kinds: [tweet, exchange, news]   # 哪些类型送去 AI；想省钱可去掉 news
  max_calls_per_hour: 120          # 超过就跳过分析（只打日志），防止烧钱
```

- `kinds`：在 `dispatch` 里过滤，不在列表里的类型不进 `ai_queue`。
- `max_calls_per_hour`：在 `_process` 调用 AI 之前，用滑动窗口计数，超限就跳过，并每 10 分钟最多打一次 warning。

`.env.example` 新增 `XAI_API_KEY=` 和 `XAI_MODEL=`，并在注释里说明：**Grok 的网页订阅（SuperGrok / X Premium）不包含 API 额度，API 要在 console.x.ai 另外充值**。

### 任务 3：AI 结果显示在资讯页面

后端：

- `Store.query_items` 改成 `LEFT JOIN analyses ON analyses.uid = items.uid`，每条记录多返回一个字段 `ai`：没有分析时是 `null`，有分析时是 `{score, direction, category, headline, analysis, risk, assets, is_duplicate}`，这些都从 `analyses.result` 这个 JSON 里取。
- `WebServer` 新增 `broadcast_analysis(uid, result)`，通过 SSE 发送**带事件名**的消息：

  ```
  event: analysis
  data: {"uid": "...", "ai": {...}}
  ```

  普通条目继续用不带事件名的 `data:` 消息，不要破坏现有的 `onmessage`。
- `Pipeline._process` 每分析完一条就调用 `web.broadcast_analysis`（`web` 为 `None` 时跳过）。

前端（`monitor/static/index.html`）：

- `es.addEventListener('analysis', ...)` 收到结果后，找到 `data-uid` 对应的卡片，原地加上 AI 区块。这需要给卡片加 `data-uid` 属性，`cardHTML` 里加上就行。
- AI 区块的样式：
  - 左边是分数徽章：≥8 红，6–7 橙，≤5 灰。
  - 旁边是方向：利多绿、利空红、中性 / 不确定灰。
  - 再加上 headline 和币种标签。
  - 点开可以看 analysis 和 risk。
  - `is_duplicate` 为 true 时显示「重复」并降低透明度。
- 顶部筛选栏加一个开关「只看 AI ≥ N 分」，N 可以选 6、7、8，选择存进 localStorage。开着时，没分析过的和分数不够的都隐藏。
- 🔔 提醒面板加一个选项「AI ≥ 8 分时响铃」。
- 沿用页面现有的颜色变量，深色和浅色主题都要正常显示，手机宽度（< 560px）不能横向溢出。

### 任务 4：测试（不需要真 key）

新建 `tests/test_xai_analyzer.py`，用 `pytest` + `httpx.MockTransport`（需要的话把 `pytest`、`pytest-asyncio` 加进 dev 依赖）覆盖以下情况：

1. 正常返回：结果按 index 对上号，分数被限制在 0–10，币种转成大写。
2. 返回的 JSON 不合法：返回全 `None`，不抛异常。
3. 先 429 再 200：重试后成功。
4. 401：返回全 `None`，并有清楚的日志。
5. `max_calls_per_hour` 超限时不发请求。

再写一个手动验收脚本 `scripts/fake_ai_demo.py`：起一个本地假 xAI 服务（aiohttp，随机返回分数），把 `XAI_BASE_URL` 指向它（所以分析器的 base URL 要能用环境变量 `XAI_BASE_URL` 覆盖），跑起整个程序，在资讯页面上应该能看到 AI 徽章出现。

## 3. 验收标准

- [ ] `uv run pytest` 全部通过。
- [ ] `analysis.enabled: false` 时，程序行为和现在完全一样。
- [ ] 用假服务跑时：新消息先出现在页面上和 Bot 1 里，1–3 秒后同一张卡片上出现 AI 徽章，≥ 阈值的消息推到 Bot 2。
- [ ] 刷新页面后，已分析过的条目仍然显示 AI 徽章（数据来自数据库）。
- [ ] 把 `provider` 切到 `claude`、并且有 `ANTHROPIC_API_KEY` 时，原来的 Claude 分析仍然能用。
- [ ] README 的「AI 分析」一节更新为：怎么拿 xAI key、选的哪个模型、大概费用、怎么开启。
- [ ] 不改动与本任务无关的文件。

## 4. 不在这一期做的（Grok 不要做）

- 不要用 Grok 的 X 搜索去替换 twitterapi.io。这件事可以以后单独评估。
- 不要做自动下单，也不要接交易所的交易 API。
- 不要改部署方式（Docker / docker-compose）。只有新增依赖时，才同步更新 `uv.lock`。
