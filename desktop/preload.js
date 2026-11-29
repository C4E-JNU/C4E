/**
 * 预加载：只暴露"这是桌面端"这一条事实，不暴露 Node 能力。
 * 前端据此把"打开文件夹"之类的动作交给后端（后端知道真实路径），
 * 而不是在渲染进程里 require('fs')——那等于把整个文件系统交给网页。
 */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("c4e", {
  desktop: true,
  platform: process.platform,
  version: process.env.npm_package_version || "",
  // 由主进程注入的版本号（打包后 npm 变量不存在）
  appVersion: () => ipcRenderer.invoke("app:version").catch(() => ""),
});
