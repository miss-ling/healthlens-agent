const state = {
  result: null,
  reports: [],
  loading: false,
  metricFilter: "all",
  patient: null,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const response = await fetch(url, { ...options, headers });
  if (response.status === 401 && !url.includes("/api/auth/login")) {
    clearSession();
    showLogin("登录状态已失效，请重新登录");
  }
  return response;
}

function clearSession() {
  state.patient = null;
  state.result = null;
  state.reports = [];
}

function showLogin(message = "") {
  $("#loginScreen").classList.remove("hidden");
  $("#appContent").classList.add("hidden");
  $("#loginError").textContent = message;
  $("#loginButton").disabled = false;
  $("#loginButton").textContent = "登录并查看我的报告";
  window.setTimeout(() => $("#loginPhone").focus(), 80);
}

function showApp(patient) {
  state.patient = patient;
  $("#loginScreen").classList.add("hidden");
  $("#appContent").classList.remove("hidden");
  $("#patientBadge").textContent = `${patient.name} · ${patient.phone_masked}`;
}

async function restoreSession() {
  const response = await apiFetch("/api/auth/me", { cache: "no-store" });
  if (!response.ok) {
    clearSession();
    showLogin("请使用手机号和姓名登录");
    return;
  }
  const patient = await response.json();
  showApp(patient);
  await loadReports();
}

async function submitLogin(event) {
  event.preventDefault();
  const phone = $("#loginPhone").value.trim();
  const name = $("#loginName").value.trim();
  if (!/^1[3-9]\d{9}$/.test(phone)) {
    $("#loginError").textContent = "请输入有效的 11 位手机号";
    return;
  }
  if (name.length < 2) {
    $("#loginError").textContent = "请输入体检报告中的患者姓名";
    return;
  }
  $("#loginError").textContent = "";
  $("#loginButton").disabled = true;
  $("#loginButton").textContent = "正在登录…";
  try {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone, name }),
    });
    if (!response.ok) {
      throw new Error(await readError(response));
    }
    const payload = await response.json();
    showApp(payload.patient);
    await loadReports();
  } catch (error) {
    $("#loginError").textContent = error.message || "登录失败，请稍后再试";
    $("#loginButton").disabled = false;
    $("#loginButton").textContent = "登录并查看我的报告";
  }
}

async function logout() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  clearSession();
  showLogin();
}

const statusText = {
  low: "偏低",
  normal: "正常",
  high: "偏高",
  unknown: "待确认",
};

const trendText = {
  up: "较上次上升",
  down: "较上次下降",
  stable: "与上次接近",
  new: "首次记录",
  unavailable: "暂无历史",
};

async function checkHealth() {
  try {
    const response = await apiFetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("health check failed");
    const data = await response.json();
    $("#serviceState").classList.add("online");
    $("#serviceState").textContent = data.real_llm ? "智能解读已就绪" : "基础解读模式";
  } catch {
    $("#serviceState").classList.remove("online");
    $("#serviceState").textContent = "服务暂时不可用";
  }
}

async function useSample() {
  const response = await apiFetch("/api/sample", { cache: "no-store" });
  if (!response.ok) throw new Error("示例报告加载失败");
  const data = await response.json();
  $("#reportText").value = data.text;
  $("#inputSource").textContent = "示例报告";
  updateTextStats();
  await analyzeText(data.text, "sample-report.txt", true);
}

async function analyzeText(
  text,
  filename = "manual-report.txt",
  allowDemoHistory = false,
) {
  const response = await apiFetch("/api/analyze/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text,
      filename,
      use_history: true,
      allow_demo_history: allowDemoHistory,
    }),
  });
  await handleAnalysisResponse(response);
}

async function analyzeUpload(file) {
  const allowed = [
    ".txt",
    ".md",
    ".json",
    ".csv",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
  ];
  const suffix = `.${file.name.split(".").pop().toLowerCase()}`;
  if (!allowed.includes(suffix)) {
    throw new Error("暂不支持这个文件，请上传 PDF、图片、TXT、JSON 或 CSV");
  }
  if (file.size > 15 * 1024 * 1024) {
    throw new Error("文件不能超过 15 MB");
  }
  const formData = new FormData();
  formData.append("file", file);
  const response = await apiFetch("/api/analyze/upload", {
    method: "POST",
    body: formData,
  });
  await handleAnalysisResponse(response);
  $("#reportText").value = `已上传文件：${file.name}`;
  $("#inputSource").textContent = file.name;
  updateTextStats();
}

async function handleAnalysisResponse(response) {
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  state.result = await response.json();
  state.metricFilter = "all";
  renderResult(state.result);
  await loadReports();
  $("#resultContent").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function readError(response) {
  try {
    const payload = await response.json();
    return payload.detail || "暂时无法完成解读，请稍后再试";
  } catch {
    return `暂时无法完成解读（HTTP ${response.status}）`;
  }
}

function renderResult(result) {
  $("#emptyState").classList.add("hidden");
  $("#loadingState").classList.add("hidden");
  $("#resultContent").classList.remove("hidden");
  $("#patientTitle").textContent =
    `${result.patient.name} · ${result.patient.exam_date || "体检报告"}`;
  $("#resultSummary").textContent = result.overall_summary;
  $("#patientMeta").innerHTML = [
    result.patient.sex !== "未填写" ? result.patient.sex : "",
    result.patient.age !== null ? `${result.patient.age} 岁` : "",
    result.patient.exam_date || "",
  ]
    .filter(Boolean)
    .map((item) => `<span>${escapeHtml(item)}</span>`)
    .join("");
  $("#metricCount").textContent = result.metrics.length;
  $("#abnormalCount").textContent = result.abnormal_count;
  $("#attentionCount").textContent = result.attention_count;
  $("#attentionSummary").textContent = `${result.abnormal_count} 项`;

  renderAttention(result.metrics);
  renderMetricList(result.metrics);
  renderNotes(result);
  updateFilterButtons();
}

function renderAttention(metrics) {
  const attention = metrics
    .filter((metric) => metric.status !== "normal")
    .sort((first, second) => {
      const firstPriority = first.severity === "attention" ? 0 : 1;
      const secondPriority = second.severity === "attention" ? 0 : 1;
      return firstPriority - secondPriority;
    });
  const target = $("#attentionList");
  if (!attention.length) {
    target.innerHTML = `
      <div class="positive-state">
        <span aria-hidden="true">✓</span>
        <div>
          <strong>本次没有明显偏离参考范围的指标</strong>
          <p>仍建议结合完整报告、既往病史和医生意见综合理解。</p>
        </div>
      </div>
    `;
    return;
  }
  target.replaceChildren(
    ...attention.slice(0, 4).map((metric) => createMetricCard(metric, true)),
  );
}

function renderMetricList(metrics) {
  const filtered =
    state.metricFilter === "attention"
      ? metrics.filter((metric) => metric.status !== "normal")
      : metrics;
  const target = $("#metricList");
  if (!filtered.length) {
    target.innerHTML = '<div class="metric-empty">当前筛选下没有指标</div>';
    return;
  }
  target.replaceChildren(
    ...filtered.map((metric) => createMetricCard(metric, false)),
  );
}

function createMetricCard(metric, compact) {
  const template = $("#metricCardTemplate");
  const card = template.content.firstElementChild.cloneNode(true);
  const status = $(".metric-status", card);
  status.textContent = statusText[metric.status] || "待确认";
  status.classList.add(`status-${metric.status}`);
  $(".metric-name", card).textContent = metric.name;
  $(".metric-value", card).textContent =
    `${metric.raw_value}${metric.unit ? ` ${metric.unit}` : ""}`;
  $(".metric-reference", card).textContent =
    `参考范围：${metric.reference_text || "请以原报告为准"}${
      metric.reference_source === "report" ? " · 报告自带" : " · 知识库默认"
    }`;
  $(".metric-trend", card).textContent =
    trendText[metric.trend] || "暂无历史";
  $(".metric-summary", card).textContent =
    metric.explanation || "该项指标需要结合完整报告进行理解。";
  $(".metric-factors", card).textContent =
    metric.possible_factors?.join("、") || "需结合个人情况综合判断";
  $(".metric-followup", card).textContent =
    metric.follow_up || "如有疑问，请携带原始报告咨询医生。";
  $(".metric-source", card).textContent =
    `资料来源：${metric.sources?.join("；") || "体检报告参考范围"}`;
  if (compact) {
    card.classList.add("compact");
    $("details", card)?.remove();
  }
  return card;
}

function renderNotes(result) {
  const notes = [...(result.warnings || []), ...(result.safety_notes || [])];
  if (result.review_status === "pending") {
    notes.unshift(
      "本次结果包含重点提醒，建议携带原始报告咨询医生，并等待必要的医学复核。",
    );
  } else if (result.review_status === "approved") {
    notes.unshift("本次解读已完成人工复核。");
  }
  $("#safetyNotes").innerHTML = notes
    .map((note) => `<div class="note-item">${escapeHtml(note)}</div>`)
    .join("");
}

function updateFilterButtons() {
  $$("[data-filter]").forEach((button) => {
    button.classList.toggle(
      "active",
      button.dataset.filter === state.metricFilter,
    );
  });
}

async function loadReports() {
  try {
    const response = await apiFetch("/api/reports", { cache: "no-store" });
    if (!response.ok) throw new Error("最近报告加载失败");
    state.reports = await response.json();
    $("#historyCount").textContent = `${state.reports.length} 份`;
    $("#historyList").innerHTML = state.reports.length
      ? state.reports
          .map(
            (report) => `
              <button class="history-item" type="button" data-report-id="${escapeHtml(report.report_id)}">
                <span class="history-file">
                  <strong>${escapeHtml(report.filename)}</strong>
                  <small>${escapeHtml(formatReportDate(report.created_at))}</small>
                </span>
                <span class="history-summary">
                  ${Number(report.abnormal_count)} 项需关注
                </span>
                <span class="history-open">查看 <i aria-hidden="true"></i></span>
              </button>
            `,
          )
          .join("")
      : '<div class="history-empty">还没有解读过体检报告</div>';

    $$("[data-report-id]", $("#historyList")).forEach((button) => {
      button.addEventListener("click", () => openReport(button.dataset.reportId));
    });
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function openReport(reportId) {
  try {
    const response = await apiFetch(`/api/reports/${encodeURIComponent(reportId)}`);
    if (!response.ok) throw new Error(await readError(response));
    state.result = await response.json();
    state.metricFilter = "all";
    renderResult(state.result);
    $("#resultContent").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    showToast(error.message, "error");
  }
}

function downloadMarkdown() {
  if (!state.result) return;
  const blob = new Blob([state.result.markdown_report], {
    type: "text/markdown;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `healthlens-${state.result.report_id}.md`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function setLoading(loading, title = "正在识别体检指标") {
  state.loading = loading;
  $("#uploadButton").disabled = loading;
  $("#sampleButton").disabled = loading;
  $("#analyzeButton").disabled = loading;
  $("#analyzeButton").textContent = loading ? "正在解读…" : "解读粘贴内容";
  $("#loadingTitle").textContent = title;
  document.body.classList.toggle("is-loading", loading);
  if (loading) {
    $("#emptyState").classList.add("hidden");
    $("#resultContent").classList.add("hidden");
    $("#loadingState").classList.remove("hidden");
  } else {
    $("#loadingState").classList.add("hidden");
  }
}

function showToast(message, type = "info") {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `toast toast-${type} is-visible`;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => {
    toast.classList.remove("is-visible");
  }, 3600);
}

function updateTextStats() {
  const text = $("#reportText").value;
  $("#textStats").textContent = `${text.length} 字符`;
}

function formatReportDate(value) {
  if (!value) return "时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16);
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function runTask(action, title) {
  if (state.loading) return;
  setLoading(true, title);
  try {
    await action();
  } catch (error) {
    if (state.result) {
      renderResult(state.result);
    } else {
      $("#emptyState").classList.remove("hidden");
    }
    showToast(error.message || "操作失败，请稍后再试", "error");
  } finally {
    setLoading(false);
  }
}

$("#uploadButton").addEventListener("click", () => $("#fileInput").click());
$("#fileInput").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (file) await runTask(() => analyzeUpload(file), "正在读取你的体检报告");
  event.target.value = "";
});
$("#sampleButton").addEventListener("click", () => {
  runTask(useSample, "正在载入示例报告");
});
$("#analyzeButton").addEventListener("click", () => {
  const text = $("#reportText").value.trim();
  if (!text) {
    showToast("请先粘贴体检报告内容", "error");
    return;
  }
  runTask(() => analyzeText(text), "正在识别体检指标");
});
$("#downloadButton").addEventListener("click", downloadMarkdown);
$("#loginForm").addEventListener("submit", submitLogin);
$("#logoutButton").addEventListener("click", logout);
$("#loginPhone").addEventListener("input", (event) => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 11);
  $("#loginError").textContent = "";
});
$("#loginName").addEventListener("input", () => {
  $("#loginError").textContent = "";
});
$("#reportText").addEventListener("input", () => {
  $("#inputSource").textContent = "手动输入";
  updateTextStats();
});
$$("[data-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    state.metricFilter = button.dataset.filter;
    renderMetricList(state.result?.metrics || []);
    updateFilterButtons();
  });
});

const uploadZone = $("#uploadButton");
["dragenter", "dragover"].forEach((eventName) => {
  uploadZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    uploadZone.classList.add("dragging");
  });
});
["dragleave", "drop"].forEach((eventName) => {
  uploadZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    uploadZone.classList.remove("dragging");
  });
});
uploadZone.addEventListener("drop", (event) => {
  const file = event.dataTransfer.files?.[0];
  if (file) runTask(() => analyzeUpload(file), "正在读取你的体检报告");
});

checkHealth();
updateTextStats();
restoreSession();
