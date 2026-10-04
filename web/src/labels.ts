/**
 * 日常说法映射 —— 把内部的技术概念翻译成普通用户看得懂的话。
 *
 * 为什么单独一个文件：这些词会出现在桌面端和移动端多个地方，
 * 集中一处改，避免两端口径不一致。
 *
 * 原则：界面上不出现专家 / 技能 / 连接器 / mcp__ / allowed_tools 这类词。
 */

/** 把技能 id 翻成人话；没登记的退回一个安全说法，不直接暴露 id。 */
export function skillLabel(skill: { id: string; name?: string }): string {
  const known: Record<string, string> = {
    general: "什么都能问",
    files: "帮你看文件",
    writing: "帮你写东西",
    memory: "记得你的事",
  };
  return known[skill.id] ?? skill.name ?? "其他能力";
}

/** 技能的一句话说明。 */
export function skillHint(skill: { id: string; description?: string }): string {
  const known: Record<string, string> = {
    general: "日常问答、查东西、讲思路",
    files: "读文件、找内容、整理资料",
    writing: "写笔记、改文字、起草稿",
    memory: "记住你的偏好和习惯",
  };
  return known[skill.id] ?? skill.description ?? "";
}

/** 把连接器 id 翻成人话。 */
export function connectorLabel(id: string): string {
  const known: Record<string, string> = {
    shell: "在这台电脑上执行命令",
  };
  return known[id] ?? "外部服务";
}

/** 把连接器的工具名翻成人话（mcp__shell__run -> 在电脑上执行命令）。 */
export function connectorToolLabel(tool: string): string {
  const tail = tool.split("__").pop() ?? tool;
  const conn = tool.startsWith("mcp__") ? tool.split("__")[1] ?? "" : "";
  const known: Record<string, string> = {
    run: "执行一条命令",
  };
  const action = known[tail] ?? "执行操作";
  return conn ? `${connectorLabel(conn)} · ${action}` : action;
}

/** 专家的日常说明：优先用描述，去掉「本机运行」这类技术自述。 */
export function expertHint(expert: { id: string; description?: string }): string {
  if (expert.id === "notes-butler") {
    return "整理笔记、找资料、帮你写东西";
  }
  return expert.description ?? "";
}

/** 折叠区里那些技术面板的入口说明。 */
export const ADVANCED_TOOLTIP: Record<string, string> = {
  skills: "装更多能力包",
  connectors: "接外部服务",
  memories: "看看它记住了什么",
  files: "浏览这台电脑上的文件",
};
