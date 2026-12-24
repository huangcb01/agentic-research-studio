import type { PluginServerContext } from "@getpaseo/plugin/server";
import { registerHook } from "./server/hook";
import { registerResearchNoteAutoOpen } from "./server/research-note-watch";
import {
  api,
  ensureService,
  exportFile,
  feedback,
  filePath,
  ingest,
  ingestPath,
  jobs,
  note,
  notes,
  qa,
  radar,
  search,
  snapshot,
  stage,
  webBaseRpc,
} from "./server/kb";
import {
  cleanupBoardServers,
  researchBoardUrl,
  researchDoctor,
  researchInit,
  researchList,
  researchNotes,
  researchStatus,
} from "./server/research";
import {
  kbApi,
  kbEnsureService,
  kbExportFile,
  kbFeedback,
  kbFilePath,
  kbIngest,
  kbIngestPath,
  kbJobs,
  kbNote,
  kbNotes,
  kbQa,
  kbRadar,
  kbSearch,
  kbSnapshot,
  kbStage,
  kbWebBase,
} from "./shared/kb";
import {
  kbResearchBoardUrl,
  kbResearchDoctor,
  kbResearchInit,
  kbResearchList,
  kbResearchNotes,
  kbResearchStatus,
} from "./shared/research";

export default function contribute(server: PluginServerContext) {
  // ① KB 工作区的 agent 自动注入 stdio MCP（token 门控）+ 工具预批准
  const unregisterHook = registerHook(server);
  // ② 仪表盘数据（kbstat 快照）
  server.handle(kbSnapshot, snapshot);
  // ③ 附件源检索（笔记 / 来源 / 暂存选中）+ 选中暂存
  server.handle(kbSearch, search);
  server.handle(kbStage, stage);
  // ④ UI 面板数据与动作（kbui：雷达 / 问答 / 入库 / 忽略 / 笔记）
  server.handle(kbRadar, radar);
  server.handle(kbQa, qa);
  server.handle(kbFeedback, feedback);
  server.handle(kbIngest, ingest);
  server.handle(kbNotes, notes);
  server.handle(kbNote, note);
  server.handle(kbJobs, jobs);
  // ⑤ Web 功能迁入面板：通用 API 透传 + 文件入库 + 导出 + webBase
  server.handle(kbApi, api);
  server.handle(kbIngestPath, ingestPath);
  server.handle(kbExportFile, exportFile);
  server.handle(kbWebBase, webBaseRpc);
  server.handle(kbEnsureService, ensureService);
  // ⑥ 磁盘文件定位（Paseo 文件标签页打开图片 / PDF 原件）
  server.handle(kbFilePath, filePath);
  // ⑦ SuperARIS / ARIS 科研课题可视化与看板桥接
  server.handle(kbResearchList, researchList);
  server.handle(kbResearchInit, researchInit);
  server.handle(kbResearchNotes, researchNotes);
  server.handle(kbResearchStatus, researchStatus);
  server.handle(kbResearchDoctor, researchDoctor);
  server.handle(kbResearchBoardUrl, researchBoardUrl);
  // ⑧ 调研回合结束后自动向客户端推送调研笔记右侧分屏打开事件
  const unregisterResearchNoteWatch = registerResearchNoteAutoOpen(server);
  return () => {
    unregisterResearchNoteWatch();
    cleanupBoardServers();
    unregisterHook();
  };
}
