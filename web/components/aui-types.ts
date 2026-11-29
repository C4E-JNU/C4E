// 本地类型：assistant-ui 的 ToolCallMessagePartProps 未从顶层导出，
// 这里只声明我们要消费的字段，避免依赖内部路径。
export type ToolCallMessagePartProps = {
  toolName: string;
  args?: unknown;
  result?: unknown;
  status?: { type?: string };
};
