# Third-party notices

本产品包含以下开源组件。许可证全文见 `web/licenses/`。

| 组件 | 版本 | 许可证 | 版权 |
|---|---|---|---|
| ZCode (`components/zcode/**`) | v4.0.0 源码快照 + 本机 v4.0 安装包样式 | Apache-2.0 | Copyright Z.ai / 智谱 |
| affectui (`components/affectui/*.tsx`) | 2026-11-29 快照 | MIT | Copyright (c) 2026 Florian Höller (adfects) |

## ZCode（Apache-2.0）

来源：https://github.com/zai-org/ZCode （仓库快照 v4.0.0，2026-11-23）
本机安装版：`D:\installed\zcode`（app.asar，2026-09-04 构建）

**直接复制并按原样保留的文件**

- `packages/ui/src/components/ai-elements/reasoning.tsx` → `components/zcode/ai-elements/reasoning.tsx`
- `packages/ui/src/components/ai-elements/chain-of-thought.tsx` → `components/zcode/ai-elements/chain-of-thought.tsx`
- `packages/ui/src/components/ui/{button,button-group,collapsible,scroll-area,tooltip,badge,separator,avatar,input,textarea}.tsx` → `components/zcode/ui/`
- `packages/ui/src/components/lib/utils.ts` → `components/zcode/lib/utils.ts`

**对上述文件做的修改**

1. 去掉 ESM 的 `.js` 后缀，改成本项目 TS 路径解析；
2. `@/components/ui/*`、`@/components/lib/utils` 改成本仓库内的 `@/components/zcode/*`；
3. reasoning.tsx 的四个 ZCode 内部依赖（`@/i18n/IntlProvider`、`@/ToolCallBlocks/QueuedSummaryContent`、
   `@/mentions/components/scrollMask`、`@/v4/conversationRowContext`）指向 `components/zcode/lib/shims.tsx`
   的最小实现。组件主体逻辑未改动。

**按 ZCode 规格重新实现、未整文件复制的部分**

- `components/zcode/MessageText.tsx`：ZCode `ai-elements/message.tsx` 共 2330 行，其中 1700 余行是
  Streamdown 流式渐显、消息边界、文件引用、桌面编辑器打开、IPC 菜单等集成，依赖 `@zcode/shared`、
  store、file-menu 等 30 余个内部模块，在 Web 环境无法编译。本项目保留其**渲染引擎与排版规格**：
  `streamdown` 2.8 + `@streamdown/{cjk,code,math,mermaid}` 插件组合、标题层级类名、
  链接样式类名，均逐字取自该文件。

**设计 token**

`app/globals.css` 的颜色、字号、圆角、间距数值取自本机安装包
`resources/app.asar → out/renderer/assets/styles-t2tKjMWX.css`，共 133 个明暗双主题颜色变量。

Apache-2.0 允许商用、修改与闭源分发，条件是保留许可证全文、版权声明、原 NOTICE 内容，
并标注修改过的文件（本文件第 25-33 行即标注）。

## affectui（MIT）

来源：https://github.com/flohoeller/affectui
组件：`components/affectui/ToolCallCard.tsx`、`ThinkingLoader.tsx`、`DecisionInbox.tsx`

本地修改（MIT 允许，保留原版权声明）：`ToolCallCard.tsx` 的界面文案本地化为中文
（Arguments→参数、Result→结果、Show all→展开全部、Retry→重试等），组件逻辑未改动。

使用状态（2026-11-30）：对话区的工具卡已改为本项目自写的 `components/ToolCard.tsx`
（按 generic/terminal/diff/search/read/web 六类渲染意图分发，见 `app/tools.py` 的
`TOOL_SPEC`）。`ToolCallCard.tsx` 与 `ThinkingLoader.tsx` / `DecisionInbox.tsx` 暂留
在仓库中，供后续审批面板与加载态复用，当前不参与对话渲染。

## assistant-ui

已于 2026-11-30 移除。ZCode 不使用该库（其 `packages/ui/package.json` 无此依赖），
本项目改为与 ZCode 同源的 AI SDK `useChat`。
