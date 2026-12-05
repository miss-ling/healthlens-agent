const state = {
  result: null,
  loading: false,
};

const $ = (selector) => document.querySelector(selector);

const statusText = {
  low: "偏低",
  normal: "正常",
  high: "偏高",
  unknown: "待确认",
};

const trendText = {
  up: "上升",
  down: "下降",
  stable: "稳定",
  new: "暂无历史",
  unavailable: "暂无历史",
};

const traceStatusText = {
  completed: "完成",
  warning: "需关注",
  fallback: "已降级",
};

async function checkHealth() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("health check failed");
    const data = await response.json();
    $("#serviceStatus").classList.add("online");
    $("#serviceText").textContent = data.real_llm ? "真实模型可用" : "本地规则模式";
    $("#modePill").textContent =
      data.orchestration === "langgraph" ? "LangGraph 编排" : "兼容模式";
  } catch {
    $("#serviceStatus").classList.remove("online");
    $("#serviceText").textContent = "服务不可用";
    $("#modePill").textContent = "离线";
  }
}

async function loadSample() {
  const response = await fetch("/api/sample", { cache: "no-store" });
  if (!response.ok) throw new Error("示例报告加载失败");
  const data = await response.json();
  $("#reportText").value = data.text;
  $("#inputSource").textContent = "示例报告";
  updateTextStats();
}

async function analyzeText(text, filename = "manual-report.txt") {
  const response = await fetch("/api/analyze/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, filename, use_history: true }),
  });
  await handleAnalysisResponse(response);
}

async function analyzeUpload(file) {
  const allowed = [".txt", ".md", ".json", ".csv", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp"];
  const suffix = `.${file.name.split(".").pop().toLowerCase()}`;
  if (!allowed.includes(suffix)) {
    throw new Error("请选择文本、JSON、CSV、PDF 或图片文件");
  }
  if (file.size > 15 * 1024 * 1024) {
    throw new Error("文件不能超过 15 MB");
  }
  const formData = new FormData();
  formData.append("file", file);
  const response = await fetch("/api/analyze/upload", {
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
  renderResult(state.result);
  await loadHistory();
}

async function readError(response) {
  try {
    const payload = await response.json();
    return payload.detail || "请求处理失败";
  } catch {
    return `请求处理失败（HTTP ${response.status}）`;
  }
}

function renderResult(result) {
  $("#emptyState").classList.add("hidden");
  $("#resultContent").classList.remove("hidden");
  document.body.classList.add("has-result");
  $("#patientTitle").textContent = `${result.patient.name} · ${result.patient.exam_date || "体检报告"}`;
  $("#resultSummary").textContent = result.overall_summary;
  $("#reportId").textContent = `ID ${result.report_id}`;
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
  $("#engineLabel").textContent =
    result.engine === "langgraph" ? "LangGraph 状态图" : "顺序执行兼容模式";

  $("#metricTable").innerHTML = result.metrics
    .map((metric) => {
      const change =
        metric.change_percent === null || metric.change_percent === undefined
          ? ""
          : ` ${formatSigned(metric.change_percent)}%`;
      return `
        <tr>
          <td>${escapeHtml(metric.name)}</td>
          <td>${escapeHtml(metric.raw_value)} ${escapeHtml(metric.unit)}</td>
          <td>${escapeHtml(metric.reference_text)}</td>
          <td><span class="badge badge-${escapeHtml(metric.status)}">${statusText[metric.status] || "待确认"}</span></td>
          <td class="trend-${escapeHtml(metric.trend)}">${trendText[metric.trend] || "暂无历史"}${change}</td>
        </tr>
      `;
    })
    .join("");

  renderTrace(result.agent_trace || []);
  renderDetails(result.metrics);
  renderNotes(result);
}

function renderTrace(trace) {
  const container = $("#agentTrace");
  if (!trace.length) {
    container.innerHTML = '<span class="source-line">本次请求未生成执行轨迹</span>';
    return;
  }
  container.innerHTML = trace
    .map((step, index) => {
      const toolCount = step.tool_calls?.length || 0;
      const toolLabel = toolCount ? `${toolCount} 次工具调用` : "状态传递";
      return `
        <div class="trace-step trace-${escapeHtml(step.status)}">
          <span class="trace-index">${String(index + 1).padStart(2, "0")}</span>
          <div class="trace-copy">
            <div class="trace-title">
              <strong>${escapeHtml(step.agent)}</strong>
              <span class="trace-state">${escapeHtml(traceStatusText[step.status] || step.status)}</span>
            </div>
            <p>${escapeHtml(step.action)}</p>
            <small>${escapeHtml(step.detail)} · ${escapeHtml(toolLabel)}</small>
          </div>
          <span class="trace-time">${Number(step.duration_ms || 0)} ms</span>
        </div>
      `;
    })
    .join("");
}

function renderDetails(metrics) {
  const template = $("#metricDetailTemplate");
  const important = metrics.filter((metric) => metric.status !== "normal");
  if (!important.length) {
    $("#metricDetails").innerHTML =
      '<div class="note-item">本次指标均在报告参考区间内，建议结合医生意见综合理解。</div>';
    return;
  }
  $("#metricDetails").replaceChildren(
    ...important.map((metric) => {
      const node = template.content.firstElementChild.cloneNode(true);
      node.querySelector(".detail-name").textContent = metric.name;
      node.querySelector(".detail-status").textContent = statusText[metric.status] || "待确认";
      node.querySelector(".detail-status").classList.add(`status-${metric.status}`);
      node.querySelector(".detail-summary").textContent = metric.explanation;
      node.querySelector(".detail-factors").textContent =
        metric.possible_factors.join("、") || "需结合个体情况判断";
      node.querySelector(".detail-followup").textContent = metric.follow_up;
      node.querySelector(".source-line").textContent =
        `来源：${metric.sources.join("；") || "报告原始参考范围"}`;
      return node;
    }),
  );
}

function renderNotes(result) {
  const notes = [...(result.warnings || []), ...(result.safety_notes || [])];
  $("#safetyNotes").innerHTML = notes
    .map((note) => `<div class="note-item">${escapeHtml(note)}</div>`)
    .join("");
}

async function loadHistory() {
  try {
    const response = await fetch("/api/reports", { cache: "no-store" });
    if (!response.ok) throw new Error("历史记录加载失败");
    const reports = await response.json();
    $("#historyCount").textContent = String(reports.length);
    $("#historyList").innerHTML = reports.length
      ? reports
          .map(
            (report) => `
              <button class="history-item" type="button" data-report-id="${escapeHtml(report.report_id)}">
                <span class="history-file">
                  <strong>${escapeHtml(report.filename)}</strong>
                  <small>${formatReportDate(report.created_at)}</small>
                </span>
                <span class="history-stats">
                  <i>${Number(report.abnormal_count)}</i> 异常
                  <i>${Number(report.attention_count)}</i> 重点
                </span>
              </button>
            `,
          )
          .join("")
      : '<div class="history-empty">暂无历史报告</div>';

    document.querySelectorAll("[data-report-id]").forEach((button) => {
      button.addEventListener("click", () => openReport(button.dataset.reportId));
    });
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function openReport(reportId) {
  setBusy(true, "读取历史报告");
  try {
    const response = await fetch(`/api/reports/${encodeURIComponent(reportId)}`);
    if (!response.ok) throw new Error(await readError(response));
    state.result = await response.json();
    renderResult(state.result);
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setBusy(false);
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

function setBusy(loading, label = "分析中") {
  state.loading = loading;
  $("#analyzeButton").disabled = loading;
  $("#sampleButton").disabled = loading;
  $("#uploadButton").disabled = loading;
  $("#analyzeButton").textContent = loading ? `${label}…` : "开始分析";
  document.querySelector(".result-panel").setAttribute("aria-busy", String(loading));
  document.body.classList.toggle("is-loading", loading);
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

function formatSigned(value) {
  const number = Number(value);
  return `${number > 0 ? "+" : ""}${number.toFixed(1)}`;
}

function formatReportDate(value) {
  if (!value) return "时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16);
  return new Intl.DateTimeFormat("zh-CN", {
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

async function runAction(action, label) {
  if (state.loading) return;
  setBusy(true, label);
  try {
    await action();
  } catch (error) {
    showToast(error.message || "操作失败", "error");
  } finally {
    setBusy(false);
  }
}

$("#sampleButton").addEventListener("click", () => runAction(loadSample, "加载中"));
$("#uploadButton").addEventListener("click", () => $("#fileInput").click());
$("#fileInput").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (file) await runAction(() => analyzeUpload(file), "解析文件");
  event.target.value = "";
});
$("#analyzeButton").addEventListener("click", () => {
  const text = $("#reportText").value.trim();
  if (!text) {
    showToast("请先加载示例或输入体检报告文本", "error");
    return;
  }
  runAction(() => analyzeText(text), "多 Agent 分析");
});
$("#downloadButton").addEventListener("click", downloadMarkdown);
$("#clearButton").addEventListener("click", () => {
  $("#reportText").value = "";
  $("#inputSource").textContent = "手动输入";
  updateTextStats();
  $("#reportText").focus();
});
$("#reportText").addEventListener("input", () => {
  $("#inputSource").textContent = "手动输入";
  updateTextStats();
});

const inputPanel = $(".input-panel");
["dragenter", "dragover"].forEach((eventName) => {
  inputPanel.addEventListener(eventName, (event) => {
    event.preventDefault();
    inputPanel.classList.add("is-dragging");
  });
});
["dragleave", "drop"].forEach((eventName) => {
  inputPanel.addEventListener(eventName, (event) => {
    event.preventDefault();
    inputPanel.classList.remove("is-dragging");
  });
});
inputPanel.addEventListener("drop", (event) => {
  const file = event.dataTransfer.files?.[0];
  if (file) runAction(() => analyzeUpload(file), "解析文件");
});

checkHealth();
loadHistory();
loadSample().catch((error) => showToast(error.message, "error"));
updateTextStats();
