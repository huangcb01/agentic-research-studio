/* Agentic KB — 零构建前端（原生 JS，单文件）
   路由：hash（#/radar #/sources #/sources/:id #/notes #/notes/:id #/cats #/qa #/settings） */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtTs = (t) => (t || "").replace("T", " ").slice(0, 16);
const fmtLoc = (loc) => {
  try {
    const o = typeof loc === "string" ? JSON.parse(loc || "{}") : loc;
    return Object.entries(o).map(([k, v]) => `${k}=${v}`).join(" ");
  } catch { return String(loc).slice(0, 40); }
};
function citeChip(c) {
  const sid = c.source_id || "";
  const seq = c.seq ?? (String(c.segment_id || "").split("-").pop() || "");
  const tip = c.quote || c.text || "";
  return `<a class="cite" href="#/sources/${esc(sid)}?seg=${esc(seq)}" title="${esc(tip.slice(0, 120))}">[${esc(String(sid).slice(4, 10))}#${esc(seq)}]</a>`;
}

const AUTO_LABELS = {
  overview: "概述", points: "核心要点", method: "方法与结构", results: "关键数据与结论",
  terms: "术语", connections: "与已有知识的联系", open_questions: "遗留问题",
};

let TOKEN = localStorage.getItem("kb_token") || "";
let HEALTH = null;

/* ================= API ================= */

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (TOKEN) headers["Authorization"] = "Bearer " + TOKEN;
  let body = opts.body;
  if (body && typeof body !== "string" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const r = await fetch(path, { ...opts, headers, body });
  if (r.status === 401) {
    showLogin();
    throw new Error("未授权");
  }
  const ct = r.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || JSON.stringify(j) || r.statusText);
    return j;
  }
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  return r;
}

async function downloadBlob(path, filename, method = "GET", body) {
  const r = await api(path, method === "POST" ? { method, body } : {});
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

function toast(msg, isErr = false) {
  const d = document.createElement("div");
  d.className = "toast" + (isErr ? " err" : "");
  d.textContent = msg;
  $("#toasts").appendChild(d);
  setTimeout(() => d.remove(), 4200);
}

function openModal(title, bodyHtml, footHtml = "") {
  const root = $("#modal-root");
  root.innerHTML = `<div class="modal-mask"><div class="modal">
    <div class="modal-h"><span>${title}</span><button type="button" data-close>×</button></div>
    <div class="modal-b">${bodyHtml}</div>
    ${footHtml ? `<div class="modal-f">${footHtml}</div>` : ""}
  </div></div>`;
  const close = () => (root.innerHTML = "");
  root.querySelector("[data-close]").onclick = close;
  root.querySelector(".modal-mask").addEventListener("click", (e) => {
    if (e.target.classList.contains("modal-mask")) close();
  });
  return { root, close };
}

function confirmModal(msg, onYes, yesLabel = "确定") {
  const m = openModal("确认操作", `<p style="margin:4px 0">${esc(msg)}</p>`,
    `<button class="btn" data-no>取消</button><button class="btn primary" data-yes>${esc(yesLabel)}</button>`);
  m.root.querySelector("[data-no]").onclick = m.close;
  m.root.querySelector("[data-yes]").onclick = () => { m.close(); onYes(); };
}

async function showLogin() {
  TOKEN = "";
  localStorage.removeItem("kb_token");
  $("#login").classList.remove("hidden");
  $("#login-err").textContent = "";
  $("#login-pw").focus();
}

/* ================= 微型 Markdown 渲染（笔记预览用） ================= */

function inlineMd(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/\[(@src:[^\]]+)\]/g, (_m, inner) => {
    const m2 = inner.match(/@src:([A-Za-z0-9_\-]+)#(\d+)/);
    if (m2) return `<a class="cite" href="#/sources/${m2[1]}?seg=${m2[2]}" title="打开来源并定位第 ${m2[2]} 段">${esc(inner)}</a>`;
    return esc("[" + inner + "]");
  });
  s = s.replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s;
}

function mdToHtml(src) {
  const lines = (src || "").replace(/\r\n/g, "\n").split("\n");
  let html = "", i = 0;
  const para = [];
  const flushP = () => {
    if (para.length) { html += `<p>${inlineMd(para.join("<br>"))}</p>`; para.length = 0; }
  };
  while (i < lines.length) {
    const L = lines[i];
    if (/^```/.test(L)) {
      flushP();
      const code = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      i++;
      html += `<pre><code>${esc(code.join("\n"))}</code></pre>`;
      continue;
    }
    if (/^\s*$/.test(L)) { flushP(); i++; continue; }
    const h = L.match(/^(#{1,4})\s+(.*)$/);
    if (h) { flushP(); const n = h[1].length; html += `<h${n}>${inlineMd(h[2])}</h${n}>`; i++; continue; }
    if (/^\s*([-*_])\1{2,}\s*$/.test(L)) { flushP(); html += "<hr class=thin>"; i++; continue; }
    if (/^\s*>/.test(L)) {
      flushP();
      const q = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
      html += `<blockquote>${inlineMd(q.join("<br>"))}</blockquote>`;
      continue;
    }
    if (/^\s*\|/.test(L)) {
      flushP();
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++].trim());
      const cells = (r) => r.replace(/^\||\|$/g, "").split("|").map((c) => inlineMd(c.trim()));
      if (rows.length >= 2) {
        const head = cells(rows[0]);
        html += "<table><tr>" + head.map((c) => `<th>${c}</th>`).join("") + "</tr>";
        for (const r of rows.slice(1)) {
          if (/^\|?[\s:|-]+\|?$/.test(r)) continue;
          html += "<tr>" + cells(r).map((c) => `<td>${c}</td>`).join("") + "</tr>";
        }
        html += "</table>";
      }
      continue;
    }
    const ul = L.match(/^\s*[-*]\s+(.*)$/);
    const ol = L.match(/^\s*\d+[.、)]\s+(.*)$/);
    if (ul || ol) {
      flushP();
      const tag = ul ? "ul" : "ol";
      const items = [];
      while (i < lines.length) {
        const m2 = lines[i].match(/^\s*[-*]\s+(.*)$/) || lines[i].match(/^\s*\d+[.、)]\s+(.*)$/);
        if (!m2) break;
        items.push(`<li>${inlineMd(m2[1])}</li>`);
        i++;
      }
      html += `<${tag}>${items.join("")}</${tag}>`;
      continue;
    }
    para.push(L);
    i++;
  }
  flushP();
  return html;
}

function splitFrontmatter(md) {
  const m = (md || "").match(/^---\n([\s\S]*?)\n---\n?/);
  if (!m) return { meta: {}, body: md || "" };
  const meta = {};
  for (const line of m[1].split("\n")) {
    const i = line.indexOf(":");
    if (i < 0) continue;
    const k = line.slice(0, i).trim();
    let v = line.slice(i + 1).trim();
    if (v.startsWith("[") && v.endsWith("]")) v = v.slice(1, -1).split(",").map((x) => x.trim().replace(/^['"]|['"]$/g, "")).filter(Boolean);
    meta[k] = v;
  }
  return { meta, body: md.slice(m[0].length) };
}

function setFM(md, key, value) {
  const lines = (md || "").split("\n");
  if (!lines.length || lines[0] !== "---") return md;
  const end = lines.indexOf("---", 1);
  if (end < 0) return md;
  const val = Array.isArray(value) ? "[ " + value.join(", ") + " ]" : value;
  let found = false;
  for (let i = 1; i < end; i++) {
    if (lines[i].startsWith(key + ":")) { lines[i] = `${key}: ${val}`; found = true; break; }
  }
  if (!found) lines.splice(end, 0, `${key}: ${val}`);
  return lines.join("\n");
}

function renderNote(md) {
  const { meta, body } = splitFrontmatter(md);
  let html = "";
  const re = /<!--\s*auto:begin:([A-Za-z0-9_]+)\s*-->([\s\S]*?)<!--\s*auto:end:\1\s*-->/g;
  let pos = 0, m;
  while ((m = re.exec(body))) {
    if (m.index > pos) html += mdToHtml(body.slice(pos, m.index));
    html += `<section class="ablock" data-key="${m[1]}">
      <div class="ablock-h"><span class="who">AI · ${esc(AUTO_LABELS[m[1]] || m[1])}</span>
      <button type="button" class="btn mini" data-regen="${m[1]}">重写</button></div>
      <div class="ablock-b">${mdToHtml(m[2].trim())}</div>
    </section>`;
    pos = m.index + m[0].length;
  }
  html += mdToHtml(body.slice(pos));
  return html;
}

function diffHtml(diffText) {
  return (diffText || "").split("\n").map((l) => {
    if (l.startsWith("+++") || l.startsWith("---")) return "";
    if (l.startsWith("@@")) return `<div class="hunk">${esc(l)}</div>`;
    if (l.startsWith("+")) return `<div class="add">${esc(l)}</div>`;
    if (l.startsWith("-")) return `<div class="del">${esc(l)}</div>`;
    return `<div>${esc(l)}</div>`;
  }).join("");
}

/* ================= 路由 ================= */

const TITLES = { radar: "每日雷达", sources: "来源", notes: "笔记", cats: "分类", qa: "问答", research: "深度研究", lint: "体检", settings: "设置" };

async function route() {
  const hash = location.hash || "#/radar";
  const [pathPart, queryPart] = hash.replace(/^#\//, "").split("?");
  const parts = pathPart.split("/");
  const [name, id] = [parts[0] || "radar", parts[1] || ""];
  $$("#nav a").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#/" + name));
  $("#topTitle").textContent = TITLES[name] || "Agentic KB";
  $("#topTitle").classList.remove("serif");
  const v = $("#view");
  v.scrollTop = 0;
  v.innerHTML = '<div class="empty">载入中…</div>';
  renderSideCats();
  try {
    if (name === "radar") await viewRadar();
    else if (name === "sources" && !id) await viewSources();
    else if (name === "sources") await viewSourceDetail(id, new URLSearchParams(queryPart || ""));
    else if (name === "notes" && !id) await viewNotes(new URLSearchParams(queryPart || ""));
    else if (name === "notes") await viewNote(id);
    else if (name === "cats") await viewCats();
    else if (name === "qa") await viewQA();
    else if (name === "research") await viewResearch();
    else if (name === "lint") await viewLint();
    else if (name === "settings") await viewSettings();
    else location.hash = "#/radar";
  } catch (e) {
    if (e.message === "未授权") return;
    v.innerHTML = `<div class="empty">加载失败：${esc(e.message)}<div class="act"><button class="btn" onclick="route()">重试</button></div></div>`;
  }
}
window.route = route;
window.addEventListener("hashchange", route);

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
        <button class="btn mini" data-fb="read">已读</button>
        <button class="btn mini" data-fb="noted">有用，记住</button>
        <button class="btn mini" data-fb="ignored">忽略</button>
        <button class="btn mini danger" data-fb="blacklisted">拉黑关键词</button>
        <button class="btn mini" data-ingest>收入资料库</button>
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
      toast("已记录反馈，画像已更新");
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
      toast(r.duplicate_of ? `重复：已存在 ${r.duplicate_of}` : "已开始入库");
      if (r.job_id) watchJob(r.job_id);
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "收入资料库"; }
  }));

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
  const html = `<div class="page page-narrow">
  <div class="note-bar"><a href="#/sources" class="btn mini">← 来源列表</a>
    <button class="btn mini" id="dl">下载原件</button>
    <button class="btn mini" id="copy-bib">复制 BibTeX</button>
    ${s.note ? `<a class="btn mini" href="#/notes/${s.note.id}">打开笔记</a>` : `<a class="btn mini" href="#/notes?new=1&src=${s.id}">建笔记</a>`}
    <span class="spacer"></span>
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
        </span></div>
      <div>${esc(g.text)}</div>
      <div class="tr-out" id="tr-${g.seq}"></div>
    </div>`).join("") || '<div class="empty">无片段</div>'}
  </div></div></div>`;
  $("#view").innerHTML = html;
  const lastFile = (s.files || []).slice(-1)[0];
  $("#dl").onclick = () => downloadBlob(`/api/sources/${id}/file`, lastFile?.filename || "file");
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
  $("#del-src").onclick = () => confirmModal(`删除来源 ${s.title || s.id}？原始文件保留，片段与向量将删除。`, async () => {
    await api("/api/sources/" + id, { method: "DELETE" });
    toast("已删除");
    location.hash = "#/sources";
  }, "删除");
  if (seg) {
    const el = $("#seg-" + seg);
    if (el) { el.classList.add("hit", "flash"); el.scrollIntoView({ block: "center" }); }
  }
}

/* ================= 笔记 ================= */

async function viewNotes(qs) {
  const [d, srcs] = await Promise.all([api("/api/notes?limit=200"), api("/api/sources?limit=200")]);
  const preSrc = qs.get("src") || "";
  const srcOpts = (srcs.sources || []).map((s) => `<option value="${s.id}" ${s.id === preSrc ? "selected" : ""}>${esc((s.title || s.id).slice(0, 40))}</option>`).join("");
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
      ${(d.notes || []).map((n) => `<tr class="click" data-id="${n.id}">
        <td><a href="#/notes/${n.id}" style="color:var(--ink);font-weight:500" class="serif">${esc(n.title || n.id)}</a>
          <div style="font-size:11px;color:var(--ink-3)">${(n.source_ids || []).length} 个来源</div></td>
        <td>${esc(n.status)}</td><td>${fmtTs(n.updated_at)}</td>
        <td style="text-align:right"><a href="#/notes/${n.id}">编辑</a></td>
      </tr>`).join("") || `<tr><td colspan="4"><div class="empty">还没有笔记。新建一条，或先入库一个来源。</div></td></tr>`}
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
  $$("#view tr.click").forEach((tr) => (tr.onclick = (e) => { if (!e.target.closest("a")) location.hash = "#/notes/" + tr.dataset.id; }));
}

const noteState = { id: null, md: "" };

async function viewNote(id) {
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
    prev.innerHTML = renderNote(ta.value);
    $("#dirty-flag").textContent = ta.value !== noteState.md ? "（未保存）" : "";
  };
  render();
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

/* ================= 分类 ================= */

let catSel = null;

async function viewCats() {
  const d = await api("/api/categories/tree");
  const lockState = {};
  (function walk(ns) { for (const c of ns || []) { lockState[c.id] = !!c.user_locked; walk(c.children); } })(d.tree);
  const renderTree = (nodes, depth) => nodes.map((c) => `
    <li>
      <div class="cat-node ${c.id === catSel ? "on" : ""}" data-id="${c.id}" style="padding-left:${8 + depth * 10}px">
        <span>${c.user_locked ? '<span class="lock">🔒</span>' : ""}${esc(c.name)}</span>
        <span style="color:var(--ink-3);font-size:11px">${c.items.length}</span>
        <span class="ops">
          <button data-op="child" title="新建子分类">＋</button>
          <button data-op="rename" title="重命名">改</button>
          <button data-op="lock" title="锁定/解锁">${c.user_locked ? "解" : "锁"}</button>
          <button data-op="merge" title="并入其他分类">并</button>
        </span>
      </div>
      <ul>${renderTree(c.children, depth + 1)}</ul>
    </li>`).join("");
  const html = `<div class="page">
  <div style="display:flex;gap:8px;margin-bottom:12px">
    <input type="text" id="cat-new" placeholder="新分类名称" style="flex:1">
    <button class="btn primary" id="cat-add">新建</button>
    <button class="btn" id="cat-recluster">重聚类</button>
  </div>
  <div class="cat-wrap">
    <div class="panel cat-tree" style="margin:0"><h3>主题树</h3>
      <ul>${renderTree(d.tree, 0) || ""}</ul>
      ${d.count === 0 ? '<div class="empty">暂无分类。入库后点「重聚类」自动归题，或手动新建。</div>' : ""}
    </div>
    <div class="panel" style="margin:0" id="cat-items"><h3>分类内容</h3><div class="empty">选择左侧分类</div></div>
  </div></div>`;
  $("#view").innerHTML = html;

  const loadItems = async (cid) => {
    catSel = cid;
    const box = $("#cat-items");
    box.innerHTML = '<div class="empty">载入中…</div>';
    const [r, comp] = await Promise.all([
      api("/api/categories/" + cid + "/items"),
      api("/api/compile/" + cid).catch(() => null),
    ]);
    const names = {};
    (function walk(ns) { for (const c of ns || []) { names[c.id] = c.name; walk(c.children); } })(d.tree);
    box.innerHTML = `<h3>分类内容</h3>
      <div style="display:flex;gap:8px;margin-bottom:10px">
        <button class="btn mini" data-compile>📄 编译为 Wiki 页</button>
        ${comp ? `<button class="btn mini" data-view-compile>查看已编译（rev ${comp.rev}）</button>` : ""}
        <span style="font-size:11.5px;color:var(--ink-3);align-self:center">编译产物只读、可重新生成，不影响笔记</span>
      </div>
      ${r.items.map((it) => `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--line);font-size:13px">
        <span class="tag">${it.item_kind}</span>
        <span style="flex:1">${esc(it.source_title || it.note_title || it.item_id)}</span>
        <select data-mv="${it.item_kind}:${it.item_id}"><option value="">移到…</option>
          ${Object.entries(names).map(([k, v]) => `<option value="${k}" ${k === cid ? "disabled" : ""}>${esc(v)}</option>`).join("")}
        </select>
      </div>`).join("") || '<div class="empty">此分类暂无条目</div>'}`;
    box.querySelector("[data-compile]").onclick = async () => {
      toast("编译中…");
      try {
        const rr = await api("/api/compile/" + cid, { method: "POST" });
        watchJob(rr.job_id, () => route());
        route();
      } catch (e) { toast(e.message, true); }
    };
    box.querySelector("[data-view-compile]")?.addEventListener("click", async () => {
      try {
        const c = await api("/api/compile/" + cid);
        openModal(`编译 Wiki（rev ${c.rev} · ${fmtTs(c.ts)}）`, `<div class="doc" style="max-height:60vh;overflow:auto">${mdToHtml(c.md)}</div>`);
      } catch (e) { toast(e.message, true); }
    });
    box.querySelectorAll("[data-mv]").forEach((s) => s.onchange = async () => {
      if (!s.value) return;
      const [kind, iid] = s.dataset.mv.split(":");
      try {
        await api("/api/categories/items/move", { method: "POST", body: { item_kind: kind, item_id: iid, from_cat: cid, to_cat: s.value } });
        toast("已移动");
        route();
      } catch (e) { toast(e.message, true); }
    });
  };

  $$("#view .cat-node").forEach((n) => {
    n.addEventListener("click", (e) => {
      const op = e.target.closest("[data-op]")?.dataset.op;
      const cid = n.dataset.id;
      if (op === "rename") {
        const name = prompt("新名称：");
        if (name) api("/api/categories/" + cid + "/rename", { method: "POST", body: { name } }).then(() => route()).catch((e) => toast(e.message, true));
      } else if (op === "lock") {
        api("/api/categories/" + cid + "/lock", { method: "POST", body: { locked: !lockState[cid] } }).then(() => route()).catch((e) => toast(e.message, true));
      } else if (op === "child") {
        const name = prompt("子分类名称：");
        if (name) api("/api/categories", { method: "POST", body: { name, parent_id: cid } }).then(() => route()).catch((e) => toast(e.message, true));
      } else if (op === "merge") {
        const all = [];
        (function walk(ns) { for (const c of ns || []) { if (c.id !== cid) all.push(c); walk(c.children); } })(d.tree);
        const m = openModal("并入到…", `<select id="merge-into">${all.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>`);
        m.root.querySelector(".modal-f")?.remove();
        const f = document.createElement("div");
        f.className = "modal-f";
        f.innerHTML = `<button class="btn" data-no>取消</button><button class="btn primary" data-ok>并入</button>`;
        m.root.querySelector(".modal").appendChild(f);
        f.querySelector("[data-no]").onclick = m.close;
        f.querySelector("[data-ok]").onclick = async () => {
          try {
            await api("/api/categories/" + cid + "/merge", { method: "POST", body: { into: $("#merge-into").value } });
            m.close(); toast("已并入"); route();
          } catch (e) { toast(e.message, true); }
        };
      } else {
        loadItems(cid);
      }
    });
  });
  $("#cat-add").onclick = async () => {
    const name = $("#cat-new").value.trim();
    if (!name) return;
    try { await api("/api/categories", { method: "POST", body: { name } }); route(); } catch (e) { toast(e.message, true); }
  };
  $("#cat-recluster").onclick = () => confirmModal("重聚类会重建自动分类（用户锁定与手动调整保留），确定？", async () => {
    try { const r = await api("/api/categories/recluster", { method: "POST" }); toast(`重聚类完成，${r.clusters} 个簇`); route(); }
    catch (e) { toast(e.message, true); }
  });
}

/* ================= 问答 ================= */

async function viewQA() {
  const [sess, cats, notes, sources] = await Promise.all([
    api("/api/qa/sessions"), api("/api/categories/tree"), api("/api/notes?limit=200"), api("/api/sources?limit=200"),
  ]);
  const catNames = {};
  (function walk(ns) { for (const c of ns || []) { catNames[c.id] = c.name; walk(c.children); } })(cats.tree);
  const html = `<div class="page" style="max-width:none">
  <div class="qa-wrap">
    <div class="panel qa-sessions" style="margin:0">
      <button class="btn mini" id="qa-new" style="margin-bottom:8px">＋ 新会话</button>
      <div id="qa-slist">
        ${(sess.sessions || []).map((s) => `<a href="#/qa" data-sid="${s.id}" title="${fmtTs(s.created_at)}">${esc(s.title || "未命名会话")}</a>`).join("") || '<div style="color:var(--ink-3);font-size:12px;padding:6px">暂无会话</div>'}
      </div>
    </div>
    <div class="qa-main">
      <div class="qa-toolbar">
        <span>范围</span>
        <select id="q-scope-type"><option value="all">全库</option><option value="cat">按分类</option><option value="note">按笔记</option><option value="src">按来源</option><option value="global">全局综合</option></select>
        <select id="q-scope-val" class="hidden">
          ${Object.entries(catNames).map(([k, v]) => `<option value="cat:${k}">${esc(v)}</option>`).join("")}
          ${(notes.notes || []).map((n) => `<option value="note:${n.id}">${esc((n.title || n.id).slice(0, 30))}</option>`).join("")}
          ${(sources.sources || []).map((s) => `<option value="src:${s.id}">${esc((s.title || s.id).slice(0, 30))}</option>`).join("")}
        </select>
        <span style="margin-left:auto">深度</span>
        <select id="q-depth"><option value="fast">快速</option><option value="deep">深入</option></select>
      </div>
      <div class="qa-msgs" id="qa-msgs"><div class="empty">提问开始（回答只基于库内片段，引用可点击核验）</div></div>
      <div class="qa-input">
        <textarea id="qa-q" placeholder="问点什么…（Enter 发送，Shift+Enter 换行）"></textarea>
        <button class="btn primary" id="qa-go" style="align-self:flex-end">提问</button>
      </div>
    </div>
  </div></div>`;
  $("#view").innerHTML = html;
  $("#q-scope-type").onchange = (e) => {
    const t = e.target.value;
    $("#q-scope-val").classList.toggle("hidden", t === "all" || t === "global");
    $("#q-depth").style.display = t === "global" ? "none" : "";
  };

  function currentScope() {
    const t = $("#q-scope-type").value;
    if (t === "all") return {};
    const [k, v] = $("#q-scope-val").value.split(":");
    return k === "cat" ? { category_id: v } : { [k + "s"]: [v] };
  }

  async function ask() {
    const q = $("#qa-q").value.trim();
    if (!q) return;
    const isGlobal = $("#q-scope-type").value === "global";
    let sid = sessionStorage.getItem("kb_qa_sid");
    if (!isGlobal && !sid) {
      sid = (await api("/api/qa/sessions", { method: "POST", body: { title: q.slice(0, 40) } })).session_id;
      sessionStorage.setItem("kb_qa_sid", sid);
    }
    $("#qa-q").value = "";
    const box = $("#qa-msgs");
    box.querySelector(".empty")?.remove();
    const mine = document.createElement("div");
    mine.className = "qa-msg user";
    mine.innerHTML = `<div class="who">你</div><div class="body">${esc(q)}</div>`;
    box.appendChild(mine);
    const ai = document.createElement("div");
    ai.className = "qa-msg ai";
    ai.innerHTML = `<div class="who">KB${isGlobal ? " · 全局" : ""}</div>
      <details class="qa-steps" open><summary>推理过程</summary><ol id="steps-${Date.now()}"></ol></details>
      <div class="body cursor-blink" id="ans-${Date.now()}"></div>`;
    box.appendChild(ai);
    const stepsEl = ai.querySelector("ol");
    const ansEl = ai.querySelector(".body");
    box.scrollTop = box.scrollHeight;
    $("#qa-go").disabled = true;

    const pushStep = (html) => {
      const li = document.createElement("li");
      li.innerHTML = html;
      stepsEl.appendChild(li);
      box.scrollTop = box.scrollHeight;
    };
    try {
      await ssePost(isGlobal ? "/api/qa/global" : `/api/qa/sessions/${sid}/ask`,
        isGlobal ? { question: q } : { question: q, scope: currentScope(), depth: $("#q-depth").value }, {
          onStep: (ev) => {
            if (ev.type === "tool_call") pushStep(`调用 <code>${esc(ev.name)}</code> ${esc(JSON.stringify(ev.args || {}).slice(0, 90))}`);
            else if (ev.type === "tool_result") pushStep(`<span style="color:var(--acc-dk)">✓ ${esc(ev.name)}</span>`);
            else pushStep(esc(ev.name || ev.text || ""));
          },
          onDone: (d) => {
            ai.querySelector(".qa-steps").removeAttribute("open");
            ansEl.classList.remove("cursor-blink");
            ansEl.innerHTML = mdToHtml(d.answer || "（无回答）");
            if (d.citations?.length) {
              ansEl.insertAdjacentHTML("beforeend",
                `<div class="cites"><span class="lbl">引用（已核验）</span>` + d.citations.map(citeChip).join("") + "</div>");
            }
            if (d.truncated) ansEl.insertAdjacentHTML("beforeend", '<div style="color:var(--warn);font-size:12px;margin-top:6px">（已达推理轮数上限，回答可能被截断）</div>');
            route();
          },
          onError: (msg) => {
            ansEl.classList.remove("cursor-blink");
            ansEl.innerHTML = `<span style="color:var(--danger)">${esc(msg)}</span>`;
          },
        });
    } finally {
      $("#qa-go").disabled = false;
    }
  }

  async function ssePost(url, body, cb) {
    const r = await api(url, { method: "POST", body });
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let ev = "message", data = "";
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        if (ev === "step") cb.onStep(JSON.parse(data));
        else if (ev === "done") cb.onDone(JSON.parse(data));
        else if (ev === "error") cb.onError(data);
      }
    }
  }

  $("#qa-go").onclick = ask;
  $("#qa-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); }
  });
  $("#qa-new").onclick = () => { sessionStorage.removeItem("kb_qa_sid"); route(); };
  $$("#qa-slist a").forEach((a) => a.onclick = (e) => {
    e.preventDefault();
    sessionStorage.setItem("kb_qa_sid", a.dataset.sid);
    route();
  });

  // 载入会话消息
  const sid = sessionStorage.getItem("kb_qa_sid");
  if (sid && (sess.sessions || []).some((s) => s.id === sid)) {
    const s = await api("/api/qa/sessions/" + sid);
    const box = $("#qa-msgs");
    box.querySelector(".empty")?.remove();
    $$("#qa-slist a").forEach((a) => a.classList.toggle("on", a.dataset.sid === sid));
    for (const m of s.messages || []) {
      const msteps = JSON.parse(m.steps || "[]");
      const mcites = JSON.parse(m.citations || "[]");
      if (m.role === "user") {
        box.insertAdjacentHTML("beforeend", `<div class="qa-msg user"><div class="who">你</div><div class="body">${esc(m.content)}</div></div>`);
      } else {
        const steps = msteps.map((st) => `<li><code>${esc(st.name)}</code> ${esc(JSON.stringify(st.args || {}).slice(0, 80))}</li>`).join("");
        const cites = mcites.map(citeChip).join("");
        box.insertAdjacentHTML("beforeend",
          `<div class="qa-msg ai"><div class="who">KB</div>
           <details class="qa-steps"><summary>推理过程（${msteps.length} 步）</summary><ol>${steps}</ol></details>
           <div class="body">${mdToHtml(m.content)}${cites ? `<div class="cites"><span class="lbl">引用</span>${cites}</div>` : ""}</div></div>`);
      }
    }
    box.scrollTop = box.scrollHeight;
  }
}

/* ================= 深度研究 ================= */

async function viewResearch() {
  const d = await api("/api/research?limit=30");
  const runs = d.runs || [];
  const stTag = (r) =>
    r.status === "done" ? '<span class="tag acc">完成</span>'
      : r.status === "failed" ? '<span class="tag" style="color:var(--danger)">失败</span>'
      : '<span class="tag">进行中…</span>';
  const html = `<div class="page">
  <div class="panel">
    <h3>发起深度研究</h3>
    <div style="display:flex;gap:8px">
      <input type="text" id="rs-q" placeholder="研究问题（例：RAG 的检索策略两年间如何演进？）" style="flex:1">
      <button class="btn primary" id="rs-go">开始研究</button>
    </div>
    <div style="font-size:12px;color:var(--ink-3);margin-top:8px">
      流程：拆解子问题 → 本地库检索 + arXiv/Semantic Scholar 检索 → 选文并自动入库 → 综合报告 → 锚点引用核验 → 生成研究笔记（type=research，随笔记同步与导出）。后台执行，可离开页面。
    </div>
  </div>
  <div class="panel"><h3>研究记录</h3>
    <table class="tbl"><tr><th style="width:70px">状态</th><th>问题</th><th style="width:130px">发起时间</th><th style="width:80px">报告</th><th>进度</th></tr>
    ${runs.map((r) => `<tr>
      <td>${stTag(r)}</td>
      <td>${esc(r.question)}</td>
      <td>${fmtTs(r.created_at)}</td>
      <td>${r.note_id ? `<a href="#/notes/${r.note_id}">研究笔记</a>` : "—"}</td>
      <td style="color:var(--ink-3);font-size:12px">${esc((r.log || "").slice(-140))}</td>
    </tr>`).join("") || `<tr><td colspan="5"><div class="empty">还没有研究任务</div></td></tr>`}
    </table>
  </div></div>`;
  $("#view").innerHTML = html;
  $("#rs-go").onclick = async () => {
    const q = $("#rs-q").value.trim();
    if (!q) return;
    try {
      const r = await api("/api/research", { method: "POST", body: { question: q } });
      toast("深度研究已启动（后台运行，可在「设置→后台任务」查看进度）");
      watchJob(r.job_id, () => route());
      route();
    } catch (e) { toast(e.message, true); }
  };
  if (runs.some((r) => r.status === "running")) setTimeout(() => route(), 6000);
}

/* ================= 体检 ================= */

async function viewLint() {
  const d = await api("/api/lint/issues?status=all&limit=300");
  const rows = d.issues || [];
  const K = { "dead-anchor": "死链", "orphan-note": "孤儿", "empty-section": "空节", "stale-index": "索引缺失", duplicate: "重复", contradiction: "矛盾" };
  const sevStyle = (sv) => (sv === "error" ? "color:var(--danger)" : sv === "warn" ? "color:var(--warn)" : "color:var(--ink-3)");
  const html = `<div class="page">
  <div class="panel">
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
      <strong class="serif" style="font-size:15px">体检：${rows.filter((i) => i.status === "open").length} 个未处理问题</strong>
      <span style="flex:1"></span>
      <select id="li-fb"><option value="open">未处理</option><option value="all">全部</option><option value="fixed">已修复</option><option value="ignored">已忽略</option></select>
      <button class="btn primary" id="lint-run">立即体检</button>
    </div>
    <div style="font-size:12px;color:var(--ink-3);margin-top:8px">
      确定性检查（死链 / 孤儿 / 空节 / 索引缺失）+ LLM 检查（矛盾 / 重复）。问题按指纹去重；修好后下次体检自动标记「已修复」。
    </div>
  </div>
  <div class="panel" style="padding:6px 10px">
    <table class="tbl"><tr><th style="width:90px">类型</th><th style="width:56px">级别</th><th>问题</th><th style="width:64px">状态</th><th style="width:64px"></th></tr>
    ${rows.map((i) => `<tr class="li-row" data-id="${i.id}" data-st="${i.status}">
      <td><span class="tag">${K[i.kind] || esc(i.kind)}</span></td>
      <td style="${sevStyle(i.severity)}">${esc(i.severity)}</td>
      <td>${esc(i.detail)}${i.target_id ? ` <span class="mono" style="font-size:11px;color:var(--ink-3)">${esc(i.target_id)}</span>` : ""}</td>
      <td>${esc(i.status)}</td>
      <td style="text-align:right">${i.status === "open" ? `<button class="btn mini" data-ig="${i.id}">忽略</button>` : ""}</td>
    </tr>`).join("") || `<tr><td colspan="5"><div class="empty">没有问题 🎉</div></td></tr>`}
    </table>
  </div></div>`;
  $("#view").innerHTML = html;
  const applyFilter = (st) =>
    $$("#li-tbl .li-row, #view .li-row").forEach((tr) => (tr.style.display = st === "all" || tr.dataset.st === st ? "" : "none"));
  applyFilter("open");
  $("#li-fb").onchange = (e) => applyFilter(e.target.value);
  $("#lint-run").onclick = async () => {
    toast("体检运行中…");
    try {
      const r = await api("/api/lint/run", { method: "POST" });
      watchJob(r.job_id, () => route());
      route();
    } catch (e) { toast(e.message, true); }
  };
  $$("#view [data-ig]").forEach((b) => (b.onclick = async () => {
    try {
      await api(`/api/lint/issues/${b.dataset.ig}/ignore`, { method: "POST" });
      route();
    } catch (e) { toast(e.message, true); }
  }));
}

/* ================= 设置 ================= */

const EDIT_FIELDS = [
  ["arxiv_categories", "arXiv 分类（逗号分隔）", "text"],
  ["digest_size", "每日推荐条数", "number"],
  ["arxiv_daily_limit", "每日抓取上限", "number"],
  ["radar_sources", "雷达来源（arxiv, openreview, biorxiv 逗号分隔）", "text"],
  ["radar_ignore_globs", "雷达忽略规则 glob（逗号分隔，匹配标题/作者）", "text"],
  ["radar_cron", "雷达 cron", "text"],
  ["weekly_cron", "周报 cron", "text"],
  ["lint_cron", "巡检 cron", "text"],
  ["s2_api_key", "Semantic Scholar API Key", "text"],
  ["push_feishu_webhook", "飞书机器人 Webhook（日报推送，可空）", "text"],
  ["is_primary", "本节点为主节点（跑定时任务）", "bool"],
];

async function viewSettings() {
  const [st, h, ev, jobs, sync, cats, sources] = await Promise.all([
    api("/api/admin/settings"), api("/healthz"), api("/api/admin/events?limit=80"), api("/api/jobs?limit=20"),
    api("/api/admin/sync/status"), api("/api/categories/tree"), api("/api/sources?limit=200"),
  ]);
  const s = st.settings;
  const catNames = catNamesOf(cats.tree);
  const srcs = sources.sources || [];
  const html = `<div class="page">
  <div class="grid2">
    <div class="panel">
      <h3>运行状态</h3>
      <dl class="kv">
        <dt>版本</dt><dd class="mono">${esc(h.version)}</dd>
        <dt>LLM</dt><dd>${h.llm_mode === "mock" ? "mock（未配置 API，占位输出）" : "API 已连接"}</dd>
        <dt>FTS5</dt><dd>${h.fts5 ? "可用" : "不可用（走 LIKE 兜底）"}</dd>
        <dt>嵌入</dt><dd class="mono">${esc(h.embed_mode)}</dd>
        <dt>节点角色</dt><dd>${h.is_primary ? "主节点（跑定时任务）" : "从节点"}</dd>
      </dl>
    </div>
    <div class="panel">
      <h3>同步（Syncthing + git）</h3>
      <dl class="kv" id="sync-kv">
        <dt>状态</dt><dd>${sync.has_repo ? "仓库就绪" : "未初始化"}${sync.dirty ? " · 有未提交变更" : ""}${sync.conflicts?.length ? ` · <span style="color:var(--danger)">${sync.conflicts.length} 个冲突</span>` : ""}</dd>
        <dt>HEAD</dt><dd class="mono">${esc((sync.head || "").slice(0, 12))}</dd>
      </dl>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
        <button class="btn" id="sy-absorb">吸收对端变更</button>
        <button class="btn" id="sy-resolve">消解冲突</button>
        <button class="btn" id="sy-rebuild">重建索引</button>
      </div>
      <div id="sy-st" style="margin-top:10px;font-size:12.5px"></div>
      <details style="margin-top:10px"><summary style="cursor:pointer;font-size:12.5px;color:var(--ink-2)">提交日志 / 单文件回滚</summary>
        <div id="sy-log" style="margin-top:8px;font-size:12px;max-height:200px;overflow:auto"></div>
        <div style="display:flex;gap:6px;margin-top:8px">
          <input type="text" id="rev-rel" placeholder="文件相对路径，如 n_xxx.md" style="flex:1">
          <input type="number" id="rev-n" value="1" min="1" style="width:60px">
          <button class="btn mini" id="rev-go">回滚</button>
        </div>
      </details>
    </div>
  </div>

  <div class="panel">
    <h3>设置（保存即生效并持久化）</h3>
    <div class="grid2" style="gap:10px 18px">
      ${EDIT_FIELDS.map(([k, label, type]) => {
        const v = s[k];
        if (type === "bool") return `<div><label class="f">${label}</label><label style="display:flex;gap:6px;align-items:center;font-size:13px"><input type="checkbox" data-set="${k}" ${v ? "checked" : ""}> 启用</label></div>`;
        const val = type === "text" && Array.isArray(v) ? v.join(", ") : v;
        return `<div><label class="f">${label}</label><input type="${type}" data-set="${k}" data-type="${type}" value="${esc(String(val ?? ""))}" style="width:100%"></div>`;
      }).join("")}
    </div>
    <div style="margin-top:12px"><button class="btn primary" id="set-save">保存设置</button></div>
  </div>

  <div class="panel">
    <h3>导出</h3>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
      <button class="btn" id="ex-bib-all">导出全部 BibTeX</button>
      <span style="color:var(--ink-3);font-size:12px">或按范围：</span>
      <select id="ex-scope">
        <option value="">— 选分类/来源 —</option>
        ${Object.entries(catNames).map(([k, v]) => `<option value="cat:${k}">分类：${esc(v)}</option>`).join("")}
        ${srcs.map((x) => `<option value="src:${x.id}">来源：${esc((x.title || x.id).slice(0, 30))}</option>`).join("")}
      </select>
      <button class="btn" id="ex-bib-scope">导出该范围 BibTeX</button>
      <button class="btn" id="ex-notes">导出笔记 zip</button>
      <button class="btn" id="ex-backup">全量备份 zip</button>
    </div>
  </div>

  <div class="panel">
    <h3>后台任务</h3>
    <table class="tbl">${(jobs.jobs || []).map((j) => `<tr>
      <td class="mono" style="font-size:11px">${esc(j.id?.slice(0, 14))}</td><td>${esc(j.kind)}</td>
      <td>${esc(j.status)}</td><td>${esc(j.progress != null ? Math.round(j.progress * 100) + "%" : "")}</td>
      <td style="color:var(--ink-3)">${esc(j.log || "")}</td></tr>`).join("") || '<tr><td><div class="empty" style="padding:12px 0">无任务</div></td></tr>'}</table>
  </div>

  <div class="panel">
    <h3>事件流水</h3>
    <div style="max-height:280px;overflow:auto">
    <table class="tbl">${(ev.events || []).map((e) => `<tr>
      <td class="mono" style="font-size:11px;white-space:nowrap">${fmtTs(e.ts)}</td>
      <td><span class="tag">${esc(e.actor)}</span></td><td>${esc(e.action)}</td>
      <td style="color:var(--ink-3);font-size:12px">${esc(e.target || "")}</td></tr>`).join("") || '<tr><td><div class="empty" style="padding:12px 0">无事件</div></td></tr>'}</table>
    </div>
  </div></div>`;
  $("#view").innerHTML = html;

  $("#set-save").onclick = async () => {
    const body = {};
    const LIST_FIELDS = new Set(["arxiv_categories", "radar_sources", "radar_ignore_globs"]);
    $$("#view [data-set]").forEach((el) => {
      const k = el.dataset.set;
      if (el.type === "checkbox") body[k] = el.checked;
      else if (el.dataset.type === "number") body[k] = Number(el.value);
      else if (LIST_FIELDS.has(k)) body[k] = el.value.split(",").map((x) => x.trim()).filter(Boolean);
      else body[k] = el.value;
    });
    try { const r = await api("/api/admin/settings", { method: "PUT", body }); toast(`已保存 ${r.changed.length} 项`); }
    catch (e) { toast(e.message, true); }
  };
  $("#sy-absorb").onclick = async () => {
    const r = await api("/api/admin/sync/absorb", { method: "POST" });
    toast(`已吸收 ${r.absorbed} 个对端提交`);
    route();
  };
  $("#sy-resolve").onclick = async () => {
    toast("正在消解冲突…");
    const r = await api("/api/admin/sync/resolve", { method: "POST" });
    toast(`已消解 ${r.resolved} 个冲突`);
    route();
  };
  $("#sy-rebuild").onclick = async () => {
    const r = await api("/api/admin/rebuild", { method: "POST" });
    toast("重建索引已启动");
    watchJob(r.job_id, () => route());
  };
  $("#rev-go").onclick = async () => {
    const rel = $("#rev-rel").value.trim();
    if (!rel) return;
    try {
      const r = await api("/api/admin/sync/revert", { method: "POST", body: { rel, commits: Number($("#rev-n").value) || 1 } });
      toast(r.ok ? "已回滚" : "回滚失败（文件可能不在仓库中）", !r.ok);
    } catch (e) { toast(e.message, true); }
  };
  $("#ex-bib-all").onclick = () => downloadBlob("/api/export/bib", "kb.bib", "POST", {});
  $("#ex-bib-scope").onclick = async () => {
    const v = $("#ex-scope").value;
    if (!v) { toast("先选一个范围", true); return; }
    const [k, val] = v.split(":");
    const scope = k === "cat" ? { category_id: val } : { source_ids: [val] };
    downloadBlob("/api/export/bib", "kb.bib", "POST", { scope });
  };
  $("#ex-notes").onclick = () => downloadBlob("/api/export/notes", "kb-notes.zip");
  $("#ex-backup").onclick = () => downloadBlob("/api/export/backup", "kb-backup.zip");

  (async () => {
    const log = (await api("/api/admin/sync/log?limit=30")).log || [];
    $("#sy-log").innerHTML = log.map((l) =>
      `<div style="border-bottom:1px solid var(--line);padding:4px 0"><span class="mono" style="color:var(--ink-3)">${esc(l.hash?.slice(0, 8))}</span> ${esc(l.subject)}</div>`
    ).join("") || '<div style="color:var(--ink-3)">无提交记录</div>';
  })();
  (async () => {
    try {
      const st = await api("/api/admin/sync/syncthing");
      const stEl = $("#sy-st");
      if (!stEl) return;
      stEl.innerHTML = `<div>托管 Syncthing：${st.installed ? (st.running ? '<span style="color:var(--acc-dk)">运行中</span>' : "已安装未运行") : "未安装"}
        ${st.installed ? `　<a href="${esc(st.webui)}" target="_blank" rel="noopener">WebUI</a>` : ""}
        ${st.installed && !st.running ? `<button class="btn mini" id="sy-st-start" style="margin-left:8px">启动</button>` : ""}
      </div>
      <div style="color:var(--ink-3);font-size:11.5px;margin-top:4px">${esc(st.hint)}</div>`;
      $("#sy-st-start")?.addEventListener("click", async () => {
        try { await api("/api/admin/sync/syncthing/start", { method: "POST" }); toast("已拉起 Syncthing"); route(); }
        catch (e) { toast(e.message, true); }
      });
    } catch {}
  })();
}

/* 设置页辅助 */
function catNamesOf(tree) {
  const out = {};
  (function walk(ns) { for (const c of ns || []) { out[c.id] = c.name; walk(c.children); } })(tree || []);
  return out;
}

/* ================= 任务轮询 / 状态条 ================= */

function watchJob(jobId, onDone) {
  if (!jobId) return;
  const t = setInterval(async () => {
    try {
      const j = await api("/api/jobs/" + jobId);
      if (j.status === "done") { clearInterval(t); onDone?.(); }
      else if (j.status === "failed") { clearInterval(t); toast("任务失败：" + (j.log || ""), true); }
    } catch { clearInterval(t); }
  }, 2500);
}

async function refreshStatus() {
  try {
    HEALTH = await api("/healthz");
    $("#chips").innerHTML =
      `<span class="chip ${HEALTH.llm_mode === "api" ? "ok" : ""}">${HEALTH.llm_mode}</span>
       <span class="chip">embed:${esc(HEALTH.embed_mode)}</span>
       <span class="chip">${HEALTH.is_primary ? "主节点" : "从节点"}</span>
       <span class="chip ${HEALTH.fts5 ? "ok" : ""}">fts5 ${HEALTH.fts5 ? "✓" : "×"}</span>`;
    const foot = $("#sideFoot");
    let jobHtml = "";
    try {
      const js = (await api("/api/jobs?limit=8")).jobs || [];
      const running = js.filter((j) => j.status === "running" || j.status === "pending");
      if (running.length) jobHtml = `<div class="row"><span class="chip job">⟳ ${esc(running[0].kind)} ${Math.round((running[0].progress || 0) * 100)}%</span> ${esc(running[0].log || "")}</div>`;
    } catch {}
    foot.innerHTML = jobHtml +
      `<div class="row">v${esc(HEALTH.version)} · ${HEALTH.is_primary ? "主" : "从"}</div>`;
  } catch {}
}

async function renderSideCats() {
  try {
    const d = await api("/api/categories/tree");
    const out = [];
    (function walk(ns, depth) {
      for (const c of ns || []) {
        out.push(`<a href="#/cats" data-cat="${c.id}" class="${depth ? "sub" : ""}">${esc(c.name)}</a>`);
        walk(c.children, depth + 1);
      }
    })(d.tree, 0);
    $("#sideCats").innerHTML = out.join("") || '<div style="color:var(--ink-3);font-size:12px;padding:0 6px">暂无</div>';
  } catch {}
}

/* ================= 启动 ================= */

async function init() {
  // 登录
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await fetch("/api/admin/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: $("#login-pw").value }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "登录失败");
      TOKEN = j.token || "";
      if (TOKEN) localStorage.setItem("kb_token", TOKEN);
      $("#login").classList.add("hidden");
      route();
    } catch (err) { $("#login-err").textContent = err.message; }
  });
  if (!location.hash) location.hash = "#/radar";
  await Promise.all([refreshStatus(), route()]);
  setInterval(refreshStatus, 5000);
}

init();