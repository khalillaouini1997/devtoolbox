"use strict";
const $ = (id) => document.getElementById(id);
const CATS = ["Converters","Code Converters","Formatters","Minifiers","Validators","Viewers",
              "Encoders/Decoders","Cryptography","Utilities","Network","QR Code","REST Client","Previewers"];
const ZONES = ["UTC","Africa/Tunis","Africa/Algiers","Africa/Cairo","Europe/Paris","Europe/London",
               "America/New_York","America/Chicago","America/Los_Angeles","Asia/Dubai","Asia/Kolkata",
               "Asia/Singapore","Asia/Tokyo","Australia/Sydney"];

let api = null;
let TOOLS = [], byId = new Map();
let favorites = new Set(), recents = [], theme = "dark", themeMode = "dark", favOnly = false;
let tabs = new Map(), tabOrder = [], activeId = null; // activeId holds a tab UID (toolId#n); duplicates allowed
let tabCounter = 0;
function activeTool(){ const st = tabs.get(activeId); return st ? st.tool : null; }
let editors = {};
let optControls = new Map();
let runTimer = null, viewerTimer = null, diffTimer = null, regexTimer = null, previewTimer = null;
let clockZones = ["UTC","Europe/Paris","America/New_York","Asia/Tokyo"];
let lastQrB64 = null, clockStarted = false, restLoaded = false;

/* ---------------- bridge ---------------- */
function waitApi(){
  return new Promise((resolve)=>{
    if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
    const onReady = ()=>{ if (window.pywebview && window.pywebview.api){ cleanup(); resolve(window.pywebview.api);} };
    const iv = setInterval(onReady, 60);
    function cleanup(){ clearInterval(iv); document.removeEventListener("pywebviewready", onReady); }
    document.addEventListener("pywebviewready", onReady);
    setTimeout(()=>{ if (window.pywebview && window.pywebview.api){ cleanup(); resolve(window.pywebview.api);} }, 8000);
  });
}
function toast(msg){
  const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(t._h); t._h = setTimeout(()=>t.classList.add("hidden"), 2200);
}
function setStatus(text, isError){
  const el = $("status-text");
  el.textContent = text;
  el.classList.toggle("error", !!isError);
}

/* ---------------- Monaco ---------------- */
function loadMonaco(){
  return new Promise((resolve)=>{
    if (!window.require) return resolve(false);
    require.config({ paths: { vs: "vendor/monaco/vs" } });
    require(["vs/editor/editor.main"], ()=>resolve(true), ()=>resolve(false));
  });
}
function monacoTheme(){ return theme === "dark" ? "vs-dark" : "vs"; }
function langFor(tool, io){
  const id = tool.id;
  const byFormat = {json:"json",yaml:"yaml",xml:"xml",toml:"ini",csv:"plaintext",tsv:"plaintext",
                    toon:"plaintext",sql:"sql",html:"html",md:"markdown"};
  const parts = id.split("-to-");
  if (parts.length === 2){
    const lang = io === "in" ? byFormat[parts[0]] : byFormat[parts[1]];
    if (lang) return lang;
  }
  if (id.startsWith("json-to-")){
    const m = {"java":"java","csharp":"csharp","typescript":"typescript","python":"python",
               "dart":"dart","kotlin":"kotlin","swift":"swift","go":"go"};
    const target = id.slice("json-to-".length);
    if (io === "out" && m[target]) return m[target];
    return "json";
  }
  if (id.startsWith("curl-to-")){
    const m = {"java":"java","csharp":"csharp","typescript":"typescript","python":"python",
               "kotlin":"kotlin","php":"php","ruby":"ruby","rust":"rust","swift":"swift","go":"go","javascript":"javascript"};
    const target = id.slice("curl-to-".length);
    if (io === "out" && m[target]) return m[target];
    return "shell";
  }
  for (const f of Object.keys(byFormat)){
    if (id.includes(f)) return byFormat[f];
  }
  return "plaintext";
}
function setEditorLang(editor, lang){
  if (!editor) return;
  try { monaco.editor.setModelLanguage(editor.getModel(), lang); } catch(e){}
}
function makeEditor(elId, opts){
  const el = $(elId);
  if (!el || typeof monaco === "undefined") return null;
  return monaco.editor.create(el, Object.assign({
    theme: monacoTheme(), fontFamily: "'JetBrains Mono','Cascadia Code',Consolas,monospace",
    fontSize: 13, automaticLayout: true, scrollBeyondLastLine: false,
    minimap: {enabled: false}, padding: {top: 8},
  }, opts || {}));
}
function layoutEditors(){
  requestAnimationFrame(()=>{ for (const k in editors){ try{ editors[k].layout(); }catch(e){} } });
}

/* ---------------- sidebar / tabs ---------------- */
function buildSidebar(){
  const tree = $("tool-tree");
  tree.innerHTML = "";
  const q = $("search").value.trim().toLowerCase();
  let shown = 0;
  for (const cat of CATS){
    const items = TOOLS.filter(t => t.category === cat &&
      (!favOnly || favorites.has(t.id)) &&
      (!q || t.title.toLowerCase().includes(q) || t.id.includes(q) || t.description.toLowerCase().includes(q)));
    if (!items.length) continue;
    const det = document.createElement("details");
    det.className = "cat"; det.open = true;
    const sum = document.createElement("summary");
    sum.innerHTML = `${cat} <span class="count">(${items.length})</span>`;
    det.appendChild(sum);
    for (const t of items){
      shown++;
      const b = document.createElement("button");
      b.className = "tool-item" + (t.id === (activeTool() && activeTool().id) ? " active" : "");
      b.innerHTML = `${favorites.has(t.id) ? "★ " : ""}${escapeHtml(t.title)}${t.pro ? ' <span class="pro-badge">PRO</span>' : ""}`;
      b.title = t.id + (t.pro ? " (Pro)" : "");
      b.onclick = ()=>openTool(t.id);
      b.addEventListener("auxclick", (e)=>{ if (e.button === 1){ e.preventDefault(); openTool(t.id, true); } });
      det.appendChild(b);
    }
    tree.appendChild(det);
  }
  $("tool-count").textContent = `${shown} tools`;
}
function renderTabs(){
  const bar = $("tabbar");
  bar.innerHTML = "";
  for (const uid of tabOrder){
    const st = tabs.get(uid); if (!st) continue;
    const t = st.tool;
    const el = document.createElement("div");
    el.className = "tab" + (uid === activeId ? " active" : "");
    el.innerHTML = `<span>${(favorites.has(t.id)?"★ ":"")}${escapeHtml(t.title)}${t.pro ? ' <span class="pro-badge">PRO</span>' : ""}</span>`;
    const x = document.createElement("button");
    x.className = "close"; x.textContent = "×"; x.title = "Close tab";
    x.onclick = (e)=>{ e.stopPropagation(); closeTab(uid); };
    el.appendChild(x);
    el.onclick = ()=>selectTab(uid);
    bar.appendChild(el);
  }
  const plus = document.createElement("button");
  plus.className = "tab plus"; plus.textContent = "+"; plus.title = "Duplicate active tool tab";
  plus.onclick = ()=>{ const t = activeTool(); if (t) openTool(t.id, true); };
  bar.appendChild(plus);
}
function escapeHtml(s){ return String(s).replace(/[&<>"']/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }

function saveTabState(){
  if (!activeId) return;
  const st = tabs.get(activeId);
  if (!st) return;
  if (st.tool.kind === "text" && editors.input) st.input = editors.input.getValue();
  if (st.tool.kind === "text" && editors.output) st.output = editors.output.getValue();
  st.opts = gatherOpts();
}
function selectTab(uid){
  const st = tabs.get(uid); if (!st) return;
  saveTabState();
  activeId = uid;
  const tool = st.tool;
  recents = [tool.id, ...recents.filter(r=>r!==tool.id)].slice(0,15);
  api.set_state({recents}).catch(()=>{});
  renderTabs(); buildSidebar();
  $("status-tool").textContent = tool.title;
  showToolView(tool, st);
}
function openTool(id, duplicate){
  const tool = byId.get(id);
  if (!tool) return;
  if (!duplicate){
    for (const uid of tabOrder){
      if (tabs.get(uid).tool.id === id){
        if (uid !== activeId) selectTab(uid);
        return;
      }
    }
  }
  saveTabState();
  const uid = `${id}#${++tabCounter}`;
  tabs.set(uid, {tool, uid, input: tool.sample || "", output: "", opts: null, pendingB64: null});
  tabOrder.push(uid);
  activeId = uid;
  recents = [id, ...recents.filter(r=>r!==id)].slice(0,15);
  api.set_state({recents}).catch(()=>{});
  renderTabs(); buildSidebar();
  $("status-tool").textContent = tool.title;
  showToolView(tool, tabs.get(uid));
}
function closeTab(uid){
  if (uid === activeId) saveTabState();
  tabs.delete(uid);
  tabOrder = tabOrder.filter(x=>x!==uid);
  if (activeId === uid){
    activeId = null;
    if (tabOrder.length) selectTab(tabOrder[tabOrder.length-1]);
    else { showView("view-welcome"); $("status-tool").textContent=""; renderWelcome(); }
  }
  renderTabs(); buildSidebar();
}
function showView(viewId){
  document.querySelectorAll(".view").forEach(v=>v.classList.toggle("hidden", v.id !== viewId));
  setTimeout(layoutEditors, 30);
}
function showToolView(tool, st){
  const k = tool.kind;
  if (k === "viewer") return showViewer(tool, st);
  if (k === "diff") { showView("view-diff"); layoutEditors(); return; }
  if (k === "regex") { showView("view-regex"); layoutEditors(); return; }
  if (k === "clock") { showView("view-clock"); startClock(); return; }
  if (k === "qrgen") { showView("view-qrgen"); return; }
  if (k === "qrread") { showView("view-qrread"); return; }
  if (k === "rest") { showView("view-rest"); loadRest(); return; }
  if (k === "stopwatch") { showView("view-stopwatch"); return; }
  if (k === "deviceinfo") { showView("view-deviceinfo"); renderDeviceInfo(); return; }
  if (k === "keycode") { showView("view-keycode"); return; }
  if (k === "camera") { showView("view-camera"); return; }
  if (k === "emoji") { showView("view-emoji"); renderEmojis(""); return; }
  if (k === "wysiwyg") { showView("view-wysiwyg"); return; }
  if (k === "pdfcheck") { showView("view-pdfcheck"); return; }
  if (k === "preview_html" || k === "preview_md") return showPreview(tool);
  return showText(tool, st);
}

/* ---------------- text tools ---------------- */
function defaultsFor(tool){
  const o = {};
  for (const op of tool.options) o[op.name] = op.default;
  return o;
}
function renderOptions(tool, values){
  const bar = $("options-bar"), row = $("options-row");
  row.innerHTML = ""; optControls = new Map();
  if (!tool.options.length){ bar.classList.add("hidden"); return; }
  bar.classList.remove("hidden");
  for (const op of tool.options){
    const wrap = document.createElement("div");
    wrap.className = "opt" + (op.type === "bool" ? " check" : "");
    const label = document.createElement("label");
    label.textContent = op.label;
    wrap.appendChild(label);
    let control;
    if (op.type === "bool"){
      control = document.createElement("input");
      control.type = "checkbox"; control.checked = !!(values && values[op.name] !== undefined ? values[op.name] : op.default);
      wrap.classList.add("check"); wrap.appendChild(control);
      label.style.order = "2";
    } else if (op.type === "choice"){
      control = document.createElement("select");
      for (const c of op.choices || []){ const o = document.createElement("option"); o.value = c; o.textContent = c; control.appendChild(o); }
      control.value = (values && values[op.name] !== undefined ? values[op.name] : op.default);
      wrap.appendChild(control);
    } else if (op.type === "multi"){
      control = document.createElement("textarea");
      control.rows = 3; control.value = (values && values[op.name] !== undefined ? values[op.name] : op.default) || "";
      wrap.appendChild(control);
    } else {
      control = document.createElement("input");
      control.type = op.type === "int" ? "number" : "text";
      control.value = (values && values[op.name] !== undefined ? values[op.name] : op.default);
      wrap.appendChild(control);
    }
    control.addEventListener("input", debounceRun);
    control.addEventListener("change", debounceRun);
    optControls.set(op.name, {op, control});
    row.appendChild(wrap);
  }
}
function gatherOpts(){
  const out = {};
  for (const [name, {op, control}] of optControls){
    if (op.type === "bool") out[name] = control.checked;
    else if (op.type === "int"){ const v = parseInt(control.value,10); out[name] = Number.isNaN(v) ? op.default : v; }
    else out[name] = control.value;
  }
  return out;
}
function debounceRun(){
  if (!activeId) return;
  const tool = activeTool();
  if (!tool || !tool.auto) return;
  clearTimeout(runTimer);
  runTimer = setTimeout(runActive, 350);
}
async function runActive(){
  const tool = activeTool();
  if (!tool || tool.kind !== "text") return;
  const st = tabs.get(activeId);
  const text = editors.input ? editors.input.getValue() : "";
  if (tool.file_mode === "decode_file"){
    const res = await api.decode_to_base64(text);
    if (res.ok){
      st.pendingB64 = res.base64;
      editors.output.setValue(`(binary file: ${res.size} bytes — use Save output…)\n`);
      setStatus("OK — binary ready to save", false);
    } else setStatus("Error: " + res.error, true);
    return;
  }
  const res = await api.run_tool(tool.id, text, gatherOpts());
  if (res.ok){
    editors.output.setValue(res.output);
    st.output = res.output;
    if (tool.file_mode === "encode_file") st.pendingB64 = null;
    setStatus("OK", false);
  } else {
    setStatus("Error: " + res.error, true);
  }
}
function showText(tool, st){
  showView("view-text");
  $("text-title").textContent = tool.title;
  $("text-desc").textContent = tool.description || "";
  $("btn-fav").textContent = favorites.has(tool.id) ? "★ Favorite" : "☆ Favorite";
  $("input-file-label").textContent = "";
  renderOptions(tool, st.opts || defaultsFor(tool));
  if (editors.input){
    setEditorLang(editors.input, langFor(tool, "in"));
    setEditorLang(editors.output, langFor(tool, "out"));
    editors.input.setValue(st.input || "");
    editors.output.setValue(st.output || "");
  }
  layoutEditors();
  if (tool.auto) debounceRun();
  else if (st.output) setStatus("OK", false);
}

/* ---------------- viewer ---------------- */
function showViewer(tool, st){
  showView("view-viewer");
  $("viewer-title").textContent = tool.title;
  if (editors.viewer){
    setEditorLang(editors.viewer, langFor(tool, "in"));
    if (editors.viewer.getValue() !== (st.input || "")) editors.viewer.setValue(st.input || "");
  }
  layoutEditors();
  rebuildViewer();
}
let viewerValues = [];
function renderTree(el, key, value, depth){
  const wrap = document.createElement("div");
  if (depth > 14) { wrap.className = "scalar"; wrap.textContent = `${key}: …`; return wrap; }
  if (value && typeof value === "object"){
    const isArr = Array.isArray(value);
    const det = document.createElement("details"); det.open = depth < 2;
    const sum = document.createElement("summary");
    const idx = viewerValues.length; viewerValues.push(value);
    sum.textContent = `${key} ${isArr ? `(${value.length} items)` : `(${Object.keys(value).length} keys)`}`;
    sum.dataset.idx = idx;
    det.appendChild(sum);
    const entries = isArr ? value.map((v,i)=>[`[${i}]`, v]) : Object.entries(value);
    for (const [k,v] of entries) det.appendChild(renderTree(el, k, v, depth+1));
    return det;
  }
  const d = document.createElement("div");
  d.className = "scalar";
  d.textContent = `${key}: ${typeof value === "string" ? JSON.stringify(value) : String(value)}`;
  const idx = viewerValues.length; viewerValues.push(value);
  d.dataset.idx = idx;
  return d;
}
async function rebuildViewer(){
  const tool = activeTool();
  if (!tool || tool.kind !== "viewer" || !editors.viewer) return;
  const res = await api.parse_data(tool.id, editors.viewer.getValue());
  const treeEl = $("viewer-tree");
  treeEl.innerHTML = ""; viewerValues = [];
  if (!res.ok){
    treeEl.textContent = res.error;
    setStatus("Error: " + res.error, true);
    return;
  }
  setStatus("OK", false);
  const st = tabs.get(activeId); if (st) st.input = editors.viewer.getValue();
  treeEl.appendChild(renderTree(treeEl, "(root)", res.data, 0));
  treeEl.querySelectorAll("summary,.scalar").forEach(n=>{
    n.addEventListener("click", ()=>{
      const v = viewerValues[Number(n.dataset.idx)];
      $("viewer-detail").textContent = JSON.stringify(v, null, 2);
      treeEl.querySelectorAll(".sel").forEach(x=>x.classList.remove("sel"));
      n.classList.add("sel");
    });
  });
}

/* ---------------- diff / regex ---------------- */
async function runDiff(){
  if (!editors.diffA) return;
  const res = await api.diff_texts(editors.diffA.getValue(), editors.diffB.getValue(), 3);
  $("diff-out").textContent = res.output || "";
}
async function runRegex(){
  const flags = [...document.querySelectorAll("#regex-flags input:checked")].map(i=>i.value).join("");
  const res = await api.regex_test($("regex-pattern").value, flags, $("regex-subject").value, $("regex-repl").value);
  $("regex-out").textContent = res.ok ? res.output : "Error: " + res.error;
}

/* ---------------- clock ---------------- */
function renderClock(){
  const list = $("clock-list");
  list.innerHTML = "";
  for (const z of clockZones){
    let t = "—";
    try { t = new Intl.DateTimeFormat("en-GB",{timeZone:z,weekday:"short",year:"numeric",month:"short",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false}).format(new Date()); }catch(e){}
    const row = document.createElement("div"); row.className = "clock-row";
    row.innerHTML = `<span class="zone">${escapeHtml(z)}</span><span class="time">${escapeHtml(t)}</span>`;
    const rm = document.createElement("button"); rm.className = "btn ghost remove"; rm.textContent = "×"; rm.title = "Remove zone";
    rm.onclick = ()=>{ clockZones = clockZones.filter(x=>x!==z); renderClock(); };
    row.appendChild(rm);
    list.appendChild(row);
  }
}
function startClock(){
  renderClock();
  if (!clockStarted){ clockStarted = true; setInterval(()=>{ if (!$("view-clock").classList.contains("hidden")) renderClock(); }, 1000); }
}

/* ---------------- QR ---------------- */
async function generateQr(){
  const res = await api.qr_generate($("qr-kind").value, $("qr-content").value, $("qr-dark").value, $("qr-light").value);
  if (!res.ok){ setStatus("Error: " + res.error, true); return; }
  lastQrB64 = res.png_base64;
  $("qr-img").src = "data:image/png;base64," + res.png_base64;
  $("qr-payload").textContent = "Payload: " + res.payload;
  setStatus("OK", false);
}
function fileToBase64(file){
  return new Promise((resolve, reject)=>{
    const r = new FileReader();
    r.onload = ()=>{
      const bytes = new Uint8Array(r.result);
      let bin = "";
      for (let i=0;i<bytes.length;i+=0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i+0x8000));
      resolve(btoa(bin));
    };
    r.onerror = reject;
    r.readAsArrayBuffer(file);
  });
}
async function readQrFile(file){
  if (!file) return;
  $("qr-out").textContent = "Decoding…";
  const b64 = await fileToBase64(file);
  const res = await api.qr_read(b64, file.name);
  $("qr-out").textContent = res.ok ? res.output : "Error: " + res.error;
  setStatus(res.ok ? "OK" : "Error: " + res.error, !res.ok);
}

/* ---------------- REST ---------------- */
async function loadRest(force){
  if (restLoaded && !force) return;
  restLoaded = true;
  const data = await api.rest_list();
  const sel = $("rest-saved");
  sel.innerHTML = "";
  for (const name of Object.keys(data).sort()){
    const o = document.createElement("option"); o.value = name; o.textContent = name; sel.appendChild(o);
  }
  sel._data = data;
}
async function sendRest(){
  $("rest-out").textContent = "Sending…";
  const res = await api.rest_send($("rest-method").value, $("rest-url").value, $("rest-headers").value, $("rest-body").value);
  if (!res.ok){ $("rest-out").textContent = "Error: " + res.error; setStatus("Error: " + res.error, true); return; }
  const lines = [`${res.status} ${res.reason}`, ""];
  for (const [k,v] of res.headers) lines.push(`${k}: ${v}`);
  lines.push("", res.body);
  $("rest-out").textContent = lines.join("\n");
  setStatus(`${res.status} ${res.reason}`, res.status >= 400);
}

/* ---------------- preview ---------------- */
async function renderPreview(){
  const tool = activeTool();
  if (!tool) return;
  const src = $("preview-source").value;
  let html = src;
  if (tool.kind === "preview_md"){
    const res = await api.md_html(src);
    html = res.output || "";
  }
  if (!/<html/i.test(html)) html = "<!DOCTYPE html><html><body>" + html + "</body></html>";
  $("preview-frame").srcdoc = html;
}
function showPreview(tool){
  showView("view-preview");
  $("preview-title").textContent = tool.kind === "preview_html" ? "HTML Preview" : "Markdown Preview";
  const st = tabs.get(tool.id);
  if ($("preview-source").value !== (st.input || "")) $("preview-source").value = st.input || "";
  renderPreview();
}

/* ---------------- welcome ---------------- */
function fillChips(wrap, ids){
  wrap.innerHTML = "";
  let count = 0;
  for (const id of ids.slice(0, 8)){
    const t = byId.get(id); if (!t) continue;
    const b = document.createElement("button");
    b.textContent = (favorites.has(id) ? "★ " : "") + t.title;
    b.onclick = ()=>openTool(id);
    wrap.appendChild(b);
    count++;
  }
  return count;
}
function renderWelcome(){
  const stats = $("welcome-stats");
  if (stats) stats.textContent = `${TOOLS.length} tools · ${TOOLS.filter(t=>t.kind==="text").length} in CLI & MCP · 100% offline`;
  fillChips($("welcome-recent"), recents.length ? recents : ["json-to-yaml","json-format","jwt-decoder","uuid","qr-generator"]);
  const favWrap = $("welcome-fav-wrap");
  const favCount = fillChips($("welcome-favorites"), [...favorites]);
  favWrap.classList.toggle("hidden", favCount === 0);
  const grid = $("welcome-categories");
  grid.innerHTML = "";
  for (const cat of CATS){
    const items = TOOLS.filter(t=>t.category === cat);
    if (!items.length) continue;
    const card = document.createElement("button");
    card.className = "cat-card";
    card.innerHTML = `<span class="cat-name">${escapeHtml(cat)}</span><span class="cat-count">${items.length} tools</span><span class="cat-first">${escapeHtml(items[0].title)}</span>`;
    card.onclick = ()=>{
      favOnly = false;
      const fb = $("btn-favorites"); if (fb) fb.classList.remove("active");
      $("search").value = "";
      buildSidebar();
      openTool(items[0].id);
    };
    grid.appendChild(card);
  }
  syncThemeButtons();
}

/* ---------------- palette ---------------- */
let palItems = [], palSel = 0;
function openPalette(){
  $("palette").classList.remove("hidden");
  $("palette-input").value = "";
  renderPalette("");
  $("palette-input").focus();
}
function closePalette(){ $("palette").classList.add("hidden"); }
function renderPalette(q){
  const list = $("palette-list");
  list.innerHTML = "";
  palItems = TOOLS.filter(t=>!q || t.title.toLowerCase().includes(q.toLowerCase()) || t.id.includes(q.toLowerCase()))
    .sort((a,b)=>{
      const fa=favorites.has(a.id)?0:1, fb=favorites.has(b.id)?0:1;
      return fa-fb || a.title.localeCompare(b.title);
    });
  palSel = 0;
  palItems.slice(0,60).forEach((t,i)=>{
    const d = document.createElement("div");
    d.className = "pal-item" + (i===palSel?" selected":"");
    d.innerHTML = `<span>${(favorites.has(t.id)?"★ ":"")}${escapeHtml(t.title)}</span><span class="cat">${escapeHtml(t.category)}</span>`;
    d.onclick = ()=>{ closePalette(); openTool(t.id); };
    list.appendChild(d);
  });
}
function paletteMove(delta){
  const items = $("palette-list").children;
  if (!items.length) return;
  palSel = Math.max(0, Math.min(items.length-1, palSel+delta));
  [...items].forEach((el,i)=>el.classList.toggle("selected", i===palSel));
  items[palSel].scrollIntoView({block:"nearest"});
}
function paletteChoose(){
  const t = palItems[palSel];
  if (t){ closePalette(); openTool(t.id); }
}

/* ---------------- theme / misc ---------------- */
const ICON_SUN = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const ICON_MOON = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
const ICON_MONITOR = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg>';
function effectiveTheme(){
  if (themeMode === "system")
    return (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light";
  return themeMode;
}
function syncThemeButtons(){
  document.querySelectorAll(".theme-seg button").forEach(b=>{
    b.classList.toggle("active", b.dataset.themeMode === themeMode);
  });
  const icon = $("btn-theme");
  if (icon){
    icon.innerHTML = themeMode === "light" ? ICON_SUN : themeMode === "system" ? ICON_MONITOR : ICON_MOON;
    icon.title = `Theme: ${themeMode} (click to switch)`;
  }
}
function applyTheme(mode, save){
  themeMode = ["dark", "light", "system"].includes(mode) ? mode : "dark";
  theme = effectiveTheme();
  document.documentElement.dataset.theme = theme;
  if (window.monaco) monaco.editor.setTheme(monacoTheme());
  syncThemeButtons();
  if (save && api) api.set_state({theme: themeMode}).catch(()=>{});
}
function cycleTheme(){
  const order = ["dark", "light", "system"];
  applyTheme(order[(order.indexOf(themeMode) + 1) % order.length], true);
}
async function copyText(text){
  try { await navigator.clipboard.writeText(text); return true; }
  catch(e){
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); }catch(_){}
    ta.remove(); return ok;
  }
}
function toggleFavorite(){
  const tool = activeTool(); if (!tool) return;
  if (favorites.has(tool.id)) favorites.delete(tool.id); else favorites.add(tool.id);
  api.set_state({favorites:[...favorites]}).catch(()=>{});
  $("btn-fav").textContent = favorites.has(tool.id) ? "★ Favorite" : "☆ Favorite";
  renderTabs(); buildSidebar(); renderWelcome();
  toast(favorites.has(tool.id) ? "Added to favorites" : "Removed from favorites");
}

/* ---------------- special panels: stopwatch/device/keycode/camera/emoji/wysiwyg/pdf ---------------- */
let swRunning = false, swStartTs = 0, swElapsed = 0, swTimer = null;
function swFormat(ms){
  const p = (n, l) => String(n).padStart(l, "0");
  const t = Math.floor(ms);
  return `${p(Math.floor(t/3600000),2)}:${p(Math.floor(t/60000)%60,2)}:${p(Math.floor(t/1000)%60,2)}.${p(t%1000,3)}`;
}
function swTick(){
  const el = $("stopwatch-display");
  if (!el) return;
  el.textContent = swFormat(swElapsed + (swRunning ? performance.now() - swStartTs : 0));
}
function swToggle(){
  if (swRunning){
    swElapsed += performance.now() - swStartTs;
    swRunning = false;
    if (swTimer) clearInterval(swTimer);
    swTimer = null;
    $("sw-toggle").textContent = "Start";
  } else {
    swStartTs = performance.now();
    swRunning = true;
    swTimer = setInterval(swTick, 31);
    $("sw-toggle").textContent = "Stop";
  }
  swTick();
}
function swReset(){
  swRunning = false; swElapsed = 0;
  if (swTimer) clearInterval(swTimer);
  swTimer = null;
  const b = $("sw-toggle"); if (b) b.textContent = "Start";
  swTick();
}
function renderDeviceInfo(){
  const scr = window.screen, nav = navigator;
  const rows = [
    ["Screen size", `${scr.width} × ${scr.height}`],
    ["Available screen size", `${scr.availWidth} × ${scr.availHeight}`],
    ["Orientation angle", scr.orientation ? `${scr.orientation.angle}° (${scr.orientation.type})` : "-"],
    ["Color depth", `${scr.colorDepth}-bit`],
    ["Pixel ratio", window.devicePixelRatio],
    ["Window size", `${window.innerWidth} × ${window.innerHeight}`],
    ["Browser vendor", nav.vendor || "-"],
    ["Platform", nav.platform || "-"],
    ["User agent", nav.userAgent],
    ["Language", nav.language || "-"],
    ["Languages", (nav.languages || []).join(", ") || "-"],
    ["CPU cores", nav.hardwareConcurrency != null ? nav.hardwareConcurrency : "-"],
    ["Device memory", nav.deviceMemory ? nav.deviceMemory + " GB (approx.)" : "-"],
    ["Touch points", nav.maxTouchPoints != null ? nav.maxTouchPoints : "-"],
    ["Cookies enabled", nav.cookieEnabled ? "Yes" : "No"],
    ["Online", nav.onLine ? "Yes" : "No"],
  ];
  $("deviceinfo-list").innerHTML = rows.map(([k,v]) =>
    `<div class="clock-row"><span class="zone">${escapeHtml(k)}</span><span>${escapeHtml(String(v))}</span></div>`).join("");
}
function onKeydown(e){
  e.preventDefault();
  const mods = [e.ctrlKey && "Ctrl", e.shiftKey && "Shift", e.altKey && "Alt", e.metaKey && "Meta"].filter(Boolean).join(" + ");
  const rows = [["Key", e.key], ["Key name", e.key], ["Keycode", e.keyCode || e.which],
                ["Code", e.code], ["Location", e.location], ["Modifiers", mods || "-"]];
  $("keycode-fields").innerHTML = rows.map(([k,v]) =>
    `<div class="clock-row"><span class="zone">${escapeHtml(k)}</span><span class="mono">${escapeHtml(String(v))}</span></div>`).join("");
  $("keycode-box").textContent = e.key === " " ? "(space)" : e.key;
}
let camStream = null, camRecorder = null, camChunks = [], camWired = false;
function initCamera(){
  if (camWired) return;
  camWired = true;
  const video = $("camera-video"), status = $("camera-status");
  $("camera-start").onclick = async () => {
    try {
      camStream = await navigator.mediaDevices.getUserMedia({video: true, audio: false});
      video.srcObject = camStream; video.controls = false;
      $("camera-download").classList.add("hidden");
      $("camera-record").disabled = false;
      status.textContent = "Camera running.";
    } catch (err) { status.textContent = "Camera error: " + err.message; }
  };
  $("camera-record").onclick = () => {
    camChunks = [];
    const mime = (window.MediaRecorder && MediaRecorder.isTypeSupported("video/webm")) ? "video/webm" : "";
    camRecorder = new MediaRecorder(camStream, mime ? {mimeType: mime} : undefined);
    camRecorder.ondataavailable = (e) => { if (e.data.size) camChunks.push(e.data); };
    camRecorder.onstop = () => {
      const blob = new Blob(camChunks, {type: (camRecorder && camRecorder.mimeType) || "video/webm"});
      video.srcObject = null; video.src = URL.createObjectURL(blob); video.controls = true;
      const dl = $("camera-download"); dl.href = URL.createObjectURL(blob); dl.classList.remove("hidden");
      $("camera-record").disabled = false; $("camera-stop").disabled = true;
      status.textContent = "Recording ready to download.";
    };
    camRecorder.start();
    $("camera-record").disabled = true; $("camera-stop").disabled = false;
    status.textContent = "Recording…";
  };
  $("camera-stop").onclick = () => { if (camRecorder && camRecorder.state !== "inactive") camRecorder.stop(); };
}
const EMOJI_RANGES = [[0x203C,0x203C],[0x2049,0x2049],[0x2122,0x2122],[0x2139,0x2139],[0x2194,0x21AA],
  [0x231A,0x23FA],[0x24C2,0x24C2],[0x25AA,0x25AB],[0x25B6,0x25B6],[0x2600,0x27BF],[0x2934,0x2935],
  [0x3030,0x3030],[0x303D,0x303D],[0x3297,0x3297],[0x3299,0x3299],[0x1F000,0x1F02F],[0x1F0CF,0x1F0CF],
  [0x1F170,0x1F189],[0x1F191,0x1F19A],[0x1F201,0x1F251],[0x1F300,0x1F5FF],[0x1F600,0x1F64F],
  [0x1F680,0x1F6FF],[0x1F900,0x1F9FF],[0x1FA70,0x1FAFF]];
let _emojiCache = null;
function emojiChars(){
  if (!_emojiCache){
    _emojiCache = [];
    for (const [a,b] of EMOJI_RANGES) for (let cp = a; cp <= b; cp++){
      try { _emojiCache.push(String.fromCodePoint(cp)); } catch(e){}
    }
  }
  return _emojiCache;
}
function renderEmojis(q){
  const grid = $("emoji-grid");
  if (!grid) return;
  grid.innerHTML = "";
  const query = (q || "").trim().toUpperCase().replace(/^U\+/, "");
  let shown = 0;
  for (const ch of emojiChars()){
    const hex = ch.codePointAt(0).toString(16).toUpperCase().padStart(4, "0");
    if (query && !hex.includes(query)) continue;
    const b = document.createElement("button");
    b.className = "emoji-btn"; b.textContent = ch; b.title = "U+" + hex;
    b.onclick = async () => { const ok = await copyText(ch); toast(ok ? `Copied ${ch}` : "Copy failed"); };
    grid.appendChild(b);
    if (++shown >= 300) break;
  }
  if (!shown) grid.textContent = "No emojis match.";
}
async function readPdfFile(file){
  if (!file) return;
  $("pdf-out").textContent = "Analyzing…";
  const b64 = await fileToBase64(file);
  const res = await api.pdf_check(b64);
  $("pdf-out").textContent = res.ok ? res.output : "Error: " + res.error;
  setStatus(res.ok ? "OK" : "Error: " + res.error, !res.ok);
}

/* ---------------- licensing ---------------- */
async function refreshTools(){
  TOOLS = await api.list_tools();
  byId = new Map(TOOLS.map(t=>[t.id,t]));
  buildSidebar(); renderTabs();
}
async function openLicense(){
  const st = await api.license_status();
  const el = $("license-status");
  if (!st.enabled) el.textContent = "Licensing is not enabled in this build — every tool is available.";
  else if (st.active) el.textContent = "Active — licensed to " + ((st.payload && st.payload.licensee) || "");
  else el.textContent = "No active license — free tools only." + (st.error ? " (" + st.error + ")" : "");
  $("license-modal").classList.remove("hidden");
  $("license-key").focus();
}
async function doActivate(){
  const res = await api.activate_license($("license-key").value.trim());
  if (res.ok){
    toast("License activated");
    $("license-key").value = "";
    await refreshTools();
    await openLicense();
  } else {
    toast("Activation failed: " + res.error);
  }
}

/* ---------------- init ---------------- */
async function init(){
  try{
    api = await waitApi();
    const st = await api.get_state();
    // defensive: some bridges mangle empty-list first values; never trust shapes blindly
    favorites = new Set(Array.isArray(st.favorites) ? st.favorites : []);
    recents = Array.isArray(st.recents) ? st.recents
      : (st.favorites && Array.isArray(st.favorites.recents) ? st.favorites.recents : []);
    TOOLS = await api.list_tools();
    byId = new Map(TOOLS.map(t=>[t.id,t]));
    applyTheme(["dark", "light", "system"].includes(st.theme) ? st.theme
      : (st.favorites && ["dark", "light", "system"].includes(st.favorites.theme) ? st.favorites.theme : "dark"), false);

    const hasMonaco = await loadMonaco();
    if (hasMonaco && window.monaco){
      editors.input = makeEditor("editor-input", {minimap:{enabled:true,maxColumn:90}});
      editors.output = makeEditor("editor-output", {readOnly:true});
      editors.viewer = makeEditor("editor-viewer", {});
      editors.diffA = makeEditor("editor-diff-a", {});
      editors.diffB = makeEditor("editor-diff-b", {});
      editors.input.onDidChangeModelContent(()=>debounceRun());
      editors.viewer.onDidChangeModelContent(()=>{
        clearTimeout(viewerTimer); viewerTimer = setTimeout(rebuildViewer, 350);
      });
      editors.diffA.onDidChangeModelContent(()=>{ clearTimeout(diffTimer); diffTimer=setTimeout(runDiff,300); });
      editors.diffB.onDidChangeModelContent(()=>{ clearTimeout(diffTimer); diffTimer=setTimeout(runDiff,300); });
      editors.diffA.setValue("line one\nline two\nline three");
      editors.diffB.setValue("line one\nline TWO changed\nline three\nline four");
    } else {
      setStatus("Error: Monaco editor failed to load", true);
    }

    buildSidebar();
    renderWelcome();

    $("search").addEventListener("input", buildSidebar);
    $("btn-tools").onclick = ()=>{
      document.body.classList.toggle("sidebar-hidden");
      $("btn-tools").classList.toggle("active", !document.body.classList.contains("sidebar-hidden"));
      setTimeout(layoutEditors, 40);
    };
    $("btn-favorites").onclick = (e)=>{
      favOnly = !favOnly;
      e.currentTarget.classList.toggle("active", favOnly);
      buildSidebar();
    };
    $("btn-palette").onclick = openPalette;
    $("btn-theme").onclick = cycleTheme;
    $("welcome-search").onclick = openPalette;
    document.querySelectorAll(".theme-seg button").forEach((b)=>{
      b.onclick = ()=>applyTheme(b.dataset.themeMode, true);
    });
    if (window.matchMedia){
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const onMq = ()=>{ if (themeMode === "system") applyTheme("system", false); };
      if (mq.addEventListener) mq.addEventListener("change", onMq);
    }

    $("btn-run").onclick = runActive;
    $("btn-sample").onclick = ()=>{
      const tool = activeTool(); if (!tool) return;
      editors.input.setValue(tool.sample || "");
    };
    $("btn-clear").onclick = ()=>{ editors.input.setValue(""); editors.input.focus(); };
    $("btn-copy").onclick = async ()=>{
      const ok = await copyText(editors.output.getValue());
      toast(ok ? "Output copied" : "Copy failed");
    };
    $("btn-fav").onclick = toggleFavorite;
    $("btn-open").onclick = async ()=>{
      const tool = activeTool(); if (!tool) return;
      if (tool.file_mode === "encode_file" || tool.file_mode === "decode_file"){
        // streamed path-to-path in Python: safe for huge files, nothing crosses the bridge
        const res = tool.file_mode === "encode_file" ? await api.encode_file_dialog() : await api.decode_file_dialog();
        if (!res.ok){ if (!res.cancelled) setStatus("Error: " + res.error, true); return; }
        editors.output.setValue(`${tool.file_mode === "encode_file" ? "Encoded" : "Decoded"} ${res.size} bytes\n${res.path}\n→ ${res.out_path}\n`);
        setStatus("OK", false);
        toast("Done — output written to file");
        return;
      }
      const res = await api.open_file_dialog(false);
      if (!res.ok){ if (!res.cancelled) setStatus("Error: " + res.error, true); return; }
      $("input-file-label").textContent = "— " + res.path;
      editors.input.setValue(res.text || "");
    };
    $("btn-save").onclick = async ()=>{
      const tool = activeTool(); if (!tool) return;
      const st2 = tabs.get(activeId);
      let res;
      if (tool.file_mode === "decode_file" && st2 && st2.pendingB64){
        res = await api.save_file_dialog("", "decoded.bin", st2.pendingB64);
      } else {
        res = await api.save_file_dialog(editors.output.getValue(), tool.id + ".txt");
      }
      if (res.ok) toast("Saved to " + res.path);
      else if (!res.cancelled) setStatus("Error: " + res.error, true);
    };

    // splitter drag
    const splitter = $("splitter"), splitBox = $("editors-split");
    splitter.addEventListener("mousedown", (e)=>{
      e.preventDefault();
      const rect = splitBox.getBoundingClientRect();
      const move = (ev)=>{
        const pct = Math.max(15, Math.min(85, (ev.clientX-rect.left)/rect.width*100));
        splitBox.style.gridTemplateColumns = pct + "% 6px " + (100-pct) + "%";
      };
      const up = ()=>{ document.removeEventListener("mousemove", move); document.removeEventListener("mouseup", up); layoutEditors(); };
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });

    // regex events
    for (const id of ["regex-pattern","regex-repl","regex-subject"]){
      $(id).addEventListener("input", ()=>{ clearTimeout(regexTimer); regexTimer=setTimeout(runRegex,300); });
    }
    $("regex-flags").addEventListener("change", runRegex);
    runRegex();

    // clock
    const sel = $("clock-add-select");
    for (const z of ZONES){ const o=document.createElement("option"); o.value=z; o.textContent=z; sel.appendChild(o); }
    $("clock-add").onclick = ()=>{ const z=sel.value; if (z && !clockZones.includes(z)){ clockZones.push(z); renderClock(); } };

    // QR
    $("qr-generate").onclick = generateQr;
    $("qr-save").onclick = async ()=>{
      if (!lastQrB64) await generateQr();
      if (!lastQrB64) return;
      const res = await api.save_file_dialog("", "qr.png", lastQrB64);
      if (res.ok) toast("Saved QR PNG");
    };
    $("qr-file").addEventListener("change", (e)=>readQrFile(e.target.files[0]));
    const drop = $("qr-drop");
    drop.addEventListener("dragover", (e)=>{ e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", ()=>drop.classList.remove("over"));
    drop.addEventListener("drop", (e)=>{ e.preventDefault(); drop.classList.remove("over"); readQrFile(e.dataTransfer.files[0]); });

    // REST
    $("rest-send").onclick = sendRest;
    $("rest-saved").addEventListener("change", async (e)=>{
      const data = await api.rest_list();
      const req = data[e.target.value];
      if (!req) return;
      $("rest-method").value = req.method || "GET";
      $("rest-url").value = req.url || "";
      $("rest-headers").value = req.headers || "";
      $("rest-body").value = req.body || "";
      $("rest-name").value = e.target.value;
    });
    $("rest-save").onclick = async ()=>{
      const name = $("rest-name").value.trim();
      if (!name){ toast("Enter a request name first"); return; }
      await api.rest_save(name, {method:$("rest-method").value, url:$("rest-url").value,
        headers:$("rest-headers").value, body:$("rest-body").value});
      restLoaded = false; loadRest(true);
      toast("Request saved");
    };
    $("rest-delete").onclick = async ()=>{
      const name = $("rest-saved").value;
      if (!name) return;
      await api.rest_delete(name);
      restLoaded = false; loadRest(true);
    };

    // preview
    $("preview-source").addEventListener("input", ()=>{
      clearTimeout(previewTimer); previewTimer = setTimeout(renderPreview, 350);
    });

    // palette
    $("palette-input").addEventListener("input", (e)=>renderPalette(e.target.value));
    $("palette-input").addEventListener("keydown", (e)=>{
      if (e.key === "ArrowDown"){ e.preventDefault(); paletteMove(1); }
      else if (e.key === "ArrowUp"){ e.preventDefault(); paletteMove(-1); }
      else if (e.key === "Enter"){ e.preventDefault(); paletteChoose(); }
      else if (e.key === "Escape"){ closePalette(); }
    });
    $("palette").addEventListener("mousedown", (e)=>{ if (e.target.id === "palette") closePalette(); });

    // special panels wiring
    $("sw-toggle").onclick = swToggle;
    $("sw-reset").onclick = swReset;
    $("emoji-search").addEventListener("input", (e)=>renderEmojis(e.target.value));
    $("keycode-box").addEventListener("keydown", onKeydown);
    initCamera();
    document.querySelectorAll("#wysiwyg-toolbar button").forEach((btn)=>{
      btn.addEventListener("click", ()=>{
        const cmd = btn.dataset.cmd;
        const arg = cmd === "createLink" ? prompt("URL:") : (btn.dataset.arg || null);
        if (cmd === "createLink" && !arg) return;
        document.execCommand(cmd, false, arg);
        $("wysiwyg-out").value = $("wysiwyg-edit").innerHTML;
        $("wysiwyg-edit").focus();
      });
    });
    $("wysiwyg-edit").addEventListener("input", ()=>{ $("wysiwyg-out").value = $("wysiwyg-edit").innerHTML; });
    $("pdf-file").addEventListener("change", (e)=>readPdfFile(e.target.files[0]));
    const pdfDrop = $("pdf-drop");
    pdfDrop.addEventListener("dragover", (e)=>{ e.preventDefault(); pdfDrop.classList.add("over"); });
    pdfDrop.addEventListener("dragleave", ()=>pdfDrop.classList.remove("over"));
    pdfDrop.addEventListener("drop", (e)=>{ e.preventDefault(); pdfDrop.classList.remove("over"); readPdfFile(e.dataTransfer.files[0]); });

    // licensing dialog
    $("btn-license").onclick = openLicense;
    $("license-close").onclick = ()=>$("license-modal").classList.add("hidden");
    $("license-activate").onclick = doActivate;
    $("license-modal").addEventListener("mousedown", (e)=>{ if (e.target.id === "license-modal") e.currentTarget.classList.add("hidden"); });

    // relayout editors on window resize/maximize (WebKitGTK sometimes misses it)
    let resizeTimer = null;
    window.addEventListener("resize", ()=>{
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(layoutEditors, 120);
    });

    // keyboard shortcuts
    window.addEventListener("keydown", (e)=>{
      const mod = e.ctrlKey || e.metaKey;
      if (!mod) return;
      const key = e.key.toLowerCase();
      if (key === "k" || key === "p"){ e.preventDefault(); $("palette").classList.contains("hidden") ? openPalette() : closePalette(); }
      else if (key === "w"){ e.preventDefault(); if (activeId) closeTab(activeId); }
    }, true);

    setStatus(`Ready — ${TOOLS.length} tools`, false);
  } catch(err){
    setStatus("Error: " + err.message, true);
    console.error(err);
  }
}
init();
