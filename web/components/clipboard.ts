/**
 * 复制到剪贴板（带降级路径）。
 *
 * 为什么不能只用 `navigator.clipboard`：它只在**安全上下文**里存在——https 或
 * localhost。这个产品常被用局域网 IP 打开（http://192.168.x.x:8767 随手一测），
 * 那种情况下 `navigator.clipboard` 是 undefined，复制会静默失败；用户在手机上
 * 打不开文件就以为功能坏了。
 *
 * 降级路径用 textarea + `document.execCommand("copy")`：API 虽已标记废弃，但所有
 * 仍在服役的浏览器都支持，是这条路上唯一的兜底。两者都失败才返回 false——
 * 绝不假装复制成功。
 */
export async function copyText(text: string): Promise<boolean> {
  const s = text ?? "";
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(s);
      return true;
    } catch {
      /* 权限被拒或非安全上下文：继续走降级路径 */
    }
  }
  if (typeof document === "undefined") return false;
  try {
    const ta = document.createElement("textarea");
    ta.value = s;
    ta.setAttribute("readonly", "");
    // 不能用 display:none / visibility:hidden：那样选区不成立，copy 复制到空串
    ta.style.cssText = "position:fixed;top:0;left:-9999px;opacity:0;pointer-events:none";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, s.length); // iOS Safari 需要显式设置范围
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}
