import { PCBViewer } from "/static/pcb-renderer.js";
import { validateReply, validateFrames } from "/static/measurement-validation.js";

const state = {
  parsedPcb: null,
  result: null,
  currentSwFile: null,
  currentHwFile: null,
  liveSync: {
    active: false,
    frames: [],
  },
  webSerialPort: null,
  llm: {
    mode: "offline",
    base_url: "https://api.openai.com/v1",
    model: "",
    api_key: "",
  },
};

const $ = (id) => document.getElementById(id);

const miniViewer = new PCBViewer($("miniPcbCanvas"), { interactive: false });
const mainViewer = new PCBViewer($("mainPcbCanvas"), {
  interactive: true,
  onSelectComponent: (comp) => renderComponentInspector(comp),
});

function updateGuideStage(stage) {
  const s1 = $("guideStep1");
  const s2 = $("guideStep2");
  const sv = $("guideStepVerify");
  const s3 = $("guideStep3");
  const ss = $("guideStepSim");
  if (!s1 || !s2 || !s3) return;
  [s1, s2, sv, s3, ss].filter(Boolean).forEach((el) => el.classList.remove("active", "done"));
  if (stage === 1) {
    s1.classList.add("active");
  } else if (stage === 2) {
    s1.classList.add("done");
    s2.classList.add("active");
  } else if (stage === 3) {
    s1.classList.add("done");
    s2.classList.add("done");
    if (sv) sv.classList.add("done");
    s3.classList.add("done");
    if (ss) ss.classList.add("active");
  } else if (stage >= 4) {
    [s1, s2, sv, s3, ss].filter(Boolean).forEach((el) => el.classList.add("done"));
  }
}

function switchMainTab(tab) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  if (tab === "hardware") {
    setTimeout(() => mainViewer.render(), 40);
  }
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function downloadTextFile(filename, content) {
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.split("/").pop();
  a.click();
  URL.revokeObjectURL(url);
}

async function initExamples() {
  try {
    const resp = await fetch("/api/examples");
    const data = await resp.json();
    const sel = $("exampleSelect");
    (data.examples || []).forEach((ex) => {
      const opt = document.createElement("option");
      opt.value = ex.id;
      opt.textContent = `[${ex.badge}] ${ex.title}`;
      sel.appendChild(opt);
    });
  } catch (err) {
    console.error("Failed to load examples", err);
  }
}

async function loadExample(exampleId) {
  if (!exampleId) return;
  try {
    const resp = await fetch(`/api/example?name=${encodeURIComponent(exampleId)}`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "加载示例失败");
    applyParsedPcb(data.pcb);
    if (data.meta && data.meta.recommended_prompt) {
      $("promptInput").value = data.meta.recommended_prompt;
    }
  } catch (err) {
    alert("示例加载失败: " + err.message);
  }
}

function applyParsedPcb(pcb) {
  state.parsedPcb = pcb;
  $("pcbSummaryCard").style.display = "block";
  $("pcbFormatBadge").textContent = pcb.format;
  $("pcbFileName").textContent = pcb.filename;
  $("pcbSizeVal").textContent = `${pcb.board.width_mm}×${pcb.board.height_mm}mm`;
  $("pcbCountsVal").textContent = `${pcb.component_count} / ${pcb.net_count}`;
  $("pcbBusesVal").textContent = (pcb.detected_buses || []).join(", ");

  const connSel = $("connectorSelect");
  connSel.innerHTML = "";
  const connKeys = Object.keys(pcb.connectors || {});
  if (connKeys.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "自动匹配板载接口";
    connSel.appendChild(opt);
  } else {
    connKeys.forEach((k) => {
      const opt = document.createElement("option");
      opt.value = k;
      opt.textContent = `${k} (${pcb.connectors[k].value || pcb.connectors[k].pins.length + "P"})`;
      connSel.appendChild(opt);
    });
  }

  const diagList = $("pcbDiagList");
  diagList.innerHTML = "";
  (pcb.diagnostics || []).forEach((d) => {
    const div = document.createElement("div");
    div.className = `diag-item diag-${d.level || "info"}`;
    div.textContent = d.message;
    diagList.appendChild(div);
  });

  miniViewer.setData(pcb);
  updateGuideStage(2);
}

async function handleFileUpload(file) {
  if (!file) return;
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  const b64 = btoa(binary);

  try {
    const resp = await fetch("/api/parse-pcb", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: file.name, content_b64: b64 }),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) throw new Error(data.error || "PCB 解析失败");
    applyParsedPcb(data.pcb);
  } catch (err) {
    alert("PCB 文件解析失败: " + err.message);
  }
}

function setPipelineRunning(running, trace = null) {
  const stepEls = Array.from(document.querySelectorAll("#pipelineSteps .pipe-step"));
  if (running) {
    $("agentStatusBadge").textContent = "Agent 协同生成中...";
    $("agentStatusBadge").className = "pill pill-warn";
    stepEls.forEach((el, idx) => {
      el.classList.remove("done");
      el.classList.toggle("active", idx === 0);
      el.querySelector(".pipe-head span:last-child").textContent = idx === 0 ? "⏳" : "○";
    });
    return;
  }
  if (trace) {
    $("agentStatusBadge").textContent = "软硬件方案已生成";
    $("agentStatusBadge").className = "pill pill-ok";
    trace.forEach((t, idx) => {
      const el = stepEls[idx];
      if (!el) return;
      el.classList.remove("active");
      el.classList.add("done");
      el.querySelector(".pipe-head span:last-child").textContent = "✓";
      el.querySelector(".pipe-tool").textContent = t.tool;
      el.querySelector(".pipe-detail").textContent = t.detail;
    });
  }
}

async function generateAll() {
  const prompt = $("promptInput").value.trim();
  if (!prompt) {
    alert("请先描述板卡需要测试的功能（或点击模板标签快速填入）。");
    return;
  }

  $("generateBtn").disabled = true;
  setPipelineRunning(true);

  const payload = {
    prompt,
    pcb: state.parsedPcb,
    options: {
      mcu: $("mcuSelect").value,
      logic_voltage: $("voltageSelect").value,
      sample_count: Number($("sampleCountInput").value || 5),
      interval_s: Number($("intervalInput").value || 2),
      connector: $("connectorSelect").value,
    },
    llm: state.llm,
  };

  try {
    const resp = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) throw new Error(data.error || "生成失败");
    state.result = data.result;
    setPipelineRunning(false, data.result.trace);
    renderOutputs(data.result);
    $("exportZipBtn").disabled = false;
  } catch (err) {
    $("agentStatusBadge").textContent = "生成失败";
    $("agentStatusBadge").className = "pill pill-warn";
    alert("AI Agent 生成失败: " + err.message);
  } finally {
    $("generateBtn").disabled = false;
  }
}

function renderOutputs(res) {
  $("emptyOutputState").style.display = "none";
  $("outputContainer").style.display = "block";

  // 1. Overview Tab
  $("summaryBanner").innerHTML = `<strong>AI Agent 方案概述：</strong>${escapeHtml(res.summary)}`;

  const warnBox = $("warningsContainer");
  warnBox.innerHTML = "";
  (res.safety_warnings || []).forEach((w) => {
    const div = document.createElement("div");
    div.className = "diag-item " + (w.includes("相反") || w.includes("缺少") ? "diag-warning" : "diag-ok");
    div.textContent = w;
    warnBox.appendChild(div);
  });

  renderArchitectureSvg(res.plan);

  const tbody = $("wiringTableBody");
  tbody.innerHTML = "";
  (res.wiring_table || []).forEach((row) => {
    const tr = document.createElement("tr");
    const badge = row.status === "ok"
      ? '<span class="pill pill-ok">正常</span>'
      : row.status === "warn"
      ? '<span class="pill pill-warn">交叉警告</span>'
      : '<span class="pill pill-info">待核对</span>';
    tr.innerHTML = `
      <td class="mono">${escapeHtml(row.target_pin)}</td>
      <td class="mono">${escapeHtml(row.target_net)}</td>
      <td class="mono">${escapeHtml(row.signal)}</td>
      <td class="mono">${escapeHtml(row.bridge_terminal)}</td>
      <td class="mono">${escapeHtml(row.mcu_gpio)}</td>
      <td>${badge}</td>
    `;
    tbody.appendChild(tr);
  });

  const checklistBox = $("checklistBox");
  checklistBox.innerHTML = "";
  (res.test_checklist || []).forEach((c, idx) => {
    const div = document.createElement("div");
    div.className = "diag-item diag-info";
    div.textContent = `${idx + 1}. ${c}`;
    checklistBox.appendChild(div);
  });

  // 2. Software Tab
  const swFiles = res.software.files || {};
  const swKeys = Object.keys(swFiles);
  const swTree = $("swFileTree");
  swTree.innerHTML = "";
  swKeys.forEach((fname) => {
    const btn = document.createElement("button");
    btn.className = "file-item";
    btn.textContent = fname;
    btn.onclick = () => selectSwFile(fname);
    swTree.appendChild(btn);
  });
  if (swKeys.length) selectSwFile(swKeys.includes("host_test.py") ? "host_test.py" : swKeys[0]);
  $("simLog").style.display = "none";
  $("simMetrics").style.display = "none";
  $("simWaveform").style.display = "none";
  $("simVerdict").innerHTML = '<span style="color:var(--ink-muted);">就绪：选择正常或故障场景后点击「运行仿真测试」。</span>';
  $("runSimBtn").disabled = false;
  updateGuideStage(3);

  // 3. Hardware Tab
  mainViewer.setData(res.hardware.preview);
  renderPcbQuickChips(res.hardware.preview);
  renderComponentInspector(null);
  renderSchematicSvg(res.hardware.preview, res.plan);

  const bomBody = $("bomTableBody");
  bomBody.innerHTML = "";
  (res.hardware.bom || []).forEach((b) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="mono">${escapeHtml(b.refs)}</td>
      <td class="mono">${escapeHtml(b.value)}</td>
      <td class="mono">${escapeHtml(b.footprint)}</td>
      <td class="mono">${escapeHtml(b.qty)}</td>
      <td class="mono" style="color:#0f6b43; font-weight:700;">${escapeHtml(b.lcsc)}</td>
      <td>${escapeHtml(b.desc)}</td>
    `;
    bomBody.appendChild(tr);
  });

  const hwFiles = res.hardware.files || {};
  const hwKeys = Object.keys(hwFiles);
  const hwTree = $("hwFileTree");
  hwTree.innerHTML = "";
  hwKeys.forEach((fname) => {
    const btn = document.createElement("button");
    btn.className = "file-item";
    btn.textContent = fname;
    btn.onclick = () => selectHwFile(fname);
    hwTree.appendChild(btn);
  });
  if (hwKeys.length) selectHwFile(hwKeys[0]);
}

function highlightWithPattern(src, pattern, classify) {
  let out = "";
  let last = 0;
  let m;
  while ((m = pattern.exec(src)) !== null) {
    if (m.index > last) out += escapeHtml(src.slice(last, m.index));
    const cls = classify(m);
    out += cls ? `<span class="${cls}">${escapeHtml(m[0])}</span>` : escapeHtml(m[0]);
    last = pattern.lastIndex;
  }
  if (last < src.length) out += escapeHtml(src.slice(last));
  return out;
}

function highlightCode(fname, text) {
  const src = text || "";
  if (fname.endsWith(".py")) {
    const pyRe = /(#[^\n]*)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\b(def|class|import|from|return|if|elif|else|for|in|try|except|finally|raise|assert|with|as|True|False|None|and|or|not|while|continue|break|pass|nonlocal)\b|\b(0x[0-9a-fA-F]+|\d+(?:\.\d+)?)\b/g;
    return highlightWithPattern(src, pyRe, (m) => (m[1] ? "tok-cmt" : m[2] ? "tok-str" : m[3] ? "tok-kw" : "tok-num"));
  }
  if (fname.endsWith(".json")) {
    const jsonRe = /("(?:[^"\\]|\\.)*")(?=\s*:)|("(?:[^"\\]|\\.)*")|\b(true|false|null|-?\d+(?:\.\d+)?)\b/g;
    return highlightWithPattern(src, jsonRe, (m) => (m[1] ? "tok-tag" : m[2] ? "tok-str" : "tok-num"));
  }
  if (fname.endsWith(".kicad_pcb") || fname.endsWith(".kicad_sch")) {
    const sexpRe = /(\([a-zA-Z_][a-zA-Z0-9_]*)|("(?:[^"\\]|\\.)*")|\b(-?\d+(?:\.\d+)?)\b/g;
    return highlightWithPattern(src, sexpRe, (m) => (m[1] ? "tok-tag" : m[2] ? "tok-str" : "tok-num"));
  }
  return escapeHtml(src);
}

function selectSwFile(fname) {
  state.currentSwFile = fname;
  $("swCurrentFile").textContent = fname;
  $("swCodePre").innerHTML = highlightCode(fname, state.result.software.files[fname] || "");
  document.querySelectorAll("#swFileTree .file-item").forEach((el) => {
    el.classList.toggle("active", el.textContent === fname);
  });
}

function selectHwFile(fname) {
  state.currentHwFile = fname;
  $("hwCurrentFile").textContent = fname;
  $("hwCodePre").innerHTML = highlightCode(fname, state.result.hardware.files[fname] || "");
  document.querySelectorAll("#hwFileTree .file-item").forEach((el) => {
    el.classList.toggle("active", el.textContent === fname);
  });
}

function renderPcbQuickChips(preview) {
  const box = $("pcbQuickChips");
  if (!box) return;
  box.innerHTML = '<span style="font-size:11.5px; color:var(--ink-muted);">快速定位器件：</span>';
  (preview.components || []).forEach((c) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.dataset.ref = c.ref;
    btn.textContent = `${c.ref} (${c.value})`;
    btn.onclick = () => mainViewer.selectComponentByRef(c.ref);
    box.appendChild(btn);
  });
}

function renderComponentInspector(comp) {
  document.querySelectorAll("#pcbQuickChips .chip").forEach((el) => {
    el.classList.toggle("active-chip", Boolean(comp && el.dataset.ref === comp.ref));
  });
  const bar = $("pcbInspectorBar");
  if (!comp) {
    bar.innerHTML = "<span>提示：支持鼠标滚轮缩放、拖拽平移；点击 PCB 上的器件可查看详细焊盘网络与立创料号。</span>";
    return;
  }
  const pinStr = (comp.pins || []).slice(0, 8).map((p) => `${p.pin}:${p.net || "NC"}`).join(" · ");
  bar.innerHTML = `
    <div>
      <strong class="mono" style="color:#0c3b25;">${escapeHtml(comp.ref)}</strong>
      <span class="mono" style="margin:0 8px; color:var(--ink);">${escapeHtml(comp.value)}</span>
      <span class="pill pill-ok">${escapeHtml(comp.lcsc || "N/A")}</span>
      <span style="color:var(--ink-muted); margin-left:8px;">${escapeHtml(comp.desc || comp.footprint)}</span>
    </div>
    <div class="mono" style="color:var(--ink-muted);">${escapeHtml(pinStr)}${(comp.pins || []).length > 8 ? " ..." : ""}</div>
  `;
}

function renderArchitectureSvg(plan) {
  const busesList = plan.buses || ["I2C"];
  const busesLine1 = busesList.slice(0, 2).join(" / ");
  const busesLine2 = busesList.slice(2).join(" / ");
  const busesAll = busesList.join(" / ");
  const sensors = (plan.sensors || []).join(", ") || "目标外设";
  $("archSvgWrap").innerHTML = `
    <svg viewBox="0 0 920 175" width="100%" height="165" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
          <path d="M0,0 L0,6 L8,3 z" fill="#60a5fa" />
        </marker>
      </defs>
      <rect x="10" y="25" width="205" height="122" rx="10" fill="#121a27" stroke="#3b82f6" stroke-width="1.5"/>
      <text x="112" y="54" fill="#93c5fd" font-size="13" font-weight="bold" text-anchor="middle">上位机软件测试程序</text>
      <text x="112" y="78" fill="#e2e8f0" font-size="11.5" text-anchor="middle">host_test.py / board-debug-agent</text>
      <text x="112" y="99" fill="#94a3b8" font-size="11" text-anchor="middle">• 采样与寄存器断言</text>
      <text x="112" y="118" fill="#94a3b8" font-size="11" text-anchor="middle">• JSON 报告与故障复测</text>

      <line x1="220" y1="86" x2="296" y2="86" stroke="#60a5fa" stroke-width="2" marker-end="url(#arrow)"/>
      <text x="258" y="75" fill="#93c5fd" font-size="10.5" text-anchor="middle">USB CDC</text>
      <text x="258" y="103" fill="#94a3b8" font-size="10" text-anchor="middle">JSON v1</text>

      <rect x="302" y="18" width="248" height="136" rx="10" fill="#10221c" stroke="#10b981" stroke-width="1.5"/>
      <text x="426" y="45" fill="#6ee7b7" font-size="13" font-weight="bold" text-anchor="middle">硬件测试桥接板 PCB (${escapeHtml(plan.mcu)})</text>
      <text x="426" y="67" fill="#e2e8f0" font-size="11.5" text-anchor="middle">MicroPython 固件 + High-Z 默认保护</text>
      <text x="426" y="88" fill="#a7f3d0" font-size="11" text-anchor="middle">• VTref ADC (${escapeHtml(plan.logic_voltage)}) 窗口联锁</text>
      <text x="426" y="108" fill="#a7f3d0" font-size="11" text-anchor="middle">• 电平转换 / 上拉 / 120Ω 终端开关</text>
      <text x="426" y="128" fill="#a7f3d0" font-size="11" text-anchor="middle">• 接口: ${escapeHtml(busesAll)}</text>

      <line x1="556" y1="86" x2="692" y2="86" stroke="#f59e0b" stroke-width="2" marker-end="url(#arrow)"/>
      <text x="624" y="${busesLine2 ? 64 : 74}" fill="#fcd34d" font-size="10.5" text-anchor="middle">${escapeHtml(busesLine1)}</text>
      ${busesLine2 ? `<text x="624" y="78" fill="#fcd34d" font-size="10.5" text-anchor="middle">${escapeHtml(busesLine2)}</text>` : ""}
      <text x="624" y="104" fill="#94a3b8" font-size="10" text-anchor="middle">防呆端子</text>

      <rect x="698" y="25" width="210" height="122" rx="10" fill="#1c1917" stroke="#f59e0b" stroke-width="1.5"/>
      <text x="803" y="54" fill="#fcd34d" font-size="13" font-weight="bold" text-anchor="middle">被测目标板卡 (DUT)</text>
      <text x="803" y="78" fill="#e2e8f0" font-size="11.5" text-anchor="middle">${escapeHtml(plan.target_board_name)}</text>
      <text x="803" y="99" fill="#cbd5e1" font-size="11" text-anchor="middle">器件: ${escapeHtml(sensors)}</text>
      <text x="803" y="118" fill="#cbd5e1" font-size="11" text-anchor="middle">采样: ${plan.sample_count} 次 / ${plan.interval_s}s</text>
    </svg>
  `;
}

function renderSchematicSvg(preview, plan) {
  const comps = preview.components || [];
  const u1 = comps.find((c) => c.ref === "U1");
  const conns = comps.filter((c) => c.ref.startsWith("J"));
  const width = 820;
  const height = Math.max(360, 110 + conns.length * 105);

  let nodesSvg = "";
  if (u1) {
    nodesSvg += `
      <rect x="40" y="55" width="210" height="${Math.max(220, height - 110)}" rx="8" fill="#111c2d" stroke="#60a5fa" stroke-width="1.6"/>
      <text x="145" y="80" fill="#93c5fd" font-size="13" font-weight="bold" text-anchor="middle">U1 · ${escapeHtml(u1.value)}</text>
      <text x="145" y="98" fill="#94a3b8" font-size="10.5" text-anchor="middle">测试桥接主控 (Default High-Z)</text>
    `;
    (u1.pins || []).slice(0, 12).forEach((p, i) => {
      const py = 122 + i * 19;
      nodesSvg += `
        <line x1="250" y1="${py}" x2="295" y2="${py}" stroke="#38bdf8" stroke-width="1.3"/>
        <text x="242" y="${py + 4}" fill="#cbd5e1" font-size="10" text-anchor="end">${escapeHtml(p.net)}</text>
        <text x="256" y="${py - 3}" fill="#94a3b8" font-size="9">${escapeHtml(p.pin)}</text>
      `;
    });
  }

  conns.forEach((j, idx) => {
    const jy = 55 + idx * 105;
    const jh = Math.max(76, (j.pins || []).length * 16 + 24);
    nodesSvg += `
      <rect x="560" y="${jy}" width="215" height="${jh}" rx="8" fill="#18202c" stroke="#f59e0b" stroke-width="1.6"/>
      <text x="667" y="${jy + 20}" fill="#fcd34d" font-size="12.5" font-weight="bold" text-anchor="middle">${escapeHtml(j.ref)} · ${escapeHtml(j.value)}</text>
    `;
    (j.pins || []).forEach((p, pi) => {
      const py = jy + 36 + pi * 15;
      nodesSvg += `
        <line x1="470" y1="${py}" x2="560" y2="${py}" stroke="#10b981" stroke-width="1.3"/>
        <text x="568" y="${py + 3}" fill="#e2e8f0" font-size="10">Pin ${escapeHtml(p.pin)}: ${escapeHtml(p.net)}</text>
      `;
    });
  });

  // Middle protection / transceiver label block
  nodesSvg += `
    <rect x="330" y="90" width="125" height="170" rx="8" fill="#13221d" stroke="#10b981" stroke-dasharray="4 3" stroke-width="1.4"/>
    <text x="392" y="122" fill="#6ee7b7" font-size="12" font-weight="bold" text-anchor="middle">保护与调理级</text>
    <text x="392" y="148" fill="#cbd5e1" font-size="10.5" text-anchor="middle">• VTref 分压采样</text>
    <text x="392" y="170" fill="#cbd5e1" font-size="10.5" text-anchor="middle">• TXS0104 电平转换</text>
    <text x="392" y="192" fill="#cbd5e1" font-size="10.5" text-anchor="middle">• 4.7kΩ I2C 上拉</text>
    <text x="392" y="214" fill="#cbd5e1" font-size="10.5" text-anchor="middle">• 120Ω 终端 + TVS</text>
    <text x="392" y="242" fill="#94a3b8" font-size="10" text-anchor="middle">目标: ${escapeHtml(plan.logic_voltage)}</text>
  `;

  $("schSvgWrap").innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="100%" xmlns="http://www.w3.org/2000/svg">${nodesSvg}</svg>`;
}

async function refreshSerialPorts() {
  const sel = $("serialPortSelect");
  if (!sel) return;
  const previous = sel.value;
  let ports = [];
  try {
    const resp = await fetch("/api/serial/ports");
    const data = await resp.json();
    ports = data.ports || [];
  } catch (err) {
    console.warn("服务器串口列表暂不可用，可继续使用浏览器直连。");
  }
  sel.innerHTML = "";
  if (state.webSerialPort) {
    const opt = document.createElement("option");
    opt.value = "__WEB_SERIAL__";
    opt.textContent = "本机浏览器直连串口（已授权）";
    sel.appendChild(opt);
  }
  ports.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.port;
    opt.textContent = `${p.port} (${p.description})`;
    sel.appendChild(opt);
  });
  if (!ports.length && !state.webSerialPort) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "请点「浏览器直连本机串口」选择设备";
    sel.appendChild(opt);
  }
  if ([...sel.options].some((opt) => opt.value === previous)) sel.value = previous;
}

async function connectWebSerial() {
  if (!("serial" in navigator)) {
    $("simVerdict").innerHTML = '<span class="pill pill-warn">当前浏览器不支持 Web Serial API，请使用最新版 Chrome / Edge（HTTPS 或 127.0.0.1）。</span>';
    return;
  }
  try {
    const port = await navigator.serial.requestPort();
    state.webSerialPort = port;
    await refreshSerialPorts();
    $("serialPortSelect").value = "__WEB_SERIAL__";
    $("simVerdict").innerHTML = '<span class="pill pill-ok">已授权本机串口</span> <span style="margin-left:6px; color:#065f46; font-weight:600;">可直接点击「运行实物通信测试」或「开始实时同步」。</span>';
  } catch (err) {
    if (err && err.name !== "NotFoundError") {
      $("simVerdict").innerHTML = `<span class="pill pill-warn">串口授权失败: ${escapeHtml(err.message)}</span>`;
    }
  }
}

async function runViaWebSerial(plan, count, intervalS) {
  const port = state.webSerialPort;
  if (!port) throw new Error("请先点击「浏览器直连本机串口」选择设备。");
  if (state.serialBusy) throw new Error("串口正在读取，请等待当前任务完成。");
  state.serialBusy = true;
  let writer, reader;
  let buf = "";
  const frames = [];
  const sensors = (plan && plan.sensors) || [];
  const op = sensors.includes("TMP117") && !sensors.includes("AHT20") ? "read_tmp117" : "read_aht20";
  count = Math.max(1, Math.min(10, Math.trunc(count)));
  const reqs = [["bridge_info", {v: 1, id: 1, op: "info"}]];
  for (let i = 0; i < count; i++) reqs.push([`${op}_${i + 1}`, {v: 1, id: i + 2, op}]);
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  async function readJsonLine(timeoutMs = 2500) {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const nl = buf.indexOf("\n");
      if (nl !== -1) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) return JSON.parse(line);
        continue;
      }
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error("serial_timeout");
      let timer;
      let res;
      try {
        res = await Promise.race([
          reader.read(),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("serial_timeout")), remaining); }),
        ]);
      } finally { clearTimeout(timer); }
      if (res.done) throw new Error("serial_closed");
      buf += decoder.decode(res.value, {stream: true});
      if (buf.length > 8192) throw new Error("reply_too_long");
    }
  }
  try {
    if (!port.readable || !port.writable) await port.open({baudRate: 115200});
    writer = port.writable.getWriter();
    reader = port.readable.getReader();
    for (let idx = 0; idx < reqs.length; idx++) {
      const [step, req] = reqs[idx];
      await writer.write(encoder.encode(JSON.stringify(req) + "\n"));
      let rx;
      try {
        rx = await readJsonLine();
        validateReply(req, rx);
      } catch (err) {
        frames.push({step, tx: req, rx, validation_error: err.message});
        break;
      }
      frames.push({step, tx: req, rx});
      if (idx > 0 && idx + 1 < reqs.length && intervalS > 0) await new Promise((resolve) => setTimeout(resolve, intervalS * 1000));
    }
  } finally {
    try {
      if (reader) { try { await reader.cancel(); } finally { reader.releaseLock(); } }
    } finally {
      try { if (writer) writer.releaseLock(); }
      finally {
        try { if (port.readable || port.writable) await port.close(); }
        finally { state.serialBusy = false; }
      }
    }
  }
  let error = frames.find((frame) => frame.validation_error)?.validation_error || null;
  if (!error) {
    try { validateFrames(frames, count, op); } catch (err) { error = err.message; }
  }
  return {
    timestamp: new Date().toISOString(), source: "browser_usb_serial", fault_mode: "hardware_live",
    passed: !error, error,
    advice: error ? `实物读取未通过（${error}），请检查串口、固件和接线。` : `实物读取通过，${count} 次传感器数据已校验。`,
    frames,
  };
}

async function executeHardwareRun(port, plan, count, intervalS) {
  if (port === "__WEB_SERIAL__") {
    return await runViaWebSerial(plan, count, intervalS);
  }
  const resp = await fetch("/api/serial/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ port, plan, count, interval_s: intervalS }),
  });
  const data = await resp.json();
  if (!resp.ok || !data.ok) throw new Error(data.error || "串口验证失败");
  return data.simulation;
}

async function runSimulation() {
  if ($("runSimBtn").disabled) return;
  if (!state.result) {
    $("simVerdict").innerHTML = '<span class="pill pill-warn">请先生成测试方案后再运行验证。</span>';
    return;
  }
  const mode = $("simTransportMode") ? $("simTransportMode").value : "simulation";
  const fault = $("simFaultSelect").value;
  const port = $("serialPortSelect") ? $("serialPortSelect").value : "";

  if (mode === "serial" && !port) {
    $("simVerdict").innerHTML = '<span class="pill pill-warn">未检测到可用串口，请连接 RP2040 后点击「刷新串口」。</span>';
    return;
  }

  $("runSimBtn").disabled = true;
  $("simVerdict").innerHTML = mode === "serial"
    ? `<span class="pill pill-info">正在连接 ${escapeHtml(port)} 执行实物通信验证...</span>`
    : '<span class="pill pill-info">正在运行 USB CDC v1 仿真...</span>';

  try {
    let sim;
    if (mode === "serial") {
      sim = await executeHardwareRun(port, state.result.plan, 3, 0.8);
    } else {
      const resp = await fetch("/api/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan: state.result.plan, fault }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "验证失败");
      sim = data.simulation;
    }
    const vrefFrame = (sim.frames || []).find((f) => f.step === "check_vtref");
    const sensorFrame = [...(sim.frames || [])].reverse().find((f) => f.rx && f.rx.ok && f.rx.result && f.rx.result.temperature_C !== undefined);

    let middleLabel = "VTref 监测";
    let middleValue = "—";
    let middleOk = true;
    if (sensorFrame && mode === "serial") {
      middleLabel = "实测温湿度";
      const r = sensorFrame.rx.result;
      middleValue = r.humidity_pct !== undefined ? `${r.temperature_C} °C / ${r.humidity_pct} %RH` : `${r.temperature_C} °C`;
      middleOk = true;
    } else if (vrefFrame && vrefFrame.rx && vrefFrame.rx.result) {
      middleValue = `${vrefFrame.rx.result.mv} mV (${vrefFrame.rx.result.valid ? "有效" : "异常"})`;
      middleOk = Boolean(vrefFrame.rx.result.valid);
    }

    const metricsEl = $("simMetrics");
    metricsEl.style.display = "grid";
    metricsEl.innerHTML = `
      <div class="stat-box">
        <div class="stat-label">CDC 交互帧数 (${escapeHtml(sim.source || "sim")})</div>
        <div class="stat-value">${(sim.frames || []).length} 帧</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">${middleLabel}</div>
        <div class="stat-value" style="color:${middleOk ? "#0f6b43" : "#b45309"};">${escapeHtml(middleValue)}</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">测试结论</div>
        <div class="stat-value" style="color:${sim.passed ? "#0f6b43" : "#b45309"};">${sim.passed ? "PASS" : "INTERCEPTED"}</div>
      </div>
    `;

    renderSimWaveform(sim, vrefFrame);

    $("simVerdict").innerHTML = sim.passed
      ? `<span class="pill pill-ok">${mode === "serial" ? "实物验证通过" : "仿真通过"}</span> <span style="margin-left:6px; color:#065f46; font-weight:600;">${escapeHtml(sim.advice)}</span>`
      : `<span class="pill pill-warn">${mode === "serial" ? "实物验证未通过" : "仿真拦截/未通过"}</span> <span style="margin-left:6px; color:#92400e; font-weight:600;">${escapeHtml(sim.advice)}</span>`;
    updateGuideStage(4);

    const logEl = $("simLog");
    logEl.style.display = "block";
    logEl.innerHTML = "";
    (sim.frames || []).forEach((f) => {
      const txDiv = document.createElement("div");
      txDiv.className = "sim-line sim-tx";
      txDiv.textContent = `[${f.step}] TX -> ${JSON.stringify(f.tx)}`;
      const rxDiv = document.createElement("div");
      rxDiv.className = "sim-line " + (f.rx?.ok && !f.validation_error ? "sim-rx-ok" : "sim-rx-err");
      rxDiv.textContent = `[${f.step}] RX <- ${JSON.stringify(f.rx)}${f.validation_error ? " · " + f.validation_error : ""}`;
      logEl.appendChild(txDiv);
      logEl.appendChild(rxDiv);
    });
  } catch (err) {
    $("simVerdict").innerHTML = `<span class="pill pill-warn">仿真失败</span> <span style="margin-left:6px;">${escapeHtml(err.message)}</span>`;
  } finally {
    $("runSimBtn").disabled = false;
  }
}

function stopLiveSync() {
  state.liveSync.active = false;
  const btn = $("liveSyncBtn");
  if (btn) {
    btn.textContent = "开始实时同步";
    btn.classList.remove("btn-gold");
    btn.classList.add("btn-emerald");
  }
  if ($("runSimBtn")) $("runSimBtn").disabled = false;
}

async function toggleLiveSync() {
  if (state.liveSync.active) {
    stopLiveSync();
    return;
  }
  if (!state.result) {
    $("simVerdict").innerHTML = '<span class="pill pill-warn">请先生成测试方案后再开启实时同步。</span>';
    return;
  }
  const port = $("serialPortSelect") ? $("serialPortSelect").value : "";
  if (!port) {
    $("simVerdict").innerHTML = '<span class="pill pill-warn">未检测到可用串口，请连接 RP2040 后点击「刷新串口」。</span>';
    return;
  }

  state.liveSync.active = true;
  state.liveSync.frames = [];
  const btn = $("liveSyncBtn");
  btn.textContent = "停止实时同步";
  btn.classList.remove("btn-emerald");
  btn.classList.add("btn-gold");
  $("runSimBtn").disabled = true;

  let round = 0;
  while (state.liveSync.active) {
    round += 1;
    try {
      const sim = await executeHardwareRun(port, state.result.plan, 1, 0.2);
      if (!state.liveSync.active) break;
      const newFrames = (sim.frames || []).filter((f) => round === 1 || f.step !== "bridge_info");
      newFrames.forEach((f) => {
        state.liveSync.frames.push({ ...f, step: `${f.step}#${round}` });
      });
      if (state.liveSync.frames.length > 20) {
        state.liveSync.frames = state.liveSync.frames.slice(-20);
      }

      const sensorFrame = [...state.liveSync.frames].reverse().find((f) => f.rx && f.rx.ok && f.rx.result && f.rx.result.temperature_C !== undefined);
      const middleValue = sensorFrame
        ? (sensorFrame.rx.result.humidity_pct !== undefined
          ? `${sensorFrame.rx.result.temperature_C} °C / ${sensorFrame.rx.result.humidity_pct} %RH`
          : `${sensorFrame.rx.result.temperature_C} °C`)
        : "—";

      const metricsEl = $("simMetrics");
      metricsEl.style.display = "grid";
      metricsEl.innerHTML = `
        <div class="stat-box">
          <div class="stat-label">实时同步帧数 (${escapeHtml(port)})</div>
          <div class="stat-value">${state.liveSync.frames.length} 帧 (第 ${round} 轮)</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">实时温湿度</div>
          <div class="stat-value" style="color:#0f6b43;">${escapeHtml(middleValue)}</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">同步状态</div>
          <div class="stat-value" style="color:${sim.passed ? "#0f6b43" : "#b45309"};">${sim.passed ? "LIVE OK" : "ERROR"}</div>
        </div>
      `;

      renderSimWaveform({ ...sim, frames: state.liveSync.frames }, null);

      $("simVerdict").innerHTML = sim.passed
        ? `<span class="pill pill-ok">实时同步中</span> <span style="margin-left:6px; color:#065f46; font-weight:600;">串口 ${escapeHtml(port)} 连续监测正常（每 1.5 秒自动刷新）</span>`
        : `<span class="pill pill-warn">同步异常</span> <span style="margin-left:6px; color:#92400e; font-weight:600;">${escapeHtml(sim.advice)}</span>`;

      const logEl = $("simLog");
      logEl.style.display = "block";
      logEl.innerHTML = "";
      [...state.liveSync.frames].reverse().forEach((f) => {
        const rxDiv = document.createElement("div");
        rxDiv.className = "sim-line " + (f.rx.ok ? "sim-rx-ok" : "sim-rx-err");
        rxDiv.textContent = `[${f.step}] RX <- ${JSON.stringify(f.rx)}`;
        logEl.appendChild(rxDiv);
      });
    } catch (err) {
      $("simVerdict").innerHTML = `<span class="pill pill-warn">实时同步中断</span> <span style="margin-left:6px;">${escapeHtml(err.message)}</span>`;
      stopLiveSync();
      break;
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
}

function renderSimWaveform(sim, vrefFrame) {
  const wfEl = $("simWaveform");
  if (!wfEl) return;
  const frames = sim.frames || [];
  const isLiveHw = sim.fault_mode === "hardware_live" && !vrefFrame;
  const mv = vrefFrame?.rx?.result?.mv ?? 0;
  const valid = Boolean(vrefFrame?.rx?.result?.valid);
  const pct = Math.max(2, Math.min(100, Math.round((mv / 5500) * 100)));
  const vrefLabel = isLiveHw
    ? `<strong style="color:#6ee7b7;">板载 3.3V 演示供电 (实物 ${escapeHtml(sim.source)})</strong>`
    : `VTref: <strong style="color:${valid ? "#6ee7b7" : "#fcd34d"};">${mv} mV</strong> [1.65V ~ 5.25V 窗口]`;

  const segWidth = Math.max(46, Math.floor(680 / Math.max(1, frames.length)));
  let pulses = "";
  frames.forEach((f, idx) => {
    const x = 10 + idx * segWidth;
    const color = f.rx?.ok && !f.validation_error ? "#10b981" : "#ef4444";
    const mid = x + segWidth * 0.45;
    pulses += `
      <polyline points="${x},26 ${x+6},26 ${x+8},10 ${mid},10 ${mid+2},26 ${x+segWidth-6},26" fill="none" stroke="${color}" stroke-width="1.6"/>
      <text x="${x + segWidth * 0.42}" y="39" fill="#94a3b8" font-size="8.5" text-anchor="middle">${escapeHtml(f.step.slice(0, 10))}</text>
    `;
  });

  wfEl.style.display = "block";
  wfEl.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; font-size:11px; color:#94a3b8; margin-bottom:6px;">
      <span class="mono">CDC 交互示意（非逻辑分析仪实测波形）</span>
      <span class="mono">${vrefLabel}</span>
    </div>
    <div style="height:6px; background:#111927; border-radius:3px; overflow:hidden; margin-bottom:6px;">
      <div style="width:${isLiveHw ? 0 : pct}%; height:100%; background:${valid ? "linear-gradient(90deg,#06b6d4,#10b981)" : "#ef4444"};"></div>
    </div>
    <svg viewBox="0 0 ${Math.max(700, 20 + frames.length * segWidth)} 44" width="100%" height="44" xmlns="http://www.w3.org/2000/svg">${pulses}</svg>
  `;
}

async function exportZip() {
  if (!state.result) return;
  try {
    const resp = await fetch("/api/export-zip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        software_files: state.result.software.files,
        hardware_files: state.result.hardware.files,
        target_name: state.result.plan.target_board_name,
        summary: state.result.summary,
      }),
    });
    if (!resp.ok) throw new Error("导出失败");
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${state.result.plan.target_board_name || "board_debug"}_codesign.zip`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    alert("导出 ZIP 失败: " + err.message);
  }
}

// Event Bindings
$("exampleSelect").addEventListener("change", (e) => loadExample(e.target.value));
document.querySelectorAll("#quickExamplesRow .chip").forEach((btn) => {
  btn.addEventListener("click", () => loadExample(btn.dataset.example));
});
document.querySelectorAll("#promptTemplates .chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    $("promptInput").value = btn.dataset.prompt;
  });
});

const dropzone = $("dropzone");
const fileInput = $("pcbFileInput");
dropzone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => handleFileUpload(e.target.files[0]));
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files.length) handleFileUpload(e.dataTransfer.files[0]);
});

$("clearPcbBtn").addEventListener("click", () => {
  state.parsedPcb = null;
  $("pcbSummaryCard").style.display = "none";
  $("pcbFormatBadge").textContent = "可选 / 支持多格式";
  fileInput.value = "";
  updateGuideStage(1);
});

document.querySelectorAll(".scenario-card[data-scenario]").forEach((card) => {
  card.addEventListener("click", async () => {
    card.disabled = true;
    try {
      await loadExample(card.dataset.scenario);
      await generateAll();
    } finally {
      card.disabled = false;
    }
  });
});

$("quickDemoBtn").addEventListener("click", async () => {
  $("quickDemoBtn").disabled = true;
  try {
    await loadExample("industrial_rs485_can.json");
    await generateAll();
  } finally {
    $("quickDemoBtn").disabled = false;
  }
});

$("generateBtn").addEventListener("click", generateAll);
$("runSimBtn").addEventListener("click", runSimulation);
if ($("simTransportMode")) {
  $("simTransportMode").addEventListener("change", (e) => {
    const isSerial = e.target.value === "serial";
    if (!isSerial) stopLiveSync();
    $("simFaultSelect").style.display = isSerial ? "none" : "inline-block";
    $("serialPortControls").style.display = isSerial ? "inline-flex" : "none";
    $("runSimBtn").textContent = isSerial ? "运行实物通信测试" : "运行仿真测试";
    if (isSerial) refreshSerialPorts();
  });
}
if ($("refreshPortsBtn")) {
  $("refreshPortsBtn").addEventListener("click", refreshSerialPorts);
}
if ($("webSerialBtn")) {
  $("webSerialBtn").addEventListener("click", connectWebSerial);
}
if ($("liveSyncBtn")) {
  $("liveSyncBtn").addEventListener("click", toggleLiveSync);
}
$("exportZipBtn").addEventListener("click", exportZip);
$("exportZipBtn2").addEventListener("click", exportZip);
$("gotoSwBtn").addEventListener("click", () => switchMainTab("software"));
$("gotoHwBtn").addEventListener("click", () => switchMainTab("hardware"));
$("overviewExportBtn").addEventListener("click", exportZip);

// Main Output Tabs
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchMainTab(btn.dataset.tab));
});

// Hardware Sub-views
document.querySelectorAll(".tab-sub-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const v = btn.dataset.hwview;
    document.querySelectorAll(".tab-sub-btn").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".hw-view").forEach((el) => {
      el.style.display = el.id === `hwview-${v}` ? "block" : "none";
    });
    if (v === "pcb2d") {
      setTimeout(() => mainViewer.render(), 40);
    }
  });
});

// PCB Viewer Controls
document.querySelectorAll(".layer-toggles input[data-layer]").forEach((cb) => {
  cb.addEventListener("change", () => mainViewer.setLayer(cb.dataset.layer, cb.checked));
});
$("zoomInBtn").addEventListener("click", () => mainViewer.zoomBy(1.2));
$("zoomOutBtn").addEventListener("click", () => mainViewer.zoomBy(0.82));
$("zoomResetBtn").addEventListener("click", () => mainViewer.resetView());

// Copy & Download single files
function flashCopyBtn(btn) {
  const prev = btn.textContent;
  btn.textContent = "✓ 已复制";
  setTimeout(() => { btn.textContent = prev; }, 1400);
}

$("copySwBtn").addEventListener("click", () => {
  if (state.currentSwFile && state.result) {
    navigator.clipboard.writeText(state.result.software.files[state.currentSwFile] || "");
    flashCopyBtn($("copySwBtn"));
  }
});
$("dlSwBtn").addEventListener("click", () => {
  if (state.currentSwFile && state.result) {
    downloadTextFile(state.currentSwFile, state.result.software.files[state.currentSwFile] || "");
  }
});
$("copyHwBtn").addEventListener("click", () => {
  if (state.currentHwFile && state.result) {
    navigator.clipboard.writeText(state.result.hardware.files[state.currentHwFile] || "");
    flashCopyBtn($("copyHwBtn"));
  }
});
$("dlHwBtn").addEventListener("click", () => {
  if (state.currentHwFile && state.result) {
    downloadTextFile(state.currentHwFile, state.result.hardware.files[state.currentHwFile] || "");
  }
});
$("dlBomBtn").addEventListener("click", () => {
  if (state.result && state.result.hardware.files["hardware/bom.csv"]) {
    downloadTextFile("bom.csv", state.result.hardware.files["hardware/bom.csv"]);
  }
});

// LLM Settings Modal
$("llmBtn").addEventListener("click", () => $("llmModal").classList.add("open"));
$("closeLlmBtn").addEventListener("click", () => $("llmModal").classList.remove("open"));
$("llmModeSelect").addEventListener("change", (e) => {
  $("liveLlmFields").style.display = e.target.value === "live" ? "block" : "none";
});
$("saveLlmBtn").addEventListener("click", () => {
  state.llm.mode = $("llmModeSelect").value;
  state.llm.base_url = $("llmBaseUrl").value.trim() || "https://api.openai.com/v1";
  state.llm.model = $("llmModelInput").value.trim();
  state.llm.api_key = $("llmApiKey").value.trim();
  $("llmBadge").textContent = state.llm.mode === "live" ? `在线: ${state.llm.model || "未命名"}` : "离线工程 Agent";
  $("llmModal").classList.remove("open");
});

initExamples();
refreshSerialPorts();
