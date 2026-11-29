export type ToolPart = {
  type: string;
  toolCallId?: string;
  toolName?: string;
  state?: string;
  input?: unknown;
  output?: unknown;
};

export type FileNode = {
  name: string;
  path: string;
  type: "dir" | "file";
};

export type SessionInfo = {
  id: string;
  title: string;
  created: number;
};
