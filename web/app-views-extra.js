/* Agentic KB — 视图·扩展：分类 / 问答 / 深度研究 / 体检 / 设置（依赖前两个脚本先加载；文件末尾调用 init()） */
"use strict";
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
    try {
      const r = await api("/api/categories/recluster", { method: "POST" });
      toast("重聚类已启动");
      watchJob(r.job_id, () => route());
    } catch (e) { toast(e.message, true); }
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
    return k === "cat" ? { category_id: v } : (k === "note" ? { note_ids: [v] } : { source_ids: [v] });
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
        if (ev === "step") {
          try { cb.onStep(JSON.parse(data)); }
          catch { cb.onError(data.slice(0, 200)); }
        } else if (ev === "done") {
          try { cb.onDone(JSON.parse(data)); }
          catch { cb.onError(data.slice(0, 200)); }
        } else if (ev === "error") cb.onError(data);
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
      // 历史数据可能被外部编辑/截断：解析失败降级为 []，避免整个 QA 视图白屏
      let msteps = [];
      try { msteps = JSON.parse(m.steps || "[]"); } catch { msteps = []; }
      let mcites = [];
      try { mcites = JSON.parse(m.citations || "[]"); } catch { mcites = []; }
      if (!Array.isArray(msteps)) msteps = [];
      if (!Array.isArray(mcites)) mcites = [];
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
  const K = { "dead-anchor": "死链", "orphan-note": "孤儿", "empty-section": "空节", "stale-index": "索引缺失", duplicate: "重复", "dup-suspect": "疑似重复", contradiction: "矛盾" };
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
    toast(`已消解 ${r.resolved.length} 个冲突`);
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

init();
