# 资讯页面（React 版）学习笔记

这份笔记讲两件事：代码是怎么组织的，以及每个 React 概念在这个项目里具体用在哪。
建议对照 `legacy/index.html`（改写前的原生 JS 版本）一起看，同一个功能两种写法摆在一起，最容易看出 React 解决了什么问题。

## 一、怎么跑

```bash
npm install
npm run dev     # 开发：http://localhost:5173 ，保存代码页面立刻更新
npm run build   # 构建：产物写到 ../monitor/static，Python 后端直接托管
```

开发时 Vite 把 `/api/*` 转发给 8080 端口的 Python 后端（见 `vite.config.ts`），所以要先把后端跑起来。

## 二、文件结构

```
src/
  main.tsx              入口：把 <App/> 挂到 #root
  App.tsx               总装：持有筛选条件和设置，把数据和回调分发给各组件
  types.ts              后端接口的数据形状（TypeScript 类型）
  api.ts                所有 fetch 请求
  styles.css            样式（从旧页面原样搬来，加了少量新状态的样式）

  components/           "长什么样"
    Header.tsx          顶栏：连接状态、提醒/数据源按钮、类型标签、搜索框
    Feed.tsx            列表 + 加载中/失败/空 状态 + 无限滚动
    Card.tsx            一条消息
    RichText.tsx        正文：链接、$币种、关键词高亮
    TimeAgo.tsx         "3分钟前"，自动刷新
    AlertPanel.tsx      提醒设置面板
    SourcePanel.tsx     数据源状态面板

  hooks/                "数据怎么来、怎么变"
    useFeed.ts          列表：拉历史、翻页、插入实时消息、阅读位置保护   ← 最值得细读
    useLiveStream.ts    SSE 实时连接 + 断线重连
    useStatus.ts        每 30 秒拉一次数据源状态
    useNow.ts           全页面共享的 5 秒时钟
    useDebounced.ts     防抖
    useStoredState.ts   存进 localStorage 的 state
    useLatest.ts        永远指向最新值的 ref

  lib/                  和 React 无关的纯函数
    format.ts           时间格式、关键词匹配、交易所标签判断
    alerts.ts           提示音、桌面通知
    storage.ts          安全的 localStorage
```

分层原则：**components 只关心界面，hooks 只关心数据和副作用，lib 是可以单独测试的纯函数。**
旧版 499 行全在一个文件里，界面、数据、事件绑定混在一起；拆开后每个文件只做一件事。

## 三、数据流

```
            ┌──── useFeed（历史 + 实时插入）────┐
/api/items ─┤                                   ├─► entries ─► <Feed> ─► <Card> × N
/api/stream ─► useLiveStream ─► App.onItem ─────┘
                                   ├─► 今日计数 +1 ─► <Header> 标签上的数字
                                   ├─► 命中关键词？─► beep() / showNotification()
                                   └─► 后台标签页？─► 标题 "(3) 资讯流"
/api/status ─► useStatus ─► <SourcePanel>、顶栏 "📡 2/3"
```

数据只往下流（父组件通过 props 传给子组件），事件往上传（子组件调用父组件给的回调，比如 `onKind`、`onQuery`）。这叫**单向数据流**，出问题时顺着箭头查就行。

## 四、概念对照表

### 1. 声明式渲染：描述"应该长什么样"，而不是"怎么改 DOM"

旧版切换标签：
```js
document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('on', t === b));
```
新版（`Header.tsx`）：
```tsx
className={'tab' + (kind === t.kind ? ' on' : '')}
```
你只写"当前选中的是哪个"，React 负责算出哪些 DOM 要改。旧版里改关键词后要手动遍历所有卡片重画高亮；新版 `keywords` 一变，用到它的卡片自动重新渲染。

### 2. useState：会触发重新渲染的变量

`App.tsx` 里的 `kind`、`queryInput`、`openPanel`。调用 `setKind('news')` 后 React 重新执行 `App` 函数，界面跟着变。普通变量改了，界面不会动。

### 3. useReducer：状态变化规则复杂时，集中到一个函数

`useFeed.ts` 的 `reducer`。列表有 5 种变化（重置、开始加载、加载成功、加载失败、实时插入），每种都要同时改好几个字段。写成 reducer 后，所有规则在一处，而且它是纯函数，可以直接写单元测试。

注意 **不可变更新**：`[...s.entries.slice(0, i), newEntry, ...s.entries.slice(i)]` 生成新数组，而不是 `s.entries.splice(...)` 改旧数组。React 靠"引用变没变"判断要不要重新渲染。

### 4. useEffect：和 React 外部世界打交道（副作用）

- `useLiveStream.ts`：建立 SSE 连接，**返回的清理函数里关闭连接**。
- `useStatus.ts`：开定时器，清理时关掉。
- `Feed.tsx`：创建 IntersectionObserver，清理时 disconnect。

开发模式下 `<StrictMode>` 会故意把每个组件挂载、卸载、再挂载一次，如果你忘了写清理函数，会出现两个 SSE 连接，很快就能发现。

### 5. useLayoutEffect：要在"画到屏幕之前"量 DOM、改滚动时用

`useFeed.ts` 的阅读位置保护。新消息插到视口上方时，必须在浏览器绘制前把页面滚回去，否则用户会看到内容先被顶下去再跳回来。`useEffect` 在绘制之后才执行，会闪一下。

### 6. useRef：不触发渲染的"盒子"

三种用法都在项目里：
- 拿 DOM 元素：`feedRef`、`inputRef`（点 × 后把焦点放回搜索框）。
- 存不需要显示的值：`unreadRef`（标题未读数）、`seenLive`（去重）。
- `useLatest`：让长期存在的回调读到最新值。SSE 连接只建一次，但 `onItem` 需要读最新的关键词和筛选条件；把回调放进 ref，连接就不必因为设置变化而断开重连。

### 7. useMemo + memo：避免没必要的重新计算和渲染

- `App.tsx` 里 `keywords`、`highlight` 用 `useMemo` 包起来，只有关键词文字变了才生成新数组和新正则。
- `Card` 用 `memo` 包起来，props 没变就跳过渲染。来一条新消息时，几百张旧卡片都不重画。
- 两者要配合：如果 `highlight` 每次都是新对象，`memo` 就失效了。

### 8. key：告诉 React "这是同一条"

`Feed.tsx` 里 `key={item.uid}`。如果用数组下标当 key，新消息插到最前面时所有卡片的 key 都变了，React 会以为每张卡都换了内容。

### 9. 自定义 Hook：把一组状态和副作用打包复用

`useFeed`、`useLiveStream`、`useDebounced` 都是。名字以 `use` 开头，内部可以用其他 hook。组件里一行 `const feed = useFeed(kind, q, feedRef)` 就拿到了整套列表逻辑。

### 10. useSyncExternalStore：订阅 React 外部的数据源

`useNow.ts`。全页面只有一个 5 秒定时器，所有"3分钟前"都订阅它。旧版是每 5 秒 `querySelectorAll` 一遍改文字；新版只有 `<TimeAgo>` 这个小组件会重新渲染。

### 11. 受控组件

搜索框 `value={query} onChange={...}`：输入框显示什么完全由 state 决定。好处是"点 × 清空"只需要 `onQuery('')`，不用去改 DOM。

### 12. 不用手写转义也不会被 XSS

旧版拼 HTML 字符串塞进 `innerHTML`，必须自己写 `esc()`，漏一处就有注入风险。`RichText.tsx` 直接返回 React 元素，文本永远被当作文本，推文里就算有 `<script>` 也只会原样显示。

## 五、借这次改写顺手修掉的问题

1. **阅读时被顶走的补偿在 Chrome 里会多滚一张卡。** Chrome 自带滚动锚定（overflow-anchor），已经帮你补偿过一次，旧代码又 `scrollBy` 了一次。新版改成量"锚点卡片"插入前后的位置差，浏览器补偿过差值就是 0，在各浏览器都对。这一点用 Playwright 在 Chromium 里实测过：旧版锚点卡片从 91px 跳到 -15px，新版保持在 91px。
2. **切换标签时如果上一个请求还没回来，切换会被忽略。** 旧版用 `if (state.loading) return` 挡住了新请求。新版用 `AbortController` 中止旧请求，再发新的。
3. **加载失败时只显示"暂无消息"。** 现在区分四种状态：加载中、加载失败（带原因和重试按钮）、真的没有消息、筛选后没有结果。
4. **可访问性：** 标签用了 `role="tab"` 和 `aria-selected`，面板按钮有 `aria-expanded`，连接状态是 `role="status"`（读屏会播报），加了键盘焦点框，系统设置了"减少动态效果"时关闭闪烁动画。

## 六、练习（由浅入深）

1. 给 `lib/format.ts` 的 `ago`、`exchangeTag`、`matchesKeyword` 写单元测试（推荐 Vitest，和 Vite 同一套配置）。
2. 给 `useFeed.ts` 的 `reducer` 写测试：连续插入三条实时消息，顺序对不对？重复的 uid 会不会被插两次？
3. 加一个快捷键：`j`/`k` 在卡片间移动焦点，`/` 聚焦搜索框。想想该写成哪种 hook。
4. 把 AI 分析结果显示到卡片上：分数、利多/利空、风险点。先在 `types.ts` 加字段，再改 `Card.tsx`。
5. 消息上千条时列表会变卡。试试只渲染视口附近的卡片（虚拟列表），并想想它和"阅读位置保护"怎么配合。

## 七、AI 研究员页面用到的新东西

设计取舍见 `../docs/ai-researcher-design.md`，这里只讲代码层面值得看的地方：

1. **快照 + 增量的 reducer**（`hooks/useResearch.ts`）。任务快照整份替换；流式文字的增量带 `at`（起始位置），只有本地长度刚好等于 `at` 才追加。
   这让「追加」变成幂等操作：断线重连补发、事件重复到达都不会把字写两遍。练习：给这个 reducer 写测试，模拟「同一个 delta 收两次」「delta 比快照先到」。
2. **先拿序号再订阅**。`GET /api/research/tasks` 返回 `seq`，再用 `?since=seq` 订阅事件流，两步之间发生的事件会被服务端补发。这是「快照 + 事件流」组合里最容易漏的一步。
3. **useSyncExternalStore 做路由**（`hooks/useHashRoute.ts`）。和 `useNow` 同一个模式：订阅浏览器的 `hashchange`。
4. **forwardRef + 焦点管理**（`ResearchView.tsx`、`TaskDetail.tsx`）。用户点开任务时把焦点移到详情标题；任务自己状态变化时不移焦点。
5. **两级 live region**（`hooks/useAnnouncer.ts`）。polite / assertive 分开；同一句话连续播报时加一个零宽字符让读屏重念。
6. **状态词典**（`lib/research.ts`）。所有状态的文案、图标、语气集中在一张表里，列表、流水线、时间线查的是同一张表，保证同一个状态在哪里都说同一句话。
