/* Agentic KB — 视图·主：雷达 / 来源 / 笔记（依赖 app-core.js 先加载，共享全局作用域） */
"use strict";
/* ================= 每日雷达 ================= */

async function viewRadar() {
  const [d, pf, ups] = await Promise.all([
    api("/api/digest/latest?limit=30"), api("/api/digest/profile"),
    api("/api/digest/updates").catch(() => ({ updates: [] })),
  ]);
  const { run, items } = d;
  const prof = pf.profile, drift = pf.drift || {};
  const chips = (arr) => (arr || []).map((k) => `<span class="tag">${esc(k)}</span>`).join("") || '<span style="color:var(--ink-3);font-size:12px">（空）</span>';
  let html = `<div class="page">
  <div class="panel">
    <div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">
      <strong class="serif" style="font-size:15px">${run ? "最近一次运行：" + fmtTs(run.ts) + `（${run.count} 条）` : "还没有运行过雷达"}</strong>
      <span style="flex:1"></span>
      <button class="btn primary" id="run-radar">立即运行</button>
    </div>
    <hr class="thin">
    <div style="font-size:13px;line-height:2">
      <div>兴趣画像 v${esc(String(prof.version))}：${chips(prof.keywords.slice(0, 12))}</div>
      <div>固定关注：${chips(prof.pinned)}　近期升温：${chips(drift.rising)}</div>
      ${prof.blacklist?.length ? `<div style="color:var(--ink-3)">屏蔽词：${chips(prof.blacklist)}</div>` : ""}
    </div>
  </div>`;
  if ((ups.updates || []).length) {
    html += `<div class="panel"><h3>版本更新（arXiv 新版）</h3>`;
    for (const u of ups.updates) {
      html += `<div class="radar-item">
        <div>${u.title ? `<a class="radar-title" href="${u.source_id ? "#/sources/" + esc(u.source_id) : "#"}">${esc(u.title)}</a>` : '<span class="radar-title">（论文）</span>'}</div>
        <div class="radar-meta">${fmtTs(u.ts)}</div>
        <div class="tldr">${esc(u.tldr)}</div>
        ${u.why_you ? `<div class="why">${esc(u.why_you)}</div>` : ""}
      </div>`;
    }
    html += `</div>`;
  }
  html += `<div class="panel"><h3>今日推荐</h3>`;
  if (!items.length) {
    html += `<div class="empty">雷达还没发现东西。<br><div class="act"><button class="btn primary" id="run-radar-2">运行一次（抓取 arXiv 并生成摘要）</button></div></div>`;
  }
  for (const it of items) {
    html += `<div class="radar-item" data-rec="${it.id}" data-pdf="${esc(it.pdf_url || "")}">
      <div><span class="radar-score">${it.score}</span><a class="radar-title" href="${esc(it.url || "#")}" target="_blank" rel="noopener">${esc(it.title || "（无标题）")}</a></div>
      <div class="radar-meta">${esc(it.authors || "")}　·　${esc(it.published || "")}　·　${fmtTs(it.ts)}　${it.status !== "pushed" ? `<span class="tag acc">${esc(it.status)}</span>` : ""}</div>
      ${it.tldr ? `<div class="tldr">${esc(it.tldr)}</div>` : ""}
      ${it.why_you ? `<div class="why">为什么推给你：${esc(it.why_you)}</div>` : ""}
      <div class="fb-row">
        <button class="btn mini" data-ask>问答</button>
        ${it.ingested === "ready" || it.ingested === "parsing"
          ? `<button class="btn mini" disabled title="${it.ingested === "parsing" ? "入库任务进行中" : "该论文已在资料库中"}">${it.ingested === "parsing" ? "入库中…" : "已入库"}</button>`
          : `<button class="btn mini" data-ingest>入库</button>`}
        ${it.status === "ignored" || it.status === "blacklisted"
          ? `<button class="btn mini danger" disabled title="已标记忽略">已忽略</button>`
          : `<button class="btn mini danger" data-fb="ignored">忽略</button>`}
      </div>
      <div class="ask-box" hidden>
        <div class="ask-msgs"></div>
        <div class="ask-in">
          <input type="text" placeholder="追问这篇论文…（入库后也能答全文细节）">
          <button class="btn mini primary" data-ask-send>发送</button>
        </div>
      </div>
    </div>`;
  }
  html += `</div><div class="panel"><details class="blk"><summary>历史推荐记录</summary><div id="hist"></div></details></div></div>`;
  $("#view").innerHTML = html;

  const doRun = async () => {
    toast("雷达运行中…");
    const r = await api("/api/digest/run", { method: "POST" });
    watchJob(r.job_id, () => route());
  };
  $("#run-radar")?.addEventListener("click", doRun);
  $("#run-radar-2")?.addEventListener("click", doRun);

  $$("#view [data-fb]").forEach((b) => b.addEventListener("click", async () => {
    const rec = b.closest("[data-rec]").dataset.rec;
    try {
      await api("/api/digest/feedback", { method: "POST", body: { rec_id: rec, status: b.dataset.fb } });
      toast("已标记忽略");
      route();
    } catch (e) { toast(e.message, true); }
  }));
  $$("#view [data-ingest]").forEach((b) => b.addEventListener("click", async () => {
    const item = b.closest("[data-rec]");
    const aid = (item.dataset.pdf || "").match(/(\d{4}\.\d{4,5})/)?.[1];
    if (!aid) { toast("该来源没有 arXiv 编号，无法自动入库", true); return; }
    b.disabled = true; b.textContent = "入库中…";
    try {
      const r = await api("/api/sources/arxiv", { method: "POST", body: { arxiv_id: aid } });
      toast(r.duplicate_of ? `重复：已存在 ${r.duplicate_of}` : r.retried ? "上次入库失败，已发起重试" : "已开始入库");
      if (r.job_id) watchJob(r.job_id, () => route(), () => { b.disabled = false; b.textContent = "入库"; });
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "入库"; }
  }));
  // 论文多轮问答：会话在服务端按推荐持久化，打开时恢复历史，入库后后续轮次自动可用全文
  $$("#view [data-ask]").forEach((b) => {
    const item = b.closest("[data-rec]");
    const rec = item.dataset.rec;
    const box = item.querySelector(".ask-box");
    const msgs = box.querySelector(".ask-msgs");
    const input = box.querySelector("input");
    const sendBtn = box.querySelector("[data-ask-send]");

    const bubble = (role, text) => {
      const d = document.createElement("div");
      d.className = "ask-msg " + role;
      // assistant 消息渲染 markdown（与笔记预览同一渲染器）；用户消息按纯文本
      d.innerHTML = role === "assistant" ? mdToHtml(text) : esc(text);
      msgs.appendChild(d);
      msgs.scrollTop = msgs.scrollHeight;
      return d;
    };
    let opened = false, busy = false;

    b.addEventListener("click", async () => {
      box.hidden = !box.hidden;
      if (box.hidden) return;
      if (!opened) {
        opened = true;
        try {
          const s = await api(`/api/digest/${rec}/ask`);
          if (s.messages?.length) for (const m of s.messages) bubble(m.role, m.content);
        } catch { /* 无历史则从空会话开始 */ }
      }
      input.focus();
    });
    const send = async () => {
      const q = input.value.trim();
      if (!q || busy) return;
      busy = true; sendBtn.disabled = true; input.value = "";
      bubble("user", q);
      const pend = bubble("assistant", "思考中…");
      try {
        const r = await api(`/api/digest/${rec}/ask`, { method: "POST", body: { question: q } });
        pend.textContent = r.answer || "（无回答）";
      } catch (e) {
        pend.textContent = "出错：" + e.message;
      }
      busy = false; sendBtn.disabled = false;
      input.focus();
    };
    sendBtn.addEventListener("click", send);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  });

  (async () => {
    const h = await api("/api/digest/history?limit=30");
    $("#hist").innerHTML = h.items.length
      ? `<table class="tbl"><tr><th>时间</th><th>标题</th><th>状态</th><th>分</th></tr>` +
        h.items.map((x) => `<tr><td class="mono" style="font-size:11px">${fmtTs(x.ts)}</td><td>${esc(x.title)}</td><td><span class="tag">${esc(x.status)}</span></td><td class="mono">${x.score}</td></tr>`).join("") + "</table>"
      : '<div class="empty">暂无记录</div>';
  })();
}

/* ================= 来源 ================= */

async function viewSources() {
  const d = await api("/api/sources?limit=200");
  const rows = d.sources || [];
  let html = `<div class="page">
  <div class="grid3" style="margin-bottom:14px">
    <div class="panel" style="margin:0">
      <h3>上传文件</h3>
      <div class="drop" id="drop">拖入 PDF / PPTX / MD / TXT，或点击选择<br><span style="font-size:11px">文件保留在本地 raw/ 目录</span></div>
      <input type="file" id="file-in" multiple class="hidden">
    </div>
    <div class="panel" style="margin:0">
      <h3>添加网页</h3>
      <label class="f">URL（PDF 或网页）</label>
      <input type="text" id="url-in" placeholder="https://…" style="width:100%">
      <div style="margin-top:10px"><button class="btn primary" id="url-go">抓取并入库</button></div>
    </div>
    <div class="panel" style="margin:0">
      <h3>arXiv</h3>
      <label class="f">arXiv ID（可多个，逗号分隔）</label>
      <input type="text" id="ax-in" placeholder="2401.12345" style="width:100%">
      <div style="margin-top:10px"><button class="btn primary" id="ax-go">获取并入库</button></div>
    </div>
  </div>
  <div class="panel" style="padding:10px 14px;display:flex;gap:10px;align-items:center">
    <input type="text" id="src-q" placeholder="搜索标题 / 作者…" style="flex:1">
    <span id="src-count" style="color:var(--ink-3);font-size:12px"></span>
  </div>
  <div class="panel" style="padding:6px 10px">
    <table class="tbl" id="src-tbl">
      <thead><tr><th>标题</th><th style="width:60px">类型</th><th style="width:60px">状态</th><th style="width:50px">片段</th><th style="width:150px">分类</th><th style="width:70px"></th></tr></thead>
      <tbody></tbody>
    </table>
  </div></div>`;
  $("#view").innerHTML = html;

  const drop = $("#drop"), fin = $("#file-in");
  drop.addEventListener("click", () => fin.click());
  ["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => uploadFiles([...e.dataTransfer.files]));
  fin.addEventListener("change", () => uploadFiles([...fin.files]));

  async function uploadFiles(files) {
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f);
      try {
        const r = await api("/api/sources/upload", { method: "POST", body: fd });
        toast(r.duplicate_of ? `重复：与 ${r.duplicate_of} 重复` : `已接收 ${f.name}，开始处理`);
        if (r.job_id) watchJob(r.job_id, () => route());
      } catch (e) { toast(`${f.name}: ${e.message}`, true); }
    }
    route();
  }

  const renderTable = (rows) => {
    $("#src-count").textContent = rows.length + " 个来源";
    $("#src-tbl tbody").innerHTML = rows.map((s) => `<tr class="click" data-id="${s.id}">
      <td><a href="#/sources/${s.id}" style="color:var(--ink);font-weight:500">${esc(s.title || s.id)}</a>
        ${s.external_id ? `<div class="mono" style="font-size:10.5px;color:var(--ink-3)">${esc(s.external_id)}</div>` : ""}</td>
      <td>${esc(s.type)}</td>
      <td>${s.status === "ready" ? '<span class="tag acc">ready</span>' : `<span class="tag">${esc(s.status)}</span>`}</td>
      <td class="mono">${s.n_segments}</td>
      <td>${(s.categories || []).map((c) => `<span class="tag">${esc(c)}</span>`).join("") || ""}</td>
      <td style="text-align:right"><a href="#/sources/${s.id}">详情</a></td>
    </tr>`).join("") || `<tr><td colspan="6"><div class="empty">还没有来源。从上方上传、粘贴 URL 或输入 arXiv ID 开始。</div></td></tr>`;
    $$("#src-tbl tr.click").forEach((tr) => (tr.onclick = () => (location.hash = "#/sources/" + tr.dataset.id)));
  };

  $("#url-go").onclick = async () => {
    const url = $("#url-in").value.trim();
    if (!url) return;
    try {
      const r = await api("/api/sources/url", { method: "POST", body: { url } });
      toast(r.duplicate_of ? `重复：与 ${r.duplicate_of} 重复` : "已开始抓取并入库");
      if (r.job_id) watchJob(r.job_id, () => route());
      route();
    } catch (e) { toast(e.message, true); }
  };
  $("#ax-go").onclick = async () => {
    const ids = $("#ax-in").value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!ids.length) return;
    for (const id of ids) {
      try {
        const r = await api("/api/sources/arxiv", { method: "POST", body: { arxiv_id: id } });
        toast(r.duplicate_of ? `重复：与 ${r.duplicate_of} 重复` : `${id} 开始入库`);
        if (r.job_id) watchJob(r.job_id, () => route());
      } catch (e) { toast(`${id}: ${e.message}`, true); }
    }
    route();
  };

  let qt;
  $("#src-q").addEventListener("input", (e) => {
    clearTimeout(qt);
    qt = setTimeout(async () => {
      const d2 = await api("/api/sources?q=" + encodeURIComponent(e.target.value) + "&limit=200");
      renderTable(d2.sources || []);
    }, 300);
  });
  renderTable(rows);
}

async function viewSourceDetail(id, q) {
  const s = await api("/api/sources/" + id);
  const seg = q.get("seg");
  const segs = (await api(`/api/sources/${id}/segments?limit=500`)).segments;
  const bib = (await api(`/api/sources/${id}/bibtex`)).bibtex;
  const hls = (await api(`/api/sources/${id}/highlights`).catch(() => ({ highlights: [] }))).highlights || [];
  const hlSeqs = new Set(hls.map((h) => h.seq).filter((x) => x != null && x >= 0));
  const viewPdfOk =
    (s.files || []).length > 0 &&
    (s.type === "paper" || s.type === "pdf" || (s.files || []).some((f) => /\.pdf$/i.test(f.filename || "")));
  const html = `<div class="page page-narrow">
  <div class="note-bar"><a href="#/sources" class="btn mini">← 来源列表</a>
    <button class="btn mini" id="dl">下载原件</button>
    ${viewPdfOk ? '<button class="btn" id="btn-viewpdf">查看原件</button>' : ""}
    <button class="btn mini" id="copy-bib">复制 BibTeX</button>
    ${s.note ? `<a class="btn mini" href="#/notes/${s.note.id}">打开笔记</a>` : `<a class="btn mini" href="#/notes?new=1&src=${s.id}">建笔记</a>`}
    <span class="spacer"></span>
    ${s.status === "failed" ? '<button class="btn mini" id="retry-src" title="上次入库失败，重跑分段/笔记/分类（复用已有片段与笔记）">重试入库</button>' : ""}
    <button class="btn mini danger" id="del-src">删除来源</button>
  </div>
  <h2 class="serif" style="margin:4px 0 10px">${esc(s.title || s.id)}</h2>
  <dl class="kv" style="margin-bottom:16px">
    <dt>类型</dt><dd>${esc(s.type)}</dd>
    <dt>状态</dt><dd>${esc(s.status)}</dd>
    <dt>作者</dt><dd>${esc(s.authors || "")}</dd>
    <dt>外部 ID</dt><dd class="mono">${esc(s.external_id || "")}</dd>
    <dt>URL</dt><dd>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url)}</a>` : ""}</dd>
    <dt>入库时间</dt><dd>${fmtTs(s.created_at)}</dd>
    <dt>片段数</dt><dd>${s.n_segments}</dd>
  </dl>
  <div class="panel"><h3>BibTeX</h3><pre class="blob" id="bib-box">${esc(bib || "（无）")}</pre></div>
  <div class="panel"><h3>片段（${segs.length}）</h3><div id="segs">
    ${segs.map((g) => `<div class="seg${hlSeqs.has(g.seq) ? " hl" : ""}" id="seg-${g.seq}">
      <div class="loc">[${g.seq}] ${esc(g.heading_path || g.kind)}${g.locator ? " · " + esc(fmtLoc(g.locator)) : ""}
        <span class="seg-ops">
          <button class="btn mini" data-hl="${g.seq}" title="高亮/取消高亮此片段">${hlSeqs.has(g.seq) ? "★ 已高亮" : "☆ 高亮"}</button>
          <button class="btn mini" data-tr="${g.seq}" title="翻译此片段（术语进 glossary 缓存）">译</button>
          <button class="btn mini" data-edit="${g.seq}" title="编辑此片段文本（保存后重嵌入）">编辑</button>
        </span></div>
      <div>${esc(g.text)}</div>
      <div class="tr-out" id="tr-${g.seq}"></div>
    </div>`).join("") || '<div class="empty">无片段</div>'}
  </div></div></div>`;
  $("#view").innerHTML = html;
  const lastFile = (s.files || []).slice(-1)[0];
  $("#dl").onclick = () => downloadBlob(`/api/sources/${id}/file`, lastFile?.filename || "file");
  if (viewPdfOk) {
    $("#btn-viewpdf").onclick = () => {
      let url = `/api/sources/${id}/file?inline=1` + (TOKEN ? `&token=${encodeURIComponent(TOKEN)}` : "");
      if (seg) {
        const g = segs.find((x) => String(x.seq) === String(seg));
        let loc = g ? g.locator : null;
        try { loc = typeof loc === "string" ? JSON.parse(loc || "{}") : loc; } catch { loc = null; }
        if (loc && loc.page != null) url += "#page=" + String(loc.page);
      }
      openModal("查看原件", `<iframe src="${url}" style="width:100%;height:75vh;border:1px solid var(--line);border-radius:8px" allowfullscreen></iframe>`);
    };
  }
  $("#copy-bib").onclick = () => { navigator.clipboard.writeText(bib); toast("BibTeX 已复制"); };
  $$("#view [data-hl]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try {
      const r = await api(`/api/sources/${id}/highlights`, { method: "POST", body: { seq: Number(b.dataset.hl) } });
      toast(r.highlighted ? "已高亮" : "已取消高亮");
      route();
    } catch (e) { toast(e.message, true); b.disabled = false; }
  }));
  $$("#view [data-tr]").forEach((b) => (b.onclick = async () => {
    const seq = b.dataset.tr;
    const g = segs.find((x) => String(x.seq) === seq);
    const out = $("#tr-" + seq);
    out.innerHTML = '<span style="color:var(--ink-3);font-size:12px">翻译中…</span>';
    try {
      const r = await api("/api/sources/translate", { method: "POST", body: { text: (g?.text || "").slice(0, 400) } });
      out.innerHTML = `<div class="tr-box">${esc(r.zh)}${r.cached ? ' <span class="tag">术语表</span>' : ""}</div>`;
    } catch (e) { out.innerHTML = `<span style="color:var(--danger);font-size:12px">${esc(e.message)}</span>`; }
  }));
  $$("#view [data-edit]").forEach((b) => (b.onclick = () => {
    const seq = b.dataset.edit;
    const g = segs.find((x) => String(x.seq) === seq);
    if (!g) return;
    const m = openModal("编辑片段 [" + seq + "]",
      `<textarea id="seg-edit" style="width:100%;min-height:180px;font:13px/1.6 ui-monospace,monospace">${esc(g.text)}</textarea>`,
      '<button class="btn" data-cancel2>取消</button><button class="btn primary" data-save2>保存</button>');
    m.root.querySelector("[data-cancel2]").onclick = m.close;
    m.root.querySelector("[data-save2]").onclick = async () => {
      const text = m.root.querySelector("#seg-edit").value;
      if (!text.trim()) { toast("片段文本不能为空", true); return; }
      try {
        await api("/api/sources/" + id + "/segments/" + seq, { method: "PUT", body: { text } });
        toast("片段已更新（重嵌入）");
        m.close();
        route();
      } catch (e) { toast(e.message, true); }
    };
  }));
  $("#del-src").onclick = () => confirmModal(`删除来源 ${s.title || s.id}？原始文件保留，片段与向量将删除。`, async () => {
    await api("/api/sources/" + id, { method: "DELETE" });
    toast("已删除");
    location.hash = "#/sources";
  }, "删除");
  $("#retry-src")?.addEventListener("click", async () => {
    const b = $("#retry-src");
    b.disabled = true; b.textContent = "重试中…";
    try {
      const r = await api("/api/sources/" + id + "/retry", { method: "POST" });
      toast("已发起重试入库");
      if (r.job_id) watchJob(r.job_id, () => route(), () => { b.disabled = false; b.textContent = "重试入库"; });
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "重试入库"; }
  });
  if (seg) {
    const el = $("#seg-" + seg);
    if (el) { el.classList.add("hit", "flash"); el.scrollIntoView({ block: "center" }); }
  }
}

/* ================= 笔记 ================= */

async function viewNotes(qs) {
  const [d, srcs, cats] = await Promise.all([
    api("/api/notes?limit=200"),
    api("/api/sources?limit=200"),
    api("/api/categories/tree"),
  ]);
  const preSrc = qs.get("src") || "";
  const srcOpts = (srcs.sources || []).map((s) => `<option value="${s.id}" ${s.id === preSrc ? "selected" : ""}>${esc((s.title || s.id).slice(0, 40))}</option>`).join("");
  const fmtSize = (n) => (!n && n !== 0 ? "" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
  // 按分类树分组（与插件面板同形状）：每级可展开/收起，默认全部收起
  const knownCats = new Set();
  (function walk(nodes) {
    for (const node of nodes || []) {
      knownCats.add(node.id);
      walk(node.children);
    }
  })(cats.tree);
  const byCat = {};
  const uncategorized = [];
  for (const n of d.notes || []) {
    if (n.category_id && knownCats.has(n.category_id)) (byCat[n.category_id] ??= []).push(n);
    else uncategorized.push(n); // 未设分类 / 指向已删分类 → 兜底
  }
  const expanded = new Set(); // 已展开的分类（含 UNCAT）；空 = 全收起
  const openFiles = new Set(); // 展开文件行的笔记
  const UNCAT = "__uncat__";
  const noteRow = (n) => {
    const files = n.files || [];
    const dir = String(n.md_path || "").split("/")[1] || "";
    const open = openFiles.has(n.id);
    return `<tr class="click" data-id="${n.id}">
    <td><a href="#/notes/${n.id}" style="color:var(--ink);font-weight:500" class="serif">${esc(n.title || n.id)}</a>
      <div style="font-size:11px;color:var(--ink-3)">${files.length ? `<a href="#" data-files="${n.id}">${open ? "▾" : "▸"} ${files.length} 个文件</a> · ` : ""}${(n.source_ids || []).length} 个来源</div></td>
    <td>${esc(n.status)}</td><td>${fmtTs(n.updated_at)}</td>
    <td style="text-align:right"><a href="#/notes/${n.id}">编辑</a></td>
  </tr>
  ${files.length ? `<tr class="files" data-for="${n.id}" ${open ? "" : "hidden"}>
    <td colspan="4" style="background:#f4f6ef;border-bottom:1px solid var(--line-2)">
      ${files.map((f) => `<a href="/api/notes/file?path=${encodeURIComponent(dir + "/" + f.name)}" target="_blank" style="margin-right:14px;white-space:nowrap">${f.kind === "note" ? "📝 " : ""}${esc(f.name)} <span style="color:var(--ink-3)">${fmtSize(f.size)}</span></a>`).join("")}
    </td>
  </tr>` : ""}`;
  };
  const catHead = (id, name, depth, count) =>
    `<tr class="cat-head" data-cat="${id}" style="cursor:pointer" title="点击展开/收起">
      <td colspan="4" style="background:#eef1e8;font-weight:600;font-size:12.5px;padding-top:6px;padding-bottom:6px;padding-left:${8 + depth * 14}px;white-space:nowrap">
        <span style="display:inline-block;width:14px;color:var(--ink-3)">${expanded.has(id) ? "▾" : "▸"}</span>
        📁 ${esc(name)} <span style="color:var(--ink-3);font-weight:400;font-size:12px">· ${count ? count + " 篇" : "暂无笔记"}</span>
      </td></tr>`;
  const renderBody = () => {
    const rows = [];
    const walk = (nodes, depth) => {
      for (const node of nodes || []) {
        const list = byCat[node.id] || [];
        rows.push(catHead(node.id, node.name, depth, list.length));
        if (expanded.has(node.id)) {
          list.forEach((n) => rows.push(noteRow(n)));
          walk(node.children, depth + 1); // 子分类仅在父级展开时渲染
        }
      }
    };
    walk(cats.tree, 0);
    if (uncategorized.length) {
      rows.push(catHead(UNCAT, "未分类", 0, uncategorized.length));
      if (expanded.has(UNCAT)) uncategorized.forEach((n) => rows.push(noteRow(n)));
    }
    return (
      rows.join("") ||
      `<tr><td colspan="4"><div class="empty">还没有笔记。新建一条，或先入库一个来源。</div></td></tr>`
    );
  };
  const html = `<div class="page">
  <div class="panel">
    <h3>新建笔记</h3>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <input type="text" id="n-title" placeholder="笔记标题" style="flex:1;min-width:200px">
      <select id="n-src" multiple size="3" style="flex:1;min-width:200px">${srcOpts}</select>
      <button class="btn primary" id="n-go">生成笔记</button>
    </div>
    <div style="font-size:12px;color:var(--ink-3);margin-top:8px">不选来源也可以建空白笔记；生成走 AI（未配置 API 时为 mock 占位内容）。</div>
  </div>
  <div class="panel" style="padding:6px 10px">
    <table class="tbl">
      <tr><th>标题</th><th style="width:70px">状态</th><th style="width:110px">更新时间</th><th style="width:90px"></th></tr>
      <tbody id="catBody">${renderBody()}</tbody>
    </table>
  </div></div>`;
  $("#view").innerHTML = html;
  $("#n-go").onclick = async () => {
    const title = $("#n-title").value.trim();
    const sids = [...$$("#n-src option:checked")].map((o) => o.value);
    try {
      const r = await api("/api/notes", { method: "POST", body: { title, source_ids: sids } });
      location.hash = "#/notes/" + r.note_id;
    } catch (e) { toast(e.message, true); }
  };
  // 事件委托：分类行展开/收起、笔记行跳转、文件行展开/收起（重渲染后无需重绑）
  $("#view table").onclick = (e) => {
    const head = e.target.closest("tr.cat-head");
    if (head) {
      const id = head.dataset.cat;
      if (expanded.has(id)) expanded.delete(id);
      else expanded.add(id);
      $("#catBody").innerHTML = renderBody();
      return;
    }
    const fa = e.target.closest("a[data-files]");
    if (fa) {
      e.preventDefault();
      const id = fa.dataset.files;
      if (openFiles.has(id)) openFiles.delete(id);
      else openFiles.add(id);
      $("#catBody").innerHTML = renderBody();
      return;
    }
    const row = e.target.closest("tr.click");
    if (row && !e.target.closest("a")) location.hash = "#/notes/" + row.dataset.id;
  };
}

const noteState = { id: null, md: "" };
let _beforeUnloadBound = false;
function _onBeforeUnload(e) {
  const ta = document.querySelector("#md-editor");
  if (!ta || ta.value === noteState.md) return;
  e.preventDefault();
  e.returnValue = "有未保存的笔记修改";
}

async function viewNote(id, qs = new URLSearchParams()) {
  const d = await api("/api/notes/" + id);
  const cats = await api("/api/categories/tree");
  noteState.id = id;
  noteState.md = d.md;
  const flatCats = [];
  (function walk(nodes, depth) { for (const c of nodes || []) { flatCats.push({ ...c, depth }); walk(c.children, depth + 1); } })(cats.tree, 0);
  const curCat = (d.frontmatter.category || "");
  const html = `<div class="page" style="max-width:1500px">
  <div class="note-bar">
    <input class="note-title-input" id="nt" value="${esc(d.frontmatter.title || "")}">
    <span class="spacer"></span>
    <label style="font-size:12.5px;color:var(--ink-2)">分类
      <select id="nt-cat"><option value="">（未分类）</option>
      ${flatCats.map((c) => `<option value="${c.id}" ${c.id === curCat ? "selected" : ""}>${"　".repeat(c.depth)}${esc(c.name)}</option>`).join("")}
      </select></label>
    <select id="nt-view"><option value="split">分屏</option><option value="edit">仅编辑</option><option value="prev">仅预览</option></select>
    <button class="btn" id="btn-versions">版本</button>
    <button class="btn" id="btn-add-src">加来源</button>
    <button class="btn" id="btn-regen-all">重写全文</button>
    <button class="btn primary" id="btn-save">保存</button>
  </div>
  <div class="editor-wrap" id="edwrap">
    <textarea id="md-editor" spellcheck="false"></textarea>
    <div class="preview"><div class="doc" id="prev"></div></div>
  </div>
  <div style="margin-top:10px;font-size:12px;color:var(--ink-3)">
    左侧是文件原文（你写的任何内容都会被逐字节保留），右侧绿底区块是 AI 生成的“自动区”——点「重写」只会替换该块，其余内容不动。
    <span id="dirty-flag" style="color:var(--warn)"></span>
  </div></div>`;
  $("#view").innerHTML = html;

  const ta = $("#md-editor"), prev = $("#prev");
  ta.value = d.md;
  const render = () => {
    prev.innerHTML = renderNote(ta.value, (d.sections || []).map((s) => s.id));
    const dirty = ta.value !== noteState.md;
    $("#dirty-flag").textContent = dirty ? "（未保存）" : "";
    if (dirty && !_beforeUnloadBound) { window.addEventListener("beforeunload", _onBeforeUnload); _beforeUnloadBound = true; }
    else if (!dirty && _beforeUnloadBound) { window.removeEventListener("beforeunload", _onBeforeUnload); _beforeUnloadBound = false; }
  };
  render();
  const targetSection = qs.get("section");
  if (targetSection) setTimeout(() => document.querySelector(`#note-section-${CSS.escape(targetSection)}`)?.scrollIntoView({ block: "center" }), 0);
  ta.addEventListener("input", render);

  $("#nt-view").onchange = (e) => {
    const w = $("#edwrap");
    w.classList.toggle("single", e.target.value !== "split");
    ta.style.display = e.target.value === "prev" ? "none" : "";
    prev.parentElement.style.display = e.target.value === "edit" ? "none" : "";
  };
  $("#nt").addEventListener("change", (e) => {
    ta.value = setFM(ta.value, "title", e.target.value.trim() || "未命名笔记");
    render();
  });
  $("#nt-cat").onchange = async (e) => {
    const to = e.target.value;
    if (to === curCat) return;
    try {
      await api("/api/categories/items/move", { method: "POST", body: { item_kind: "note", item_id: id, from_cat: curCat, to_cat: to } });
      ta.value = setFM(ta.value, "category", to);
      render();
      toast("分类已更新，保存后生效");
    } catch (e2) { toast(e2.message, true); }
  };

  $("#btn-save").onclick = async () => {
    try {
      await api("/api/notes/" + id, { method: "PUT", body: { md: ta.value } });
      noteState.md = ta.value;
      render();
      toast("已保存");
    } catch (e) { toast(e.message, true); }
  };

  prev.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-regen]");
    if (!b) return;
    await regen(id, ta.value, b.dataset.regen);
  });
  $("#btn-regen-all").onclick = () => regen(id, ta.value, "");

  $("#btn-versions").onclick = async () => {
    const vs = (await api(`/api/notes/${id}/versions`)).versions || [];
    const m = openModal("版本历史", `<table class="tbl"><tr><th>#</th><th>来源</th><th>时间</th><th>长度</th><th></th></tr>
      ${[...vs].reverse().map((v) => `<tr><td class="mono">${v.rev}</td><td>${v.actor}</td><td>${fmtTs(v.ts)}</td><td class="mono">${v.len}</td>
      <td style="text-align:right"><button class="btn mini" data-rev="${v.rev}">查看</button></td></tr>`).join("") || `<tr><td colspan=5><div class=empty>无版本</div></td></tr>`}</table>`);
    m.root.querySelectorAll("[data-rev]").forEach((b) => b.onclick = async () => {
      const v = await api(`/api/notes/${id}/versions/${b.dataset.rev}`);
      const m2 = openModal(`版本 ${v.rev}（${v.actor}，${fmtTs(v.ts)}）`,
        `<pre class="blob" style="max-height:52vh;white-space:pre-wrap">${esc(v.content)}</pre>`,
        `<button class="btn" data-no>关闭</button><button class="btn primary" data-restore>恢复此版本</button>`);
      m2.root.querySelector("[data-no]").onclick = m2.close;
      m2.root.querySelector("[data-restore]").onclick = async () => {
        ta.value = v.content;
        render();
        m2.close();
        toast("已载入旧版本到编辑器，记得点「保存」");
      };
    });
  };

  $("#btn-add-src").onclick = async () => {
    const srcs = (await api("/api/sources?limit=200")).sources || [];
    const cur = new Set(splitFrontmatter(ta.value).meta.source_ids || []);
    const m = openModal("给这条笔记添加来源",
      `<div style="max-height:50vh;overflow:auto">${srcs.map((s) =>
        `<label style="display:flex;gap:8px;padding:5px 0;font-size:13px;cursor:pointer">
          <input type="checkbox" class="addsrc" value="${s.id}" ${cur.has(s.id) ? "" : "checked"}> ${esc((s.title || s.id).slice(0, 60))}
          ${cur.has(s.id) ? '<span class="tag acc">已在</span>' : ""}</label>`).join("")}</div>`,
      `<button class="btn" data-no>取消</button><button class="btn primary" data-ok>合并并重写</button>`);
    m.root.querySelector("[data-no]").onclick = m.close;
    m.root.querySelector("[data-ok]").onclick = async () => {
      const picks = [...m.root.querySelectorAll(".addsrc:checked")].map((c) => c.value);
      m.close();
      for (const sid of picks) {
        if (cur.has(sid)) continue;
        try {
          await api(`/api/notes/${id}/add-source`, { method: "POST", body: { source_id: sid } });
        } catch (e) { toast(e.message, true); return; }
      }
      toast("已合并来源并重写自动区");
      route();
    };
  };

  async function regen(nid, md, key) {
    toast(key ? `正在重写「${AUTO_LABELS[key]}」…` : "正在重写全文…");
    let r;
    try {
      r = await api(`/api/notes/${nid}/regenerate`, { method: "POST", body: { key } });
    } catch (e) { toast(e.message, true); return; }
    const m = openModal(
      `重写候选${key ? "：" + AUTO_LABELS[key] : "（全文自动区）"}`,
      `<div style="margin-bottom:8px" class="${r.user_preserved ? "preserve-ok" : "preserve-warn"}">
        ${r.user_preserved ? "✓ 你的手写内容逐字节保留" : "⚠ 检测到用户区内容会变化，请仔细核对"}</div>
       <div class="diff">${diffHtml(r.diff) || '<div class="empty">无变化</div>'}</div>`,
      `<button class="btn" data-no>取消</button><button class="btn primary" data-ok>应用</button>`);
    m.root.querySelector("[data-no]").onclick = m.close;
    m.root.querySelector("[data-ok]").onclick = async () => {
      try {
        await api(`/api/notes/${nid}/regenerate/apply`, { method: "POST", body: { md: r.new_md } });
        m.close();
        ta.value = r.new_md;
        noteState.md = r.new_md;
        render();
        prev.querySelector(`.ablock[data-key="${key || "overview"}"]`)?.classList.add("flash");
        toast("已应用重写");
      } catch (e) { toast(e.message, true); }
    };
  }
}

