// API 地址：env 显式注入 > 运行时同源推导（服务端托管 out/ 时前后端永远同端口，
// 用 origin 推导后局域网/服务器部署无需重新构建；SSG 阶段无 window，落相对路径）。
const CHAT = process.env.NEXT_PUBLIC_API_URL
  || (typeof window !== "undefined" ? `${window.location.origin}/api/chat` : "/api/chat");

export const API_BASE = CHAT.replace(/\/chat\/?$/, "");

export const API_URL = {
  chat: CHAT,
  sessions: `${API_BASE}/sessions`,
  session: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}`,
  messages: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/messages`,
  // 事件增量：断线/刷新后按 since=lastSeq 补齐这一轮已经发生的部分
  events: (id: string, since = 0) =>
    `${API_BASE}/sessions/${encodeURIComponent(id)}/events?since=${since}`,
  deliverables: (id: string) =>
    `${API_BASE}/sessions/${encodeURIComponent(id)}/deliverables`,
  context: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/context`,
  // 手动压缩：主流 /compact 的 GUI 等价物（我们是 Web 产品，不做斜杠命令）
  compact: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/compact`,
  tools: `${API_BASE}/tools`,
  groups: `${API_BASE}/groups`,
  group: (id: string) => `${API_BASE}/groups/${encodeURIComponent(id)}`,
  status: `${API_BASE}/status`,
  settings: `${API_BASE}/settings`,
  settingsSchema: `${API_BASE}/settings/schema`,
  // 三层记忆：global 不需要 ref，group 传 groupId，session 传 sessionId
  memory: (sessionId?: string, groupId?: string) => {
    const q = new URLSearchParams();
    if (sessionId) q.set("sessionId", sessionId);
    if (groupId) q.set("groupId", groupId);
    return `${API_BASE}/memory${q.size ? `?${q}` : ""}`;
  },
  memorySave: `${API_BASE}/memory`,
  automations: `${API_BASE}/automations`,
  // 权限：会话级模式/审批 + 待授权队列
  permissions: (sessionId: string) =>
    `${API_BASE}/permissions?sessionId=${encodeURIComponent(sessionId)}`,
  permissionsSave: `${API_BASE}/permissions`,
  approvals: (sessionId?: string) =>
    `${API_BASE}/approvals${sessionId ? `?sessionId=${encodeURIComponent(sessionId)}` : ""}`,
  approval: (id: string) => `${API_BASE}/approvals/${encodeURIComponent(id)}`,
  // 全局搜索：任务 / 消息 / 文件 / 分组；网页搜索单独一条（来源在结果里）
  search: (q: string, scopes = "sessions,messages,files,groups", groupId?: string, limit = 12) => {
    const p = new URLSearchParams({ q, scopes, limit: String(limit) });
    if (groupId) p.set("groupId", groupId);
    return `${API_BASE}/search?${p}`;
  },
  webSearch: (q: string, maxResults = 0) =>
    `${API_BASE}/web/search?q=${encodeURIComponent(q)}${
      maxResults ? `&maxResults=${maxResults}` : ""
    }`,
  fsDirs: (path = "") => `${API_BASE}/fs/dirs?path=${encodeURIComponent(path)}`,
  // MCP：服务器状态与手动重连（工具由后端平铺成原生工具，前端只负责展示）
  mcp: `${API_BASE}/mcp`,
  mcpReload: `${API_BASE}/mcp/reload`,
  // 工具：开关（用户特化）+ 自定义命令行工具
  toolsManage: `${API_BASE}/tools/manage`,
  toolsDisabled: `${API_BASE}/tools/disabled`,
  toolsCustom: `${API_BASE}/tools/custom`,
  toolCustom: (name: string) => `${API_BASE}/tools/custom/${encodeURIComponent(name)}`,
  // 工作流（用户特化）：定义在 data/workflows/*.json，每步一个子代理
  workflows: `${API_BASE}/workflows`,
  workflow: (name: string) => `${API_BASE}/workflows/${encodeURIComponent(name)}`,
  workflowRun: (name: string) => `${API_BASE}/workflows/${encodeURIComponent(name)}/run`,
  // 供应商：多提供方 + 自定义端点 + 模型清单（密钥只回掩码，不回明文）
  providers: `${API_BASE}/providers`,
  providerActive: `${API_BASE}/providers/active`,
  providerTest: `${API_BASE}/providers/test`,
  // 技能：列表 / 读一个 / 保存 / 删除（落盘仍是 SKILL.md）
  skills: `${API_BASE}/skills`,
  skillOne: (name: string, scope?: string) =>
    `${API_BASE}/skills/one?name=${encodeURIComponent(name)}${scope ? `&scope=${scope}` : ""}`,
  // 自定义子智能体：内置 + 用户级 + 当前分组项目级（markdown + frontmatter）
  agents: (groupId?: string) =>
    `${API_BASE}/agents${groupId ? `?groupId=${encodeURIComponent(groupId)}` : ""}`,
  agent: (name: string) => `${API_BASE}/agents/${encodeURIComponent(name)}`,
  // Hooks：生命周期钩子配置、项目 hook 信任审批、执行审计
  hooks: `${API_BASE}/hooks`,
  hooksTrust: `${API_BASE}/hooks/trust`,
  hooksRevoke: `${API_BASE}/hooks/revoke`,
  hooksAudit: `${API_BASE}/hooks/audit`,
  // root = 会话所属分组的文件夹；文件面板按分组取数，不是全机一个根
  tree: (path: string, root?: string) =>
    `${API_BASE}/files/tree?path=${encodeURIComponent(path)}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  recent: (root?: string, depth = 6, limit = 300) =>
    `${API_BASE}/files/recent?depth=${depth}&limit=${limit}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  read: (path: string, offset: number, limit: number, root?: string) =>
    `${API_BASE}/files/read?path=${encodeURIComponent(path)}&offset=${offset}&limit=${limit}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  raw: (path: string, root?: string) =>
    `${API_BASE}/files/raw?path=${encodeURIComponent(path)}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  /** POST multipart：用户上传素材到工作区（对照 dsh file-upload / ZCode attachments） */
  filesUpload: (root?: string) =>
    `${API_BASE}/files/upload${root ? `?root=${encodeURIComponent(root)}` : ""}`,
  /** POST multipart：图片附件落盘到 .c4e/images，返回中立 image part 引用 */
  filesUploadImage: (root?: string) =>
    `${API_BASE}/files/upload-image${root ? `?root=${encodeURIComponent(root)}` : ""}`,
  /** POST {messageId}：回滚到该消息刚发出时（日志截断 + 文件还原，ZCode rewind 语义） */
  rewind: (sessionId: string) => `${API_BASE}/sessions/${sessionId}/rewind`,
};

export type ToolSpec = {
  name: string;
  label: string;
  /** 0 只读 / 1 有副作用 / 2 可执行 arbitrary code */
  risk?: string;
  /** 6 类渲染意图：generic / terminal / diff / search / read / web */
  intent: "generic" | "terminal" | "diff" | "search" | "read" | "web" | string;
  hint: string;
  description: string;
};

export type ContextInfo = {
  tokens: number;
  /** 模型每轮实际吃到的输入 = 会话 + 系统提示 + 约定 + 记忆（= breakdown 各项之和） */
  totalTokens?: number;
  budget: number;
  ratio: number;
  messages: number;
  spills?: { name: string; path: string; size: number; mtime: number }[];
  /** 压缩触发点（tokens）与配置值：页脚据此解释"什么时候会开始压缩" */
  triggerTokens?: number;
  compactAt?: number;
  strategy?: string;
  keepMessages?: number;
  /** 三层记忆本轮实际注入的 token 数 */
  memTokens?: number;
  /** 压缩前的全量占用：和 tokens 对比着看才知道手动压缩省了多少 */
  rawTokens?: number;
  rawMessages?: number;
  /** 分层压缩的前置阶段：先裁旧工具结果的触发点 */
  pruneTokens?: number;
  prune?: boolean;
  compacted?: boolean;
  compaction?: { count: number; last?: CompactStat | null; history?: CompactStat[] };
  /** 各类内容各占多少：只给总数，用户不知道该压哪一块 */
  breakdown?: ContextBreakdown;
};

export type CompactStat = {
  summary?: string;
  keepFrom?: string;
  items?: number;
  before?: number;
  after?: number;
  saved?: number;
  manual?: boolean;
  at?: number;
};

export type ContextBreakdown = {
  system: number;
  instructions: number;
  memory: number;
  text: number;
  tools: number;
  toolCalls: number;
  note?: string;
};

/** 后端参数 schema：设置页按它渲染，不在前端硬编码滑块 */
export type ParamSpec = {
  key: string;
  group: "memory" | "context" | "model" | string;
  kind: "bool" | "int" | "float" | "enum" | "text";
  label: string;
  desc?: string;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  advanced?: boolean;
  options?: [string, string][];
};

export type MemoryLayer = {
  scope: "global" | "group" | "session";
  ref: string;
  text: string;
  chars: number;
  tokens: number;
  path: string | null;
  updatedAt: number | null;
  exists: boolean;
  enabled: boolean;
  limit: number;
  truncated: boolean;
  injected: string;
};

export type MemoryData = {
  session: { id: string; title: string } | null;
  group: { id: string; name: string; path: string } | null;
  layers: MemoryLayer[];
  effective: { text: string; tokens: number; chars: number };
  auto: { turnId: string; text: string; files: number; status: string; at?: number }[];
  values: Record<string, boolean | number | string>;
};

/** 权限预设：一个选择同时决定沙箱边界与是否打断人（对照 DSH permission-presets） */
export type PermissionPreset = {
  mode: "read-only" | "workspace-write" | "danger-full-access";
  approval: "ask" | "never";
  name: string;
  desc: string;
};

export type Approval = {
  id: string;
  sessionId: string;
  sessionTitle?: string;
  tool: string;
  args: Record<string, string>;
  reason: string;
  callId: string;
  createdAt: number;
  expiresAt: number;
  risk: number;
};

export type PermissionState = {
  sessionId: string;
  mode: PermissionPreset["mode"];
  approval: PermissionPreset["approval"];
  allowTools: string[];
  preset: string;
  presets: PermissionPreset[];
  pending?: Approval[];
};

export type SearchHit = {
  kind: "session" | "message" | "file" | "group";
  id?: string;
  sessionId?: string;
  title?: string;
  group?: string;
  groupId?: string;
  path?: string;
  root?: string;
  line?: number;
  snippet?: string;
  role?: string;
  at?: number;
  archived?: boolean;
  count?: number;
};

export type SearchResult = {
  query: string;
  took: number;
  total: number;
  groups: { type: string; label: string; items: SearchHit[] }[];
  sources: { type: string; label: string; count: number }[];
};

export type WebSource = {
  title: string;
  url: string;
  snippet?: string;
  publishedAt?: string | null;
  provider?: string;
};

export type WebSearchResult = {
  query: string;
  provider: string;
  sources: WebSource[];
  count: number;
  truncated: boolean;
};

export type McpTool = { name: string; title: string; description: string };

export type McpServer = {
  name: string;
  transport: "stdio" | "http" | string;
  target: string;
  status: "starting" | "ready" | "error" | "stopped" | "disabled" | string;
  error: string;
  tools: McpTool[];
  toolCount: number;
  risk?: number | string | null;
};

export type McpState = {
  servers: McpServer[];
  ready: number;
  tools: number;
  generation: number;
  /** 配置那段 JSON 解析失败时的说明（服务器一个都不会启动） */
  configError?: string;
  configured?: number;
};

export type CustomTool = {
  name: string;
  label: string;
  description: string;
  command: string;
  args: Array<{ name: string; description: string; required: boolean }>;
  timeout: number;
  path: string;
};

export type ToolsState = {
  tools: ToolSpec[];
  disabled: string[];
  custom: CustomTool[];
};

export type SkillItem = {
  name: string;
  description: string;
  scope: string;
  path: string;
  size: number;
};

export type Workflow = {
  name: string;
  description: string;
  steps: Array<{ name: string; prompt: string; agent: string }>;
  path: string;
};

export type WorkflowRun = {
  name: string;
  steps: Array<{ name: string; agent: string; ok: boolean; output: string; seconds: number }>;
};

export type SkillsState = {
  skills: SkillItem[];
  scopes: Array<{ id: string; label: string; dir: string }>;
};

export type HookDef = {
  source: "user" | "project";
  event: string;
  matcher: string;
  command: string;
  timeoutMs: number;
  onError: string;
  digest: string;
};

export type HooksState = {
  enabled: boolean;
  timeoutMs: number;
  maxOutputBytes: number;
  sources: Array<{ source: string; path: string; exists: boolean; count?: number; error?: string }>;
  hooks: HookDef[];
  /** 项目级 hook 需先审阅再信任才会执行（digest 一变就重新进入待审） */
  pending: HookDef[];
  granted: Array<{ digest: string; event: string; matcher: string; command: string; grantedAt: number }>;
};

/** 子智能体 profile：字段与 ZCode 的 agent frontmatter 一一对应 */
export type AgentProfile = {
  name: string;
  description: string;
  /** 系统提示词（markdown 正文） */
  prompt: string;
  scope: "builtin" | "user" | "project";
  builtin: boolean;
  /** "*" 表示全部工具；数组是白名单（空数组 = 不给任何工具） */
  tools: "*" | string[];
  disallowedTools: string[];
  model: string;
  maxTurns: number;
  color: string;
  path: string;
  updatedAt: number;
  /** 内置项被同名自定义文件覆盖了 */
  overrides?: boolean;
};

export type AgentsState = {
  agents: AgentProfile[];
  colors: string[];
  dirs: { user: string; project: string };
};

/** 供应商里的一条模型：id 是请求里真正写的型号，label 是给人看的 */
export type ProviderModel = { id: string; label: string };

/**
 * 供应商条目。`api_key` 字段**不存在**——后端只返回 has_key 与掩码，
 * 保存时传空或掩码表示"不改动"，避免明文在网络上反复传输。
 */
export type ProviderItem = {
  id: string;
  name: string;
  /** deepseek = 官方专属通道（处理 reasoning 字段）；openai = OpenAI 兼容端点 */
  client: string;
  base_url: string;
  desc: string;
  enabled: boolean;
  has_key: boolean;
  key_masked: string;
  models: ProviderModel[];
};

export type ProvidersState = {
  providers: ProviderItem[];
  active: { provider: string; model: string };
  revision: string;
};

export type ProviderTestResult = {
  ok: boolean;
  status?: number;
  detail: string;
  models?: string[];
};

// ── 图谱库（文档图谱）─────────────────────────────────────────
export const API_URL_TUNNEL = {
  status: `${API_BASE}/tunnel`,
  start: `${API_BASE}/tunnel/start`,
  stop: `${API_BASE}/tunnel/stop`,
};

export const API_URL_DG = {
  root: `${API_BASE}/docgraph`,
  doc: (id: string) =>
    `${API_BASE}/docgraph/doc?id=${encodeURIComponent(id)}&withText=true`,
  save: `${API_BASE}/docgraph/save`,
  upload: `${API_BASE}/docgraph/upload`,
  search: (q: string) => `${API_BASE}/docgraph/search?q=${encodeURIComponent(q)}`,
  pending: `${API_BASE}/docgraph/pending`,
  retry: `${API_BASE}/docgraph/retry`,
  remove: `${API_BASE}/docgraph/delete`,
};

// ── 资料库（文件夹树，形态复刻老项目 database.js）────────────────
export const API_URL_LIB = {
  root: `${API_BASE}/library`,
  entry: (id: string) => `${API_BASE}/library/entry?id=${encodeURIComponent(id)}`,
  entrySave: `${API_BASE}/library/entry`,
  folder: `${API_BASE}/library/folder`,
  upload: (folderId: string) =>
    `${API_BASE}/library/upload${folderId ? `?folderId=${encodeURIComponent(folderId)}` : ""}`,
  search: (q: string) => `${API_BASE}/library/search?q=${encodeURIComponent(q)}`,
};
