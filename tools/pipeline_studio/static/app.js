"use strict";

const STORAGE_KEY = "pipeline-studio:v1";

const state = {
  palette: null,          // [{type,title,description,params,rule}]
  nodes: [],              // {id, type, params, x, y}
  selected: null,
  result: null,           // 最近一次 /api/run 响应
  stale: false,
  running: false,
  nextId: 1,
};

const $ = (id) => document.getElementById(id);
const canvas = $("canvas");
const nodesLayer = $("nodes-layer");
const edgesSvg = $("edges");
const paletteList = $("palette-list");
const inspectorBody = $("inspector-body");
const filmTrack = $("film-track");
const runStatus = $("run-status");

function setStatus(text, cls) {
  runStatus.textContent = text || "";
  runStatus.className = cls || "";
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtNum(v) {
  return Number(v).toLocaleString("en-US");
}

/* ---------- 加载与本地保存 ---------- */

async function loadPalette() {
  const res = await fetch("/api/palette");
  const data = await res.json();
  state.palette = data.nodes;
  renderPalette();
}

function defaultsFor(type) {
  const spec = state.palette.find((p) => p.type === type);
  const params = {};
  for (const a of (spec ? spec.params : [])) {
    params[a.name] = Array.isArray(a.default) ? a.default.slice() : a.default;
  }
  return params;
}

function saveLocal() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ nodes: state.nodes, nextId: state.nextId }));
  } catch (e) { /* 存储不可用时忽略 */ }
}

function restoreLocal() {
  let raw = null;
  try { raw = localStorage.getItem(STORAGE_KEY); } catch (e) { return false; }
  if (!raw) return false;
  try {
    const doc = JSON.parse(raw);
    if (!Array.isArray(doc.nodes)) return false;
    state.nodes = doc.nodes.filter((n) => n && n.type && n.params).map((n, i) => ({
      id: n.id || "n_" + (i + 1),
      type: n.type,
      params: n.params,
      x: Number(n.x) || 40 + i * 260,
      y: Number(n.y) || 40,
    }));
    state.nextId = Number(doc.nextId) || state.nodes.length + 1;
    return state.nodes.length > 0;
  } catch (e) { return false; }
}

async function loadExample() {
  const res = await fetch("/api/example");
  const doc = await res.json();
  adoptPipeline(doc);
  setStatus("已加载示例管线，点「运行管线」查看结果", "");
}

function adoptPipeline(doc) {
  if (!doc || !Array.isArray(doc.nodes)) {
    setStatus("导入失败：JSON 里没有 nodes 数组", "err");
    return;
  }
  state.nodes = doc.nodes.map((n, i) => ({
    id: n.id || "n_" + (i + 1),
    type: n.type,
    params: { ...defaultsFor(n.type), ...(n.params || {}) },
    x: 40 + i * 260,
    y: 40,
  }));
  state.nextId = state.nodes.length + 1;
  state.selected = null;
  state.result = null;
  state.stale = false;
  saveLocal();
  renderAll();
}

/* ---------- 管线数据 ---------- */

function pipelineDoc() {
  return {
    version: 1,
    nodes: state.nodes.map(({ id, type, params }) => ({ id, type, params })),
  };
}

function markDirty() {
  state.stale = !!state.result;
  saveLocal();
  renderAll();
}

function nodeById(id) {
  return state.nodes.find((n) => n.id === id) || null;
}

function moveByIndex(i, delta) {
  const j = i + delta;
  if (j < 0 || j >= state.nodes.length) return;
  const [node] = state.nodes.splice(i, 1);
  state.nodes.splice(j, 0, node);
  markDirty();
}

function select(id) {
  state.selected = id;
  renderAll();
}

/* ---------- 调色板 ---------- */

function renderPalette() {
  paletteList.textContent = "";
  for (const spec of state.palette || []) {
    const card = document.createElement("div");
    card.className = "pcard";
    card.draggable = true;
    card.innerHTML =
      '<div class="t">' + esc(spec.title) + '</div>' +
      '<div class="d">' + esc(spec.description) + '</div>';
    const row = document.createElement("div");
    row.className = "row";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "添加";
    btn.addEventListener("click", () => addNode(spec.type));
    row.appendChild(btn);
    card.appendChild(row);
    card.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("application/x-node-type", spec.type);
      e.dataTransfer.effectAllowed = "copy";
    });
    paletteList.appendChild(card);
  }
}

function addNode(type, x, y, index) {
  const node = {
    id: "n_" + (state.nextId++),
    type,
    params: defaultsFor(type),
    x: x == null ? 40 + state.nodes.length * 260 : x,
    y: y == null ? 40 : y,
  };
  if (index == null || index < 0 || index > state.nodes.length) state.nodes.push(node);
  else state.nodes.splice(index, 0, node);
  state.selected = node.id;
  markDirty();
}

/* ---------- 节点与连线渲染 ---------- */

function renderAll() {
  renderNodes();
  renderEdges();
  renderInspector();
  renderFilmstrip();
  $("canvas-empty").style.display = state.nodes.length ? "none" : "";
}

function stageFor(nodeId) {
  if (!state.result || !Array.isArray(state.result.stages)) return null;
  return state.result.stages.find((s) => s.nodeId === nodeId) || null;
}

function summarize(node) {
  const p = node.params;
  if (node.type === "flat_triangle") {
    const hex = "0x" + (p.color >>> 0).toString(16).toUpperCase().padStart(4, "0");
    return "(" + p.v0.join(",") + ") (" + p.v1.join(",") + ") (" + p.v2.join(",") + ") · " + hex;
  }
  return "";
}

function renderNodes() {
  nodesLayer.textContent = "";
  state.nodes.forEach((node, i) => {
    const spec = (state.palette || []).find((p) => p.type === node.type) || { title: node.type };
    const stage = stageFor(node.id);
    const el = document.createElement("div");
    el.className = "node" +
      (state.selected === node.id ? " selected" : "") +
      (state.stale ? " stale" : "") +
      (stage && stage.status === "failed" ? " failed" : "");
    el.style.left = node.x + "px";
    el.style.top = node.y + "px";
    el.draggable = true;
    el.dataset.id = node.id;

    const head = document.createElement("div");
    head.className = "nhead";
    const idx = document.createElement("span");
    idx.className = "idx";
    idx.textContent = "pass " + (i + 1);
    const title = document.createElement("span");
    title.className = "ntitle";
    title.textContent = spec.title;
    const dot = document.createElement("span");
    dot.className = "dot " + (stage ? (stage.status === "failed" ? "failed" : "ok") : "");
    head.append(idx, title, dot);
    el.appendChild(head);

    const tool = document.createElement("div");
    tool.className = "ntool";
    const up = document.createElement("button");
    up.type = "button"; up.textContent = "↑"; up.title = "上移";
    up.addEventListener("click", (e) => { e.stopPropagation(); moveByIndex(i, -1); });
    const down = document.createElement("button");
    down.type = "button"; down.textContent = "↓"; down.title = "下移";
    down.addEventListener("click", (e) => { e.stopPropagation(); moveByIndex(i, +1); });
    tool.append(up, down);
    el.appendChild(tool);

    const summary = summarize(node);
    if (summary) {
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = summary;
      el.appendChild(meta);
    }

    if (stage && stage.status === "ok" && stage.snapshot) {
      const img = document.createElement("img");
      img.src = stage.snapshot;
      img.alt = "阶段 " + (i + 1) + " 帧缓冲";
      el.appendChild(img);
      const m = document.createElement("div");
      m.className = "meta";
      m.textContent = fmtNum(stage.instructions) + " 条指令（顺序解释器，非硬件周期）" +
        (state.stale ? " · 已过期，需重新运行" : "");
      el.appendChild(m);
    }
    if (stage && stage.status === "failed") {
      const msg = document.createElement("div");
      msg.className = "msg";
      msg.textContent = "失败：" + (stage.message || "见状态栏");
      el.appendChild(msg);
    }
    if (state.result && state.result.error && state.result.error.nodeId === node.id) {
      const msg = document.createElement("div");
      msg.className = "msg";
      msg.textContent = "✗ " + state.result.error.message;
      el.appendChild(msg);
    }

    el.addEventListener("click", () => select(node.id));
    el.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("application/x-node-id", node.id);
      e.dataTransfer.effectAllowed = "move";
      el.classList.add("dragging");
    });
    el.addEventListener("dragend", () => el.classList.remove("dragging"));
    nodesLayer.appendChild(el);
  });

  let maxY = 420;
  for (const n of state.nodes) maxY = Math.max(maxY, n.y + 240);
  nodesLayer.style.height = maxY + "px";
}

function renderEdges() {
  edgesSvg.textContent = "";
  const rect = canvas.getBoundingClientRect();
  edgesSvg.setAttribute("width", String(rect.width));
  edgesSvg.setAttribute("height", String(rect.height));
  edgesSvg.setAttribute("viewBox", "0 0 " + rect.width + " " + rect.height);
  const ns = "http://www.w3.org/2000/svg";
  const defs = document.createElementNS(ns, "defs");
  defs.innerHTML = '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">' +
    '<path d="M 0 0 L 10 5 L 0 10 z" fill="#2a8a81"/></marker>';
  edgesSvg.appendChild(defs);
  const layerRect = nodesLayer.getBoundingClientRect();
  for (let i = 0; i + 1 < state.nodes.length; i++) {
    const a = nodesLayer.children[i];
    const b = nodesLayer.children[i + 1];
    if (!a || !b) continue;
    const ax = a.offsetLeft + a.offsetWidth - layerRect.left + (rect.left - nodesLayer.getBoundingClientRect().left);
    const bx = b.offsetLeft - layerRect.left + (rect.left - nodesLayer.getBoundingClientRect().left);
    const x1 = a.offsetLeft + a.offsetWidth - canvas.scrollLeft;
    const y1 = a.offsetTop + a.offsetHeight / 2 - canvas.scrollTop;
    const x2 = b.offsetLeft - canvas.scrollLeft;
    const y2 = b.offsetTop + b.offsetHeight / 2 - canvas.scrollTop;
    const midX = (x1 + x2) / 2;
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M " + x1 + " " + y1 + " C " + midX + " " + y1 + ", " + midX + " " + y2 + ", " + x2 + " " + y2);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "#2a8a81");
    path.setAttribute("stroke-width", "2");
    path.setAttribute("marker-end", "url(#arrow)");
    edgesSvg.appendChild(path);
  }
}

/* ---------- 检查器 ---------- */

function renderInspector() {
  inspectorBody.textContent = "";
  const node = nodeById(state.selected);
  if (!node) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "选中画布上的节点后，在这里查看大图与参数。";
    inspectorBody.appendChild(p);
    return;
  }
  const i = state.nodes.indexOf(node);
  const spec = (state.palette || []).find((p) => p.type === node.type) || { title: node.type, rule: null };
  const stage = stageFor(node.id);

  const title = document.createElement("div");
  title.style.fontWeight = "600";
  title.style.marginBottom = "6px";
  title.textContent = spec.title;
  inspectorBody.appendChild(title);

  const kname = document.createElement("div");
  kname.className = "kernel-name";
  kname.textContent = "生成内核：pass_" + String(i + 1).padStart(2, "0") + "_" + node.type;
  inspectorBody.appendChild(kname);

  if (spec.rule) {
    const rule = document.createElement("div");
    rule.className = "rule";
    rule.textContent = "约束：" + spec.rule;
    inspectorBody.appendChild(rule);
  }

  if (stage && stage.status === "ok" && stage.snapshot && !state.stale) {
    const img = document.createElement("img");
    img.className = "big";
    img.src = stage.snapshot;
    img.alt = "阶段 " + (i + 1) + " 帧缓冲大图";
    inspectorBody.appendChild(img);
    const stat = document.createElement("div");
    stat.className = "stat";
    stat.textContent = fmtNum(stage.instructions) + " 条指令（顺序解释器，非硬件周期） · 非零像素 " +
      fmtNum(stage.nonzeroPixels) + (stage.refreshed ? " · 已触发上屏" : "");
    inspectorBody.appendChild(stat);
  } else if (stage && stage.status === "failed") {
    const msg = document.createElement("div");
    msg.className = "stat danger";
    msg.textContent = "本阶段失败：" + (stage.message || "");
    inspectorBody.appendChild(msg);
  } else if (state.stale) {
    const tip = document.createElement("div");
    tip.className = "stat";
    tip.textContent = "管线已修改，运行结果已过期，请重新运行。";
    inspectorBody.appendChild(tip);
  }

  for (const a of (spec.params || [])) {
    const field = document.createElement("div");
    field.className = "field";
    const label = document.createElement("label");
    label.textContent = a.name + (a.kind === "point" ? "（顶点坐标）" : "");
    field.appendChild(label);
    if (a.kind === "point") {
      const pair = document.createElement("div");
      pair.className = "pair";
      for (let axis = 0; axis < 2; axis++) {
        const box = document.createElement("div");
        const input = document.createElement("input");
        input.type = "number";
        input.min = axis === 0 ? 0 : 0;
        input.max = axis === 0 ? (a.xmax || 255) : (a.ymax || 127);
        input.step = "1";
        input.value = String(node.params[a.name][axis]);
        input.addEventListener("change", () => {
          const v = parseInt(input.value, 10);
          if (!Number.isInteger(v) || v < 0 || v > (axis === 0 ? (a.xmax || 255) : (a.ymax || 127))) {
            setStatus("顶点 " + a.name + " 的第 " + (axis + 1) + " 个坐标必须是 0.." + (axis === 0 ? (a.xmax || 255) : (a.ymax || 127)) + " 的整数", "err");
            input.value = String(node.params[a.name][axis]);
            return;
          }
          node.params[a.name][axis] = v;
          markDirty();
        });
        box.appendChild(input);
        pair.appendChild(box);
      }
      field.appendChild(pair);
    } else {
      const input = document.createElement("input");
      input.type = "number";
      input.min = String(a.min);
      input.max = String(a.max);
      input.step = "1";
      input.value = String(node.params[a.name]);
      input.addEventListener("change", () => {
        const v = parseInt(input.value, 10);
        if (!Number.isInteger(v) || v < a.min || v > a.max) {
          setStatus("参数 " + a.name + " 必须是 " + a.min + ".." + a.max + " 的整数", "err");
          input.value = String(node.params[a.name]);
          return;
        }
        node.params[a.name] = v;
        markDirty();
      });
      field.appendChild(input);
    }
    inspectorBody.appendChild(field);
  }

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "danger-btn";
  btn.textContent = "删除节点";
  btn.addEventListener("click", () => {
    state.nodes = state.nodes.filter((n) => n.id !== node.id);
    if (state.selected === node.id) state.selected = null;
    markDirty();
  });
  inspectorBody.appendChild(btn);
}

/* ---------- 胶片栏 ---------- */

function renderFilmstrip() {
  filmTrack.textContent = "";
  if (!state.result || !Array.isArray(state.result.stages)) return;
  state.result.stages.forEach((stage, i) => {
    const node = state.nodes.find((n) => n.id === stage.nodeId);
    const spec = node ? (state.palette || []).find((p) => p.type === node.type) : null;
    const cell = document.createElement("div");
    cell.className = "film" + (stage.status === "failed" ? " failed" : "") +
      (state.selected === stage.nodeId ? " selected" : "");
    const cap = document.createElement("div");
    cap.className = "cap";
    cap.textContent = (i + 1) + ". " + (spec ? spec.title : stage.type);
    cell.appendChild(cap);
    if (stage.status === "ok" && stage.snapshot) {
      const img = document.createElement("img");
      img.src = stage.snapshot;
      img.alt = "阶段 " + (i + 1) + " 帧缓冲";
      img.addEventListener("click", () => select(stage.nodeId));
      cell.appendChild(img);
      const m = document.createElement("div");
      m.className = "fmeta";
      m.textContent = fmtNum(stage.instructions) + " 条指令";
      cell.appendChild(m);
    } else {
      const box = document.createElement("div");
      box.className = "fmeta";
      box.textContent = "失败";
      cell.appendChild(box);
    }
    filmTrack.appendChild(cell);
  });
}

/* ---------- 运行 ---------- */

async function runPipeline() {
  if (state.running) return;
  if (!state.nodes.length) {
    setStatus("画布为空：先添加节点", "err");
    return;
  }
  state.running = true;
  $("btn-run").disabled = true;
  setStatus("运行中：生成汇编 → 汇编 → 逐阶段执行…", "");
  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pipelineDoc()),
    });
    const result = await res.json();
    state.result = result;
    state.stale = false;
    if (result.status === "ok") {
      const total = result.totalInstructions || 0;
      setStatus("运行成功：" + result.stages.length + " 个阶段，共 " + fmtNum(total) +
        " 条指令（顺序解释器，非硬件周期）", "ok");
    } else {
      const e = result.error || {};
      let msg = e.message || "运行失败";
      if (e.nodeId) msg = "[" + e.nodeId + (e.field ? "/" + e.field : "") + "] " + msg;
      setStatus(msg, "err");
    }
    renderAll();
  } catch (err) {
    setStatus("请求失败：" + err.message, "err");
  } finally {
    state.running = false;
    $("btn-run").disabled = false;
  }
}

/* ---------- 画布拖放 ---------- */

function dropIndexAt(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  const y = clientY - rect.top + canvas.scrollTop;
  let idx = state.nodes.length;
  for (let i = 0; i < state.nodes.length; i++) {
    const n = state.nodes[i];
    if (n.y + 120 > y) { idx = i; break; }
  }
  return idx;
}

canvas.addEventListener("dragover", (e) => {
  e.preventDefault();
  canvas.classList.add("dragover");
});
canvas.addEventListener("dragleave", () => canvas.classList.remove("dragover"));
canvas.addEventListener("drop", (e) => {
  e.preventDefault();
  canvas.classList.remove("dragover");
  const rect = canvas.getBoundingClientRect();
  const x = Math.max(0, e.clientX - rect.left + canvas.scrollLeft - 118);
  const y = Math.max(0, e.clientY - rect.top + canvas.scrollTop - 20);
  const type = e.dataTransfer.getData("application/x-node-type");
  const id = e.dataTransfer.getData("application/x-node-id");
  if (type) {
    addNode(type, x, y, dropIndexAt(e.clientX, e.clientY));
  } else if (id) {
    const from = state.nodes.findIndex((n) => n.id === id);
    if (from < 0) return;
    const target = dropIndexAt(e.clientX, e.clientY);
    const [node] = state.nodes.splice(from, 1);
    const insertAt = from < target ? target - 1 : target;
    state.nodes.splice(insertAt, 0, node);
    state.selected = id;
    markDirty();
  }
});

canvas.addEventListener("click", (e) => {
  if (e.target === canvas || e.target === nodesLayer || e.target === edgesSvg) select(null);
});

/* ---------- 顶部操作 ---------- */

$("btn-run").addEventListener("click", runPipeline);
$("btn-example").addEventListener("click", () => { loadExample(); });
$("btn-export").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(pipelineDoc(), null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "pipeline.json";
  a.click();
  URL.revokeObjectURL(url);
});
$("btn-import").addEventListener("click", () => $("file-import").click());
$("file-import").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    adoptPipeline(JSON.parse(await file.text()));
    setStatus("已导入 " + file.name, "ok");
  } catch (err) {
    setStatus("导入失败：" + err.message, "err");
  }
});
$("btn-clear").addEventListener("click", () => {
  if (!state.nodes.length || window.confirm("清空画布上的所有节点？")) {
    state.nodes = [];
    state.selected = null;
    state.result = null;
    state.stale = false;
    saveLocal();
    renderAll();
    setStatus("画布已清空", "");
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Delete" && state.selected && document.activeElement.tagName !== "INPUT") {
    state.nodes = state.nodes.filter((n) => n.id !== state.selected);
    state.selected = null;
    markDirty();
  }
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    runPipeline();
  }
});

/* ---------- 启动 ---------- */

(async function init() {
  try {
    await loadPalette();
  } catch (err) {
    setStatus("调色板加载失败：" + err.message, "err");
    return;
  }
  if (!restoreLocal()) {
    await loadExample();
  } else {
    renderAll();
    setStatus("已恢复上次编辑的管线（结果需重新运行）", "");
  }
})();
