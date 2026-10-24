/* Agentic KB — 零构建前端（原生 JS，无 import/export，拆为 3 个经典脚本、共享全局作用域）
   拆分：app-core.js（工具/API/路由/init 定义）+ app-views-main.js（雷达/来源/笔记视图）+ app-views-extra.js（分类/问答/研究/体检/设置视图，末尾调用 init()）
   路由：hash（#/radar #/sources #/sources/:id #/notes #/notes/:id #/cats #/qa #/settings) */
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
  if (c.note_id && c.section_id) {
    return `<a class="cite" href="#/notes/${esc(c.note_id)}?section=${esc(c.section_id)}" title="${esc((c.quote || "").slice(0, 120))}">[笔记#${esc(String(c.section_id).slice(-6))}]</a>`;
  }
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
    <div class="modal-h"><span>${esc(title)}</span><button type="button" data-close>×</button></div>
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

function renderNote(md, sectionIds = []) {
  const { meta, body } = splitFrontmatter(md);
  let html = "";
  const re = /<!--\s*auto:begin:([A-Za-z0-9_]+)\s*-->([\s\S]*?)<!--\s*auto:end:\1\s*-->/g;
  let pos = 0, m, blockIndex = 0;
  while ((m = re.exec(body))) {
    if (m.index > pos && body.slice(pos, m.index).trim()) {
      const userId = sectionIds[blockIndex++] || "";
      html += `<section class="ublock"${userId ? ` id="note-section-${esc(userId)}"` : ""}>${mdToHtml(body.slice(pos, m.index))}</section>`;
    }
    const sectionId = sectionIds[blockIndex++] || "";
    html += `<section class="ablock" data-key="${m[1]}"${sectionId ? ` id="note-section-${esc(sectionId)}"` : ""}>
      <div class="ablock-h"><span class="who">AI · ${esc(AUTO_LABELS[m[1]] || m[1])}</span>
      <button type="button" class="btn mini" data-regen="${m[1]}">重写</button></div>
      <div class="ablock-b">${mdToHtml(m[2].trim())}</div>
    </section>`;
    pos = m.index + m[0].length;
  }
  if (body.slice(pos).trim()) {
    const userId = sectionIds[blockIndex++] || "";
    html += `<section class="ublock"${userId ? ` id="note-section-${esc(userId)}"` : ""}>${mdToHtml(body.slice(pos))}</section>`;
  }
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
    else if (name === "notes") await viewNote(id, new URLSearchParams(queryPart || ""));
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

/* 设置页辅助 */
function catNamesOf(tree) {
  const out = {};
  (function walk(ns) { for (const c of ns || []) { out[c.id] = c.name; walk(c.children); } })(tree || []);
  return out;
}

/* ================= 任务轮询 / 状态条 ================= */

function watchJob(jobId, onDone, onFail) {
  if (!jobId) return;
  const t = setInterval(async () => {
    try {
      const j = await api("/api/jobs/" + jobId);
      if (j.status === "done") { clearInterval(t); onDone?.(); }
      else if (j.status === "failed") { clearInterval(t); toast("任务失败：" + (j.log || "").slice(0, 200), true); onFail?.(j); }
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
      const running = js.filter((j) => j.status === "running" || j.status === "queued");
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
