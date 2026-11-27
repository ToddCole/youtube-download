let currentUrl = null;

async function fetchInfo() {
  const input = document.getElementById("url-input");
  const url = input.value.trim();
  if (!url) return;

  currentUrl = null;
  hideError();
  setFetchLoading(true);
  document.getElementById("video-card").classList.add("hidden");
  document.getElementById("download-section").classList.add("hidden");
  document.getElementById("progress-section").classList.add("hidden");

  try {
    const res = await fetch(`/api/info?url=${encodeURIComponent(url)}`);
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to fetch video info"));
    currentUrl = url;
    displayVideoInfo(data);
  } catch (e) {
    showError(e.message);
  } finally {
    setFetchLoading(false);
  }
}

function displayVideoInfo(info) {
  document.getElementById("thumb").src = info.thumbnail;
  document.getElementById("vid-title").textContent = info.title;
  document.getElementById("vid-uploader").textContent = info.uploader;
  document.getElementById("vid-duration").textContent = info.duration;

  const select = document.getElementById("quality-select");
  select.replaceChildren();
  info.qualities.forEach((q) => {
    const option = document.createElement("option");
    option.value = q;
    option.textContent = `${q}p`;
    select.appendChild(option);
  });

  const langs = info.transcript_langs || [];
  const langSelect = document.getElementById("lang-select");
  langSelect.replaceChildren();
  if (langs.length) {
    langs.forEach((l) => {
      const option = document.createElement("option");
      option.value = l;
      option.textContent = l;
      langSelect.appendChild(option);
    });
  } else {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No captions";
    langSelect.appendChild(option);
  }
  const transcriptInput = document.getElementById("format-transcript");
  const mfoPackInput = document.getElementById("format-mfo-pack");
  [transcriptInput, mfoPackInput].forEach((input) => {
    input.disabled = langs.length === 0;
    input.closest("label").style.opacity = langs.length === 0 ? "0.4" : "";
  });
  if (!langs.length && (transcriptInput.checked || mfoPackInput.checked)) {
    document.querySelector('input[name="format"][value="mp4"]').checked = true;
  }

  document.getElementById("video-card").classList.remove("hidden");
  document.getElementById("download-section").classList.remove("hidden");
  updateFormatUI();
}

function updateFormatUI() {
  const format = document.querySelector('input[name="format"]:checked').value;
  document.getElementById("quality-wrapper").style.display =
    format === "mp4" || format === "split" ? "flex" : "none";
  document.getElementById("lang-wrapper").style.display =
    format === "transcript" || format === "mfo_pack" ? "flex" : "none";
}

async function startDownload() {
  if (!currentUrl) return;

  const format_type = document.querySelector('input[name="format"]:checked').value;
  const quality = document.getElementById("quality-select").value;
  const lang = document.getElementById("lang-select").value;
  const btn = document.getElementById("download-btn");

  btn.disabled = true;
  const progressSection = document.getElementById("progress-section");
  progressSection.classList.remove("hidden");
  document.getElementById("status-message").classList.add("hidden");
  document.getElementById("status-message").className = "status-message hidden";
  setProgress(0, "Starting…");

  try {
    const res = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: currentUrl, format_type, quality, lang }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to start download"));
    const { job_id } = data;
    trackProgress(job_id, btn);
  } catch (e) {
    showStatusMessage("error", e.message);
    btn.disabled = false;
  }
}

function getErrorMessage(data, fallback) {
  if (!data || !data.detail) return fallback;
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((item) => item.msg || JSON.stringify(item)).join("\n");
  }
  return JSON.stringify(data.detail);
}

function trackProgress(job_id, btn) {
  const source = new EventSource(`/api/progress/${job_id}`);

  source.onmessage = (e) => {
    const data = JSON.parse(e.data);

    if (data.error && data.status !== "error") {
      showStatusMessage("error", data.error);
      source.close();
      btn.disabled = false;
      return;
    }

    if (data.status === "downloading") {
      const pct = data.percent || 0;
      const phaseLabel = data.phase ? ` · ${data.phase}` : "";
      const label = data.speed
        ? `${pct.toFixed(1)}%${phaseLabel}  ·  ${data.speed}  ·  ETA ${data.eta}`
        : `${pct.toFixed(1)}%${phaseLabel}`;
      setProgress(pct, label);
    } else if (data.status === "processing") {
      setProgress(100, data.phase ? `Processing ${data.phase}…` : "Processing…");
    } else if (data.status === "done") {
      setProgress(100, "");
      const filenames = [data.filename, data.filename2, data.filename3].filter(Boolean);
      const msg = filenames.length > 1
        ? `Saved to ~/Downloads/youtube/\n  ${filenames.join("\n  ")}`
        : `Saved to ~/Downloads/youtube/${filenames[0]}`;
      showStatusMessage("done", msg);
      source.close();
      btn.disabled = false;
    } else if (data.status === "error") {
      showStatusMessage("error", data.error || "Download failed");
      source.close();
      btn.disabled = false;
    }
  };

  source.onerror = () => {
    showStatusMessage("error", "Lost connection to server");
    source.close();
    btn.disabled = false;
  };
}

function setProgress(percent, text) {
  document.getElementById("progress-bar").style.width = `${percent}%`;
  document.getElementById("progress-text").textContent = text;
}

function showStatusMessage(type, message) {
  const el = document.getElementById("status-message");
  el.className = `status-message ${type}`;
  el.textContent = message;
}

function setFetchLoading(loading) {
  const btn = document.getElementById("fetch-btn");
  const label = document.getElementById("fetch-label");
  btn.disabled = loading;
  label.textContent = loading ? "Loading…" : "Fetch";
}

function showError(msg) {
  const el = document.getElementById("fetch-error");
  el.textContent = msg;
  el.classList.remove("hidden");
}

function hideError() {
  document.getElementById("fetch-error").classList.add("hidden");
}

document.getElementById("url-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") fetchInfo();
});

let editorialResults = null;
let reviewPacket = null;
let lastAgentReview = null;
let editorialPoll = null;
let activeLeadTab = "creator";
let manualStories = [];
const savingDecisionIds = new Set();

function fmt(value, fallback = "Not available") {
  if (value === null || value === undefined || value === "") return fallback;
  return value;
}

function shortDate(value) {
  if (!value) return "Not available";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function showEditorialError(message) {
  const el = document.getElementById("editorial-error");
  el.textContent = message;
  el.classList.remove("hidden");
}

function hideEditorialError() {
  document.getElementById("editorial-error").classList.add("hidden");
}

async function refreshEditorialResults() {
  hideEditorialError();
  try {
    const res = await fetch("/api/editorial/results");
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to load editorial results"));
    editorialResults = data;
    renderScannerStatus(data.status.creator, "creator-status-card");
    renderScannerStatus(data.status.news, "news-status-card");
    renderScannerStatus(data.status.research, "research-status-card");
    renderLeadInbox(data);
    renderProductionQueue();
    manageEditorialPolling(data.status);
  } catch (e) {
    showEditorialError(e.message);
  }
}

async function runEditorialScan(type) {
  hideEditorialError();
  try {
    const res = await fetch(`/api/editorial/scans/${type}`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to start scanner"));
    await refreshEditorialResults();
    manageEditorialPolling({ creator: { state: "running" }, news: { state: "running" }, research: { state: "running" } });
  } catch (e) {
    showEditorialError(`Failed to save decision: ${e.message}`);
  }
}

function manageEditorialPolling(status) {
  const running = ["creator", "news", "research"].some((key) =>
    ["queued", "running"].includes(status?.[key]?.state)
  );
  if (running && !editorialPoll) {
    editorialPoll = setInterval(refreshEditorialResults, 2500);
  } else if (!running && editorialPoll) {
    clearInterval(editorialPoll);
    editorialPoll = null;
  }
}

function renderScannerStatus(status, targetId) {
  const el = document.getElementById(targetId);
  if (!status) {
    const fallbackName = targetId.includes("research")
      ? "Research Radar"
      : targetId.includes("creator")
        ? "Creator Radar"
        : "News Radar";
    el.innerHTML = `
      <div class="scanner-card-head">
        <h2>${fallbackName}</h2>
        <span class="state-pill state-idle">Unavailable</span>
      </div>
      <div class="stale-warning">Restart the local app so this scanner lane can load.</div>
      <dl class="status-grid">
        <div><dt>Last successful run</dt><dd>Not available</dd></div>
        <div><dt>Leads</dt><dd>0</dd></div>
        <div><dt>Viable</dt><dd>0</dd></div>
        <div><dt>Report timestamp</dt><dd>Not available</dd></div>
      </dl>
    `;
    return;
  }
  const stale = status?.stale || {};
  const state = status?.state || "idle";
  el.innerHTML = `
    <div class="scanner-card-head">
      <h2>${status.scanner_type === "creator" ? "Creator Radar" : status.scanner_type === "research" ? "Research Radar" : "News Radar"}</h2>
      <span class="state-pill state-${state}">${state}</span>
    </div>
    ${stale.warning ? `<div class="stale-warning">${stale.warning}</div>` : ""}
    ${status.error ? `<div class="status-message error">${escapeHtml(status.error)}</div>` : ""}
    <dl class="status-grid">
      <div><dt>Last successful run</dt><dd>${shortDate(status.last_successful_run)}</dd></div>
      <div><dt>Leads</dt><dd>${status.lead_count || 0}</dd></div>
      <div><dt>Viable</dt><dd>${status.viable_count || 0}</dd></div>
      <div><dt>Report timestamp</dt><dd>${shortDate(status.report_timestamp)}</dd></div>
    </dl>
  `;
}

function allLeads(results) {
  const creator = results?.creator?.leads || [];
  const news = results?.news?.leads || [];
  const research = results?.research?.leads || [];
  return [...creator, ...news, ...research];
}

function renderLeadInbox(results) {
  const el = document.getElementById("lead-list");
  const decisions = results.decisions || {};
  const leads = leadsForActiveTab(results);
  const assessments = assessmentMap();
  if (!leads.length) {
    el.className = "lead-list empty-state";
    el.textContent = `No ${activeLeadTab} candidates available yet.`;
    renderExcluded(results);
    return;
  }
  el.className = "lead-list";
  el.replaceChildren();
  leads.forEach((lead, index) => {
    const decision = decisions[lead.lead_id]?.decision || "";
    const saving = savingDecisionIds.has(lead.lead_id);
    const assessment = assessments[lead.lead_id] || null;
    const card = document.createElement("article");
    card.className = "lead-card";
    card.innerHTML = `
      <div class="lead-meta-row">
        <span class="source-pill">${escapeHtml(lead.scanner_type || "")}</span>
        <span>${escapeHtml(lead.source_name || lead.source_category || "Unknown source")}</span>
        <span>${escapeHtml(lead.status || "")}</span>
        <span>Raw rank ${escapeHtml(String(lead.raw_scanner_rank || index + 1))}</span>
        ${lead.scanner_score !== null && lead.scanner_score !== undefined ? `<strong>${lead.scanner_score}</strong>` : ""}
        ${assessment ? `<span class="rating-pill rating-${escapeAttr(assessment.agent_rating || "Weak")}">${escapeHtml(assessment.agent_rating || "")}</span>` : ""}
        ${assessment?.editorial_rank ? `<span>Editorial rank ${escapeHtml(String(assessment.editorial_rank))}</span>` : ""}
        ${decision ? `<span class="decision-pill decision-${escapeAttr(decision)}">${decisionLabel(decision)}</span>` : ""}
        ${saving ? `<span>Saving...</span>` : ""}
      </div>
      <h3>${escapeHtml(lead.title || "Untitled")}</h3>
      <p>${escapeHtml(lead.likely_mfo_angle || lead.mfo_audience_fit || lead.weakness_or_rejection_reason || "")}</p>
      ${assessment ? `
        <dl class="recommendation-grid assessment-grid">
          <div><dt>Agent reason</dt><dd>${escapeHtml(assessment.concise_reason || "")}</dd></div>
          <div><dt>MFO angle</dt><dd>${escapeHtml(assessment.mfo_angle || "")}</dd></div>
          <div><dt>Evidence risk</dt><dd>${escapeHtml(assessment.evidence_risk || "")}</dd></div>
          <div><dt>Archive warning</dt><dd>${escapeHtml(assessment.archive_overlap_warning || "")}</dd></div>
          <div><dt>Ranking difference</dt><dd>${escapeHtml(assessment.why_editorial_ranking_differs || "")}</dd></div>
          <div><dt>Agent action</dt><dd>${escapeHtml(assessment.recommended_action || "")}</dd></div>
        </dl>
      ` : `<div class="empty-state compact">No agent assessment imported for this candidate.</div>`}
      <div class="lead-facts">
        <span>Published: ${shortDate(lead.published_at)}</span>
        <span>Discovered: ${shortDate(lead.discovered_at)}</span>
        <span>Overlap: ${escapeHtml(lead.archive_overlap?.risk || lead.archive_overlap || "none")}</span>
      </div>
      <div class="lead-actions">
        <a class="btn btn-secondary" href="${escapeAttr(lead.source_url || "#")}" target="_blank" rel="noreferrer">Open</a>
        ${decisionButtons(lead.lead_id, decision, saving)}
      </div>
    `;
    el.appendChild(card);
  });
  renderExcluded(results);
}

function leadsForActiveTab(results) {
  if (reviewPacket?.packet?.review_candidates?.[activeLeadTab]) {
    return reviewPacket.packet.review_candidates[activeLeadTab] || [];
  }
  const all = activeLeadTab === "manual" ? manualStoryLeadFallbacks() : (results?.[activeLeadTab]?.leads || []);
  return all.slice(0, 10).map((lead, index) => ({ ...lead, raw_scanner_rank: lead.raw_scanner_rank || index + 1 }));
}

function manualStoryLeadFallbacks() {
  return manualStories.map((story, index) => ({
    lead_id: `manual:${index + 1}`,
    scanner_type: "manual",
    source_name: "Editor supplied",
    title: story.text,
    source_url: story.url || "",
    status: "manual",
    raw_scanner_rank: index + 1,
    likely_mfo_angle: "Editor-supplied lead. Verify before commissioning.",
  }));
}

function setLeadTab(tab) {
  activeLeadTab = tab;
  document.querySelectorAll(".tab-button").forEach((button) => {
    button.classList.toggle("active", button.textContent.toLowerCase() === tab);
  });
  if (editorialResults) renderLeadInbox(editorialResults);
}

function assessmentMap() {
  const map = {};
  (lastAgentReview?.reviewed_candidates || []).forEach((item) => {
    if (item?.lead_id) map[item.lead_id] = item;
  });
  return map;
}

function renderExcluded(results) {
  const excludedEl = document.getElementById("excluded-list");
  if (!excludedEl) return;
  const excluded = reviewPacket?.packet?.excluded_candidates?.[activeLeadTab]
    || (results?.[activeLeadTab]?.leads || []).filter((lead) =>
      ["already_covered", "rejected", "skipped"].includes(lead.status)
    );
  excludedEl.replaceChildren();
  if (!excluded.length) {
    excludedEl.textContent = "No excluded candidates for this lane.";
    return;
  }
  excluded.slice(0, 40).forEach((lead) => {
    const row = document.createElement("div");
    row.className = "rejected-row";
    row.innerHTML = `<strong>${escapeHtml(lead.lead_id || "")}</strong>: ${escapeHtml(lead.title || "")}<br><span>${escapeHtml(lead.weakness_or_rejection_reason || lead.status || "")}</span>`;
    excludedEl.appendChild(row);
  });
}

function setPrepareReviewState(state, message = "") {
  const button = document.getElementById("prepare-review-btn");
  const status = document.getElementById("prepare-review-status");
  if (!button || !status) return;
  const isLoading = state === "loading";
  button.disabled = isLoading;
  button.classList.toggle("btn-loading", isLoading);
  button.textContent = isLoading ? "Preparing packet..." : "Prepare Agent Review";
  status.textContent = message;
  status.classList.toggle("hidden", !message);
}

async function saveLeadDecision(leadId, decision) {
  if (savingDecisionIds.has(leadId)) return;
  hideEditorialError();
  const previous = editorialResults?.decisions?.[leadId] || null;
  savingDecisionIds.add(leadId);
  applyDecisionLocally({ lead_id: leadId, decision, note: previous?.note || "", updated_at: new Date().toISOString() });
  renderDecisionSurfaces();
  try {
    const res = await fetch("/api/editorial/decisions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lead_id: leadId, decision, note: "" }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to save decision"));
    applyDecisionLocally(data);
    if (decision === "commission") {
      applyProductionQueueLocally({
        lead_id: leadId,
        status: "commissioned",
        source_lead: allKnownLeads().find((lead) => lead.lead_id === leadId) || null,
        assessment: assessmentMap()[leadId] || null,
        updated_at: data.updated_at,
      });
    }
  } catch (e) {
    if (previous) {
      applyDecisionLocally(previous);
    } else if (editorialResults?.decisions) {
      delete editorialResults.decisions[leadId];
    }
    showEditorialError(e.message);
  } finally {
    savingDecisionIds.delete(leadId);
    renderDecisionSurfaces();
  }
}

async function prepareAgentReview() {
  hideEditorialError();
  setPrepareReviewState("loading", "Preparing review packet...");
  try {
    const res = await fetch("/api/editorial/review-packet", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manual_stories: manualStories }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to prepare review packet"));
    reviewPacket = data;
    document.getElementById("packet-actions").classList.remove("hidden");
    const creatorCount = data.packet?.review_candidates?.creator?.length || 0;
    const newsCount = data.packet?.review_candidates?.news?.length || 0;
    const researchCount = data.packet?.review_candidates?.research?.length || 0;
    const manualCount = data.packet?.review_candidates?.manual?.length || 0;
    const summary = `${creatorCount} Creator, ${newsCount} News, ${researchCount} Research and ${manualCount} Manual candidates ready.`;
    document.getElementById("packet-summary").textContent = summary;
    setPrepareReviewState("idle", summary);
    if (editorialResults) renderLeadInbox(editorialResults);
  } catch (e) {
    showEditorialError(e.message);
    setPrepareReviewState("idle", "Packet preparation failed.");
  } finally {
    const button = document.getElementById("prepare-review-btn");
    if (button) button.disabled = false;
  }
}

function addManualStory() {
  const input = document.getElementById("manual-story-input");
  const text = input.value.trim();
  if (!text) return;
  const match = text.match(/https?:\/\/\S+/);
  manualStories.push({ text, url: match ? match[0].replace(/[).,]$/, "") : "" });
  input.value = "";
  renderManualStories();
  if (activeLeadTab === "manual" && editorialResults) renderLeadInbox(editorialResults);
}

function renderManualStories() {
  const el = document.getElementById("manual-story-list");
  el.replaceChildren();
  manualStories.forEach((story, index) => {
    const item = document.createElement("div");
    item.className = "manual-story-item";
    item.innerHTML = `<span>${escapeHtml(story.text)}</span><button class="btn btn-secondary" onclick="removeManualStory(${index})">Remove</button>`;
    el.appendChild(item);
  });
}

function removeManualStory(index) {
  manualStories.splice(index, 1);
  renderManualStories();
  if (activeLeadTab === "manual" && editorialResults) renderLeadInbox(editorialResults);
}

async function copyReviewPacket() {
  if (!reviewPacket) return;
  await navigator.clipboard.writeText(reviewPacket.markdown);
  document.getElementById("packet-summary").textContent = "Packet copied.";
}

function downloadReviewPacket(format) {
  if (!reviewPacket) return;
  const content = format === "json"
    ? JSON.stringify(reviewPacket.packet, null, 2)
    : reviewPacket.markdown;
  const blob = new Blob([content], { type: format === "json" ? "application/json" : "text/markdown" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = format === "json" ? "mfo-review-packet.json" : "mfo-review-packet.md";
  link.click();
  URL.revokeObjectURL(url);
}

function loadAgentResponseFile(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    document.getElementById("agent-response-input").value = reader.result;
  };
  reader.readAsText(file);
}

async function importAgentReview() {
  const errorEl = document.getElementById("agent-import-error");
  errorEl.classList.add("hidden");
  let parsed;
  try {
    parsed = JSON.parse(document.getElementById("agent-response-input").value);
  } catch (e) {
    errorEl.textContent = "The pasted response is not valid JSON.";
    errorEl.classList.remove("hidden");
    return;
  }
  const expectedIds = allPacketCandidates().map((lead) => lead.lead_id).filter(Boolean);
  if (expectedIds.length) {
    const reviewedIds = new Set((parsed.reviewed_candidates || []).map((item) => item?.lead_id));
    const missingIds = expectedIds.filter((leadId) => !reviewedIds.has(leadId));
    if (missingIds.length) {
      errorEl.textContent = `The response is missing assessments for ${missingIds.length} supplied candidate(s): ${missingIds.slice(0, 6).join(", ")}${missingIds.length > 6 ? "…" : ""}`;
      errorEl.classList.remove("hidden");
      return;
    }
  }
  try {
    const res = await fetch("/api/editorial/agent-review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ response: parsed }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Malformed supervisor response"));
    lastAgentReview = data.response;
    renderAgentReview(lastAgentReview);
    renderProductionQueue();
  } catch (e) {
    errorEl.textContent = e.message;
    errorEl.classList.remove("hidden");
  }
}

function renderAgentReview(review) {
  const list = document.getElementById("recommendations-list");
  const assessments = assessmentMap();
  const candidates = allPacketCandidates();
  const candidateMap = Object.fromEntries(candidates.map((lead) => [lead.lead_id, lead]));
  const recommended = (review.recommended_ids || []).map((leadId) => ({
    lead: candidateMap[leadId],
    assessment: assessments[leadId],
    leadId,
  }));
  list.className = recommended.length ? "recommendations-list" : "recommendations-list empty-state";
  list.replaceChildren();
  if (!recommended.length) {
    list.textContent = "No recommended stories in imported review.";
  }
  recommended.forEach((item, index) => {
    const lead = item.lead || {};
    const rec = item.assessment || {};
    const decision = editorialResults?.decisions?.[item.leadId]?.decision || "";
    const saving = savingDecisionIds.has(item.leadId);
    const card = document.createElement("article");
    card.className = "recommendation-card";
    card.innerHTML = `
      <div class="lead-meta-row">
        <span class="source-pill">#${escapeHtml(String(index + 1))}</span>
        <span>${escapeHtml(lead.scanner_type || rec.scanner_type || "")}</span>
        <span class="rating-pill rating-${escapeAttr(rec.agent_rating || "Possible")}">${escapeHtml(rec.agent_rating || "Possible")}</span>
        <span>Raw rank ${escapeHtml(String(lead.raw_scanner_rank || ""))}</span>
        ${decision ? `<span class="decision-pill decision-${escapeAttr(decision)}">${decisionLabel(decision)}</span>` : ""}
        ${saving ? `<span>Saving...</span>` : ""}
      </div>
      <h3>${escapeHtml(lead.title || item.leadId)}</h3>
      <dl class="recommendation-grid">
        <div><dt>Reason</dt><dd>${escapeHtml(rec.concise_reason || "")}</dd></div>
        <div><dt>MFO angle</dt><dd>${escapeHtml(rec.mfo_angle || lead.likely_mfo_angle || "")}</dd></div>
        <div><dt>Evidence risk</dt><dd>${escapeHtml(rec.evidence_risk || "")}</dd></div>
        <div><dt>Archive warning</dt><dd>${escapeHtml(rec.archive_overlap_warning || "")}</dd></div>
        <div><dt>Ranking difference</dt><dd>${escapeHtml(rec.why_editorial_ranking_differs || "")}</dd></div>
        <div><dt>Action</dt><dd>${escapeHtml(rec.recommended_action || "")}</dd></div>
      </dl>
      <div class="lead-actions">
        ${decisionButtons(item.leadId, decision, saving)}
      </div>
    `;
    list.appendChild(card);
  });

  if (editorialResults) renderLeadInbox(editorialResults);
  renderProductionQueue();
}

function allPacketCandidates() {
  const grouped = reviewPacket?.packet?.review_candidates || {};
  return ["creator", "news", "research", "manual"].flatMap((key) => grouped[key] || []);
}

// --- Today board (Claude news scan picks) ---------------------------------
let todayBoard = null;

async function refreshToday() {
  try {
    const [todayRes, pipeRes] = await Promise.all([
      fetch("/api/editorial/today"),
      fetch("/api/editorial/pipeline/status"),
    ]);
    todayBoard = await todayRes.json();
    if (todayBoard.decisions) {
      if (!editorialResults) editorialResults = {};
      editorialResults.decisions = { ...(editorialResults.decisions || {}), ...todayBoard.decisions };
    }
    renderToday();
    if (pipeRes.ok) renderPipelineStatus(await pipeRes.json());
  } catch (e) {
    showEditorialError(`Today board: ${e.message}`);
  }
}

// --- Scan now: run one Claude scan cycle on demand -------------------------
let claudeScanPoll = null;

async function runClaudeScanNow() {
  if (!confirm("Run a Claude scan now? It uses API credit (about US$1–2) and sends the phone digest.")) return;
  hideEditorialError();
  try {
    const res = await fetch("/api/editorial/claude-scan/run", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Could not start the scan"));
    renderClaudeScanJob(data);
  } catch (e) {
    showEditorialError(`Scan now: ${e.message}`);
  }
}

async function checkClaudeScanJob() {
  try {
    const res = await fetch("/api/editorial/claude-scan/job");
    if (res.ok) renderClaudeScanJob(await res.json());
  } catch (e) {
    /* server restarting; next poll retries */
  }
}

function renderClaudeScanJob(job) {
  const btn = document.getElementById("claude-scan-btn");
  const el = document.getElementById("claude-scan-status");
  if (!btn || !el) return;
  const running = job?.status === "running";
  btn.disabled = running;
  btn.textContent = running ? "Scanning…" : "Scan now";
  if (running) {
    el.textContent = `Started ${shortDate(job.started_at)} · takes about 4–5 min`;
    if (!claudeScanPoll) claudeScanPoll = setInterval(checkClaudeScanJob, 5000);
    return;
  }
  if (claudeScanPoll) {
    clearInterval(claudeScanPoll);
    claudeScanPoll = null;
    refreshToday();
  }
  if (job?.status === "completed") el.textContent = `Scan finished ${shortDate(job.finished_at)} ·`;
  else if (job?.status === "failed") {
    el.textContent = "";
    showEditorialError(`Scan now failed: ${job.message || "unknown error"}`);
  } else el.textContent = "";
}

function renderPipelineStatus(data) {
  const el = document.getElementById("pipeline-status");
  if (!el) return;
  const last = (data.runs || [])[0];
  const spend = `Claude today US$${(data.claude_spent_today_usd || 0).toFixed(2)} of $${(data.claude_daily_cap_usd || 0).toFixed(2)}`;
  if (!last) {
    el.textContent = `No scheduled run yet · ${spend}`;
    return;
  }
  const problems = (last.problems || []).length ? ` · ${last.problems.length} issue(s): ${last.problems[0]}` : "";
  el.textContent = `Last cycle ${shortDate(last.finished_at || last.started_at)}: ${last.status}${problems} · ${spend}`;
}

function confidenceRating(confidence) {
  return { high: "Strong", medium: "Possible" }[confidence] || "Weak";
}

function renderToday() {
  const list = document.getElementById("today-list");
  const metaEl = document.getElementById("today-meta");
  if (!list) return;
  const paidOff = todayBoard && todayBoard.paid_scan_on === false;
  const meta = paidOff ? null : todayBoard?.trend_scan;
  const leads = paidOff ? [] : todayBoard?.trend_leads || [];
  if (paidOff) {
    const last = todayBoard?.trend_scan;
    metaEl.textContent = `Paid Claude news scan is off${last ? ` (last run ${shortDate(last.generated_at)})` : ""}. The free sections below update every day.`;
  } else if (meta) {
    const cost = meta.cost_usd != null ? ` · US$${Number(meta.cost_usd).toFixed(2)}` : "";
    metaEl.textContent = `Claude news scan ${shortDate(meta.generated_at)} · ${meta.packet_size || "?"} signals read${cost}`;
  }
  list.className = leads.length ? "recommendations-list" : "recommendations-list empty-state";
  list.replaceChildren();
  list.classList.toggle("hidden", paidOff);
  if (!leads.length) {
    list.textContent = meta
      ? `Nothing strong enough to pick this scan. ${meta.corpus_summary || ""}`.trim()
      : "No Claude news scan yet. The scan runs daily at 07:05.";
  }
  leads.forEach((lead) => {
    const evidence = (lead.evidence || []).slice(0, 6).map((e) =>
      `<li><a href="${escapeAttr(e.url || "#")}" target="_blank" rel="noopener">${escapeHtml(e.title || e.url || "")}</a> <span class="small-muted">${escapeHtml(e.source || "")} · ${escapeHtml(shortDate(e.published_at))}</span></li>`
    ).join("");
    const related = (lead.related_mfo_pages || []).map((page) =>
      `<a href="${escapeAttr(page.url)}" target="_blank" rel="noopener">${escapeHtml(page.title)}</a>`
    ).join(" · ");
    const checks = [...(lead.verification_needed || []), ...(lead.editorial_cautions || [])];
    const seoHtml = renderSeo(lead.seo);
    const card = document.createElement("article");
    card.className = "recommendation-card";
    card.innerHTML = `
      <div class="lead-meta-row">
        <span class="source-pill">#${escapeHtml(String(lead.rank || ""))}</span>
        ${lead.story_type === "update" ? `<span class="seo-pill seo-update_existing">Update MFO page</span>` : ""}
        ${lead.seo ? `<span class="seo-pill seo-${escapeAttr(lead.seo.verdict)}">${escapeHtml(lead.seo.label)}</span>` : ""}
        <span class="rating-pill rating-${confidenceRating(lead.confidence)}">${escapeHtml(lead.confidence || "")} confidence</span>
        <span>${escapeHtml(lead.evidence_strength || "")} evidence · ${escapeHtml(String(lead.independent_sources ?? ""))} sources · ${escapeHtml((lead.lanes || []).join(", "))}</span>
      </div>
      <h3>${escapeHtml(lead.title)}</h3>
      <dl class="recommendation-grid">
        <div><dt>What it is</dt><dd>${escapeHtml(lead.source_summary || "")}</dd></div>
        <div><dt>Why now</dt><dd>${escapeHtml(lead.why_moving_now || "")}</dd></div>
        <div><dt>MFO angle</dt><dd>${escapeHtml(lead.likely_mfo_angle || "")}</dd></div>
        <div><dt>Check first</dt><dd>${checks.length ? escapeHtml(checks.join(" · ")) : "Nothing flagged"}</dd></div>
        ${lead.update_url ? `<div><dt>Page to update</dt><dd><a href="${escapeAttr(lead.update_url)}" target="_blank" rel="noopener">${escapeHtml(lead.update_url.replace("https://mensfitnessonline.com.au", ""))}</a></dd></div>` : ""}
        <div><dt>Already on MFO?</dt><dd>${related || "No close match in the archive"}</dd></div>
        ${seoHtml}
      </dl>
      <details><summary>Evidence (${(lead.evidence || []).length})</summary><ul class="evidence-list">${evidence}</ul></details>
      <div class="lead-actions">${voteButtons(todayBoard?.trend_scan?.scan_id, lead.rank, lead.vote)}</div>
    `;
    list.appendChild(card);
  });
  renderDesk(todayBoard?.desk);
  renderFitFood(todayBoard?.fit_food);
  renderTrending(todayBoard?.trending);
  renderEvergreen(todayBoard?.evergreen, todayBoard?.evergreen_scan_id);
  renderEmerging(todayBoard?.emerging_demand);
  const watch = meta?.watchlist || [];
  const watchEl = document.getElementById("today-watchlist");
  if (watchEl) {
    watchEl.classList.toggle("hidden", !watch.length);
    document.getElementById("today-watchlist-items").innerHTML = watch.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
  }
}

function renderDesk(desk) {
  const panel = document.getElementById("desk-panel");
  if (!panel) return;
  panel.classList.toggle("hidden", !desk);
  if (!desk) return;
  const picks = desk.picks || [];
  document.getElementById("desk-summary").textContent =
    `🗞 Opportunity Desk · ${desk.day}` + (picks.length ? ` · ${picks.length} pick${picks.length > 1 ? "s" : ""}` : " · nothing worth writing today");
  document.getElementById("desk-note").textContent = `${desk.note || ""} (US$${Number(desk.cost_usd || 0).toFixed(3)})`;
  const list = document.getElementById("desk-list");
  list.replaceChildren();
  picks.forEach((p, i) => {
    const action = p.action === "NEW PAGE" ? "NEW PAGE" : `${p.action} ${p.update_slug || ""}`;
    const searches = (p.searches || []).slice(0, 4).map((q) =>
      `<li>${escapeHtml(q.query)}: AU ${fmtNum(q.au)} · US ${fmtNum(q.us)}${q.kd != null ? ` · KD ${q.kd}` : ""} · <span class="small-muted">${escapeHtml(q.mfo)}${q.mfo_page ? ` ${escapeHtml(q.mfo_page)}` : ""}</span></li>`).join("");
    const card = document.createElement("article");
    card.className = "recommendation-card";
    card.innerHTML = `
      <div class="lead-meta-row">
        <span class="source-pill">#${i + 1}</span>
        <span class="seo-pill seo-${p.action === "NEW PAGE" ? "write_now" : "update_existing"}">${escapeHtml(action)}</span>
        <span class="rating-pill rating-${confidenceRating(p.confidence)}">${escapeHtml(p.confidence)} confidence</span>
        <span>Deadline: ${escapeHtml(p.deadline)}</span>
      </div>
      <h3>${escapeHtml(p.headline)}</h3>
      <dl class="recommendation-grid">
        <div><dt>Why now</dt><dd>${escapeHtml(p.why_now)}</dd></div>
        <div><dt>Angle</dt><dd>${escapeHtml(p.angle)}</dd></div>
        ${p.gap ? `<div><dt>Gap on the page</dt><dd>${escapeHtml(p.gap)}</dd></div>` : ""}
        <div><dt>Search</dt><dd><ul>${searches}</ul></dd></div>
      </dl>
      <details><summary>Full brief</summary><pre class="brief-md">${escapeHtml(p.brief_md || "")}</pre></details>
      <div class="lead-actions">
        <button class="btn btn-secondary" data-brief="${i}">Copy brief</button>
        ${voteButtons(desk.scan_id, p.rank || i + 1, p.vote)}
      </div>`;
    card.querySelector("[data-brief]").addEventListener("click", () => navigator.clipboard.writeText(p.brief_md || ""));
    list.appendChild(card);
  });
}

function fmtNum(value) {
  return typeof value === "number" ? value.toLocaleString() : "–";
}

function renderSeo(seo) {
  if (!seo) return `<div><dt>Search</dt><dd class="small-muted">Not scored yet (runs after each Claude scan once the OpenSEO key is set).</dd></div>`;
  const d = seo.demand || {};
  const kws = (d.keywords || []).slice(0, 5).map((k) =>
    `<li>${escapeHtml(k.keyword)}: AU ${fmtNum(k.AU_volume)} · US ${fmtNum(k.US_volume)} · KD ${k.AU_kd ?? k.US_kd ?? "–"}</li>`
  ).join("");
  const gsc = (seo.gsc || []).slice(0, 3).map((g) =>
    `<li>"${escapeHtml(g.query)}": ${fmtNum(g.impressions)} impr, pos ${g.position != null ? Number(g.position).toFixed(1) : "–"} → <a href="${escapeAttr(g.page || "#")}" target="_blank" rel="noopener">${escapeHtml((g.page || "").replace("https://mensfitnessonline.com.au", ""))}</a></li>`
  ).join("");
  return `
    <div><dt>Search verdict</dt><dd><strong>${escapeHtml(seo.label)}</strong>: ${escapeHtml(seo.reason)}</dd></div>
    <div><dt>Search demand</dt><dd>${kws ? `<ul class="evidence-list">${kws}</ul>` : "No queries"}</dd></div>
    ${gsc ? `<div><dt>MFO in Google now</dt><dd><ul class="evidence-list">${gsc}</ul></dd></div>` : ""}
  `;
}

const MFO_ROOT = "https://mensfitnessonline.com.au";

function linkOrNone(url, text) {
  return url ? `<a href="${escapeAttr(url)}" target="_blank" rel="noopener">${escapeHtml(text || url)}</a>` : "";
}

function renderFitFood(fitFood) {
  const panel = document.getElementById("fit-food-panel");
  if (!panel) return;
  const items = fitFood?.items || [];
  panel.classList.toggle("hidden", !fitFood);
  if (!fitFood) return;
  const c = fitFood.comparison;
  const cmp = c ? ` · both found ${c.both}, scanner only ${c.scanner}, web only ${c.web_only}` : "";
  const cost = fitFood.cost_usd != null ? ` · US$${Number(fitFood.cost_usd).toFixed(2)}` : "";
  document.getElementById("fit-food-summary").textContent =
    `🥗 Fit food (${items.length}) · ${shortDate(fitFood.generated_at)}${cost}${cmp}`;
  const list = document.getElementById("fit-food-list");
  list.replaceChildren();
  if (!items.length) {
    list.textContent = fitFood.summary || "Nothing strong enough today.";
    return;
  }
  items.forEach((p) => {
    const card = document.createElement("article");
    card.className = "recommendation-card";
    const source = p.original_source_url;
    card.innerHTML = `
      <div class="lead-meta-row">
        <span class="source-pill">${escapeHtml(p.label)}</span>
        <span class="rating-pill rating-${(p.fit_score || 0) >= 8 ? "high" : (p.fit_score || 0) >= 6 ? "medium" : "low"}">${escapeHtml(String(p.fit_score ?? "?"))}/10 fit</span>
        <span>${escapeHtml(p.format || "")}</span>
        ${p.seo ? `<span class="seo-pill seo-${escapeAttr(p.seo.verdict)}">${escapeHtml(p.seo.label)}</span>` : ""}
      </div>
      <h3>${escapeHtml(p.headline || "")}</h3>
      <dl class="recommendation-grid">
        <div><dt>Why care</dt><dd>${escapeHtml(p.why_care || "")}</dd></div>
        <div><dt>When</dt><dd>${escapeHtml(p.first_published || "")}</dd></div>
        <div><dt>Facts</dt><dd>${escapeHtml(p.facts || "")}</dd></div>
        <div><dt>Source</dt><dd>${linkOrNone(source) || "None verified"} <span class="small-muted">(${p.original_source_opened ? "opened" : "not opened"})</span>${p.other_outlet_url ? ` · also ${linkOrNone(p.other_outlet_url)}` : ""}</dd></div>
        ${p.update_url ? `<div><dt>Page to update</dt><dd>${linkOrNone(p.update_url, p.update_url.replace(MFO_ROOT, ""))}</dd></div>` : ""}
        <div><dt>Search</dt><dd>${escapeHtml(p.search_term || "")}${p.demand_note ? ` · ${escapeHtml(p.demand_note)}` : ""}</dd></div>
        <div><dt>Risk</dt><dd>${escapeHtml(p.risk || "")}</dd></div>
      </dl>
      <div class="lead-actions">${voteButtons(fitFood.scan_id, p.rank, p.vote)}</div>
    `;
    list.appendChild(card);
  });
}

function renderEvergreen(ideas, scanId) {
  const panel = document.getElementById("evergreen-panel");
  if (!panel) return;
  ideas = ideas || [];
  panel.classList.toggle("hidden", !ideas.length);
  document.getElementById("evergreen-summary").textContent = `🌲 Evergreen (${ideas.length})`;
  const list = document.getElementById("evergreen-list");
  list.replaceChildren();
  ideas.forEach((idea) => {
    const card = document.createElement("article");
    card.className = "recommendation-card";
    let body;
    if (idea.kind === "refresh") {
      const qs = (idea.queries || []).map((q) =>
        `<li>"${escapeHtml(q.query)}": #${Number(q.position).toFixed(1)}, ${fmtNum(q.impressions)} impr (28 days)</li>`).join("");
      body = `
        <div><dt>Page</dt><dd>${linkOrNone(idea.url, (idea.url || "").replace(MFO_ROOT, ""))}</dd></div>
        <div><dt>In Google</dt><dd><ul class="evidence-list">${qs}</ul></dd></div>
        <div><dt>Do</dt><dd>Push it onto page 1: bring it up to date and answer what those searchers want.</dd></div>
        ${(idea.rivals || []).length ? `<div><dt>Split ranking</dt><dd>${escapeHtml(idea.rivals.join(", "))} also rank. Link or merge them.</dd></div>` : ""}`;
    } else {
      body = `
        ${idea.url ? `<div><dt>Expand page</dt><dd>${linkOrNone(idea.url, idea.url.replace(MFO_ROOT, ""))}</dd></div>` : ""}
        <div><dt>Angle</dt><dd>${escapeHtml(idea.angle || "")}</dd></div>
        ${idea.why_it_lasts ? `<div><dt>Why it lasts</dt><dd>${escapeHtml(idea.why_it_lasts)}</dd></div>` : ""}`;
    }
    card.innerHTML = `
      <div class="lead-meta-row"><span class="source-pill">${idea.kind === "refresh" ? "Refresh" : "New angle"}</span></div>
      <h3>${escapeHtml(idea.title || "")}</h3>
      <dl class="recommendation-grid">${body}</dl>
      <div class="lead-actions">${voteButtons(scanId, idea.rank, idea.vote)}</div>
    `;
    list.appendChild(card);
  });
}

const TRENDING_SOURCE = {
  google: "Google Trends AU", wikipedia: "Wikipedia AU", netflix: "Netflix AU Top 10",
  reddit: "Reddit", youtube: "YouTube", news: "News (most covered)",
};
const TRENDING_ORDER = ["google", "wikipedia", "reddit", "youtube", "news", "netflix"];
let trendTab = "mfo";

function setTrendTab(tab) {
  trendTab = tab;
  renderTrending(todayBoard?.trending);
}

function trendLine(it) {
  const page = it.mfo_page;
  const badge = page
    ? ` · 🔵 MFO has it: ${linkOrNone(page.url, page.url.replace(MFO_ROOT, ""))}`
    : (it.topics || []).length ? ` · <span class="small-muted">fits ${escapeHtml(it.topics.join(", "))}</span>` : "";
  return `<li><strong>${linkOrNone(it.url, it.term)}</strong> · ${escapeHtml(it.traffic || "")}${it.detail ? ` · <span class="small-muted">${escapeHtml(it.detail)}</span>` : ""}${badge}</li>`;
}

function renderTrending(trending) {
  const panel = document.getElementById("trending-panel");
  if (!panel) return;
  panel.classList.toggle("hidden", !trending);
  if (!trending) return;
  document.getElementById("trend-tab-mfo").classList.toggle("active", trendTab === "mfo");
  document.getElementById("trend-tab-all").classList.toggle("active", trendTab === "all");
  const mfoItems = TRENDING_ORDER.flatMap((k) => trending[k] || []);
  const cross = trending.cross || [];
  document.getElementById("trending-summary").textContent =
    `🔥 Trending now (${mfoItems.length} for MFO · ${cross.length} on 2+ platforms) · ${shortDate(trending.computed_at)}`;
  const help = document.getElementById("trending-help");
  const list = document.getElementById("trending-list");
  const skipped = (trending.skipped || []).map((s) => s.split(":")[0]);
  const skippedNote = skipped.length ? ` Not set up yet: ${skipped.map((s) => TRENDING_SOURCE[s] || s).join(", ")} (needs a free key).` : "";
  if (trendTab === "mfo") {
    help.textContent = "Last 24 hours, kept only when it matches an MFO page or topic. Free." + skippedNote;
    list.innerHTML = mfoItems.length
      ? `<ul class="evidence-list">${mfoItems.map((it) => trendLine({ ...it, term: it.term, traffic: `${TRENDING_SOURCE[it.source] || it.source}, ${it.traffic || ""}` })).join("")}</ul>`
      : `<p class="small-muted">Nothing trending in Australia matches MFO right now.</p>`;
    return;
  }
  help.textContent = "Everything big in Australia in the last 24 hours, unfiltered. Subjects on two or more platforms come first." + skippedNote;
  const all = trending.all || {};
  const crossHtml = cross.length
    ? `<div class="trend-source"><h4>🔥 On 2+ platforms</h4><ul class="evidence-list">${cross.map((g) =>
        `<li><strong>${escapeHtml(g.term)}</strong> · ${g.sources.map((s) => escapeHtml(TRENDING_SOURCE[s] || s)).join(", ")}${g.mfo_page ? ` · 🔵 ${linkOrNone(g.mfo_page.url, g.mfo_page.url.replace(MFO_ROOT, ""))}` : ""}
          <br><span class="small-muted">${(g.items || []).map((i) => linkOrNone(i.url, `${TRENDING_SOURCE[i.source] || i.source}: ${i.term}`)).join(" · ")}</span></li>`).join("")}</ul></div>`
    : "";
  const sourcesHtml = TRENDING_ORDER.filter((k) => (all[k] || []).length).map((k) =>
    `<div class="trend-source"><h4>${escapeHtml(TRENDING_SOURCE[k])}</h4><ul class="evidence-list">${all[k].map(trendLine).join("")}</ul></div>`
  ).join("");
  list.innerHTML = crossHtml + sourcesHtml || `<p class="small-muted">No trending data yet.</p>`;
}

function renderEmerging(emerging) {
  const panel = document.getElementById("emerging-panel");
  if (!panel) return;
  const rows = emerging?.rows || [];
  panel.classList.toggle("hidden", !emerging);
  document.getElementById("emerging-summary").textContent =
    `New in Google this week (${rows.length})${emerging ? ` · ${shortDate(emerging.computed_at)}` : ""}`;
  document.getElementById("emerging-list").innerHTML = rows.length
    ? `<ul class="evidence-list">${rows.map((r) =>
        `<li><strong>${escapeHtml(r.query)}</strong>: ${fmtNum(r.impressions_7d)} impr in 7 days (was ${fmtNum(r.impressions_prior_28d)}), pos ${r.position != null ? Number(r.position).toFixed(1) : "–"} · showing <a href="${escapeAttr(r.page || "#")}" target="_blank" rel="noopener">${escapeHtml((r.page || "").replace("https://mensfitnessonline.com.au", "") || "page")}</a></li>`
      ).join("")}</ul>`
    : `<p class="small-muted">Nothing new this week.</p>`;
}

// --- Agent Review via Claude API ------------------------------------------
async function runClaudeReview() {
  const button = document.getElementById("run-claude-review-btn");
  const status = document.getElementById("claude-review-status");
  hideEditorialError();
  button.disabled = true;
  status.classList.remove("hidden");
  status.textContent = "Claude is reviewing every lead (usually 1-3 minutes)...";
  try {
    const res = await fetch("/api/editorial/agent-review/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manual_stories: manualStories }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Claude review failed"));
    reviewPacket = data.packet;
    lastAgentReview = data.response;
    renderAgentReview(lastAgentReview);
    const cost = data.usage?.cost_usd != null ? ` · US$${Number(data.usage.cost_usd).toFixed(2)}` : "";
    status.textContent = `Reviewed ${(data.response.reviewed_candidates || []).length} leads, ${(data.response.recommended_ids || []).length} recommended${cost}.`;
    refreshToday();
  } catch (e) {
    status.textContent = "Review failed.";
    showEditorialError(e.message);
  } finally {
    button.disabled = false;
  }
}

async function loadLatestAgentReview() {
  try {
    const res = await fetch("/api/editorial/agent-review/latest");
    const data = await res.json();
    const review = data.review;
    if (!review) return;
    if (review.packet) reviewPacket = review.packet;
    lastAgentReview = review.response;
    renderAgentReview(lastAgentReview);
    const status = document.getElementById("claude-review-status");
    if (status) {
      status.classList.remove("hidden");
      status.textContent = `Last review ${shortDate(review.imported_at)} (${review.source === "claude-api" ? "Claude" : "manual import"}).`;
    }
  } catch (e) {
    // non-fatal: the Desk still works without a stored review
  }
}

function allKnownLeads() {
  const packetLeads = [...allPacketCandidates(), ...(todayBoard?.trend_leads || [])];
  const resultLeads = ["creator", "news", "research"].flatMap((key) => editorialResults?.[key]?.leads || []);
  const manualLeads = manualStoryLeadFallbacks();
  const map = new Map();
  [...packetLeads, ...resultLeads, ...manualLeads].forEach((lead) => {
    if (lead?.lead_id && !map.has(lead.lead_id)) map.set(lead.lead_id, lead);
  });
  return [...map.values()];
}

function decisionLabel(decision) {
  return {
    commission: "Commissioned",
    hold: "Held",
    reject: "Rejected",
  }[decision] || "";
}

function voteButtons(scanId, rank, vote) {
  if (scanId == null) return "";
  return `
    <button class="btn ${vote === "up" ? "btn-primary" : "btn-secondary"}" onclick="sendVote(${Number(scanId)}, ${Number(rank)}, 'up')">👍 More like this</button>
    <button class="btn ${vote === "down" ? "btn-primary" : "btn-secondary"}" onclick="sendVote(${Number(scanId)}, ${Number(rank)}, 'down')">👎 Not for MFO</button>
    <span class="small-muted">Claude learns from these and from what you publish.</span>
  `;
}

async function sendVote(scanId, rank, vote) {
  try {
    const res = await fetch("/api/editorial/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scan_id: scanId, rank, vote }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const lead = (todayBoard?.trend_leads || []).find((l) => l.rank === rank);
    if (lead) lead.vote = vote;
    renderToday();
  } catch (err) {
    console.error("vote failed", err);
  }
}

function decisionButtons(leadId, decision, saving) {
  const disabled = saving ? "disabled" : "";
  return `
    <button class="btn ${decision === "commission" ? "btn-primary" : "btn-secondary"}" ${disabled} onclick="saveLeadDecision('${escapeAttr(leadId)}', 'commission')">Commission</button>
    <button class="btn ${decision === "hold" ? "btn-primary" : "btn-secondary"}" ${disabled} onclick="saveLeadDecision('${escapeAttr(leadId)}', 'hold')">Hold</button>
    <button class="btn ${decision === "reject" ? "btn-primary" : "btn-secondary"}" ${disabled} onclick="saveLeadDecision('${escapeAttr(leadId)}', 'reject')">Reject</button>
  `;
}

function applyDecisionLocally(decision) {
  if (!editorialResults) editorialResults = {};
  if (!editorialResults.decisions) editorialResults.decisions = {};
  editorialResults.decisions[decision.lead_id] = decision;
}

function applyProductionQueueLocally(item) {
  if (!editorialResults) editorialResults = {};
  if (!editorialResults.production_queue) editorialResults.production_queue = {};
  editorialResults.production_queue[item.lead_id] = {
    ...(editorialResults.production_queue[item.lead_id] || {}),
    ...item,
  };
}

function renderDecisionSurfaces() {
  renderToday();
  if (lastAgentReview) renderAgentReview(lastAgentReview);
  if (editorialResults) renderLeadInbox(editorialResults);
  renderProductionQueue();
}

function renderProductionQueue() {
  const list = document.getElementById("production-queue-list");
  if (!list) return;
  const decisions = editorialResults?.decisions || {};
  const queue = editorialResults?.production_queue || {};
  const leadsById = Object.fromEntries(allKnownLeads().map((lead) => [lead.lead_id, lead]));
  const commissioned = Object.values(decisions)
    .filter((item) => item.decision === "commission")
    .sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
  list.className = commissioned.length ? "lead-list production-queue-list" : "lead-list empty-state";
  list.replaceChildren();
  if (!commissioned.length) {
    list.textContent = "No commissioned stories yet.";
    return;
  }
  commissioned.forEach((item) => {
    const queueItem = queue[item.lead_id] || {};
    const lead = queueItem.source_lead || leadsById[item.lead_id] || {};
    const assessment = queueItem.assessment || assessmentMap()[item.lead_id] || null;
    const status = queueItem.status || "commissioned";
    const hasPacket = Boolean(queueItem.writing_packet_markdown);
    const canDraft = status === "article_imported" || status === "wp_draft_failed";
    const domId = leadDomId(item.lead_id);
    const row = document.createElement("article");
    row.className = "queue-card";
    row.innerHTML = `
      <div class="lead-meta-row">
        <span class="decision-pill decision-commission">${escapeHtml(productionStatusLabel(status))}</span>
        <span>${escapeHtml(lead.scanner_type || item.lead_id.split(":")[0] || "lead")}</span>
        <span>${escapeHtml(item.updated_at ? shortDate(item.updated_at) : "")}</span>
        ${queueItem.wp_yoast_status ? `<span>Yoast: ${escapeHtml(queueItem.wp_yoast_status)}</span>` : ""}
      </div>
      <h3>${escapeHtml(lead.title || item.lead_id)}</h3>
      <p>${escapeHtml(assessment?.mfo_angle || lead.likely_mfo_angle || lead.mfo_audience_fit || "")}</p>
      ${queueItem.wp_error ? `<div class="status-message error">${escapeHtml(queueItem.wp_error)}</div>` : ""}
      ${queueItem.wp_draft_url ? `<div class="small-muted">Draft: ${escapeHtml(queueItem.wp_draft_url)}</div>` : ""}
      ${hasPacket ? `<div class="small-muted">Writing packet prepared.</div>` : ""}
      <textarea id="article-import-${domId}" class="article-import-input" placeholder="Paste complete article JSON"></textarea>
      <div class="lead-actions">
        ${lead.source_url ? `<a class="btn btn-secondary" href="${escapeAttr(lead.source_url)}" target="_blank" rel="noreferrer">Open</a>` : ""}
        <button class="btn btn-secondary" onclick="prepareWritingPacket('${escapeAttr(item.lead_id)}')">Prepare Writing Packet</button>
        <button class="btn btn-secondary" ${hasPacket ? "" : "disabled"} onclick="copyWritingPacket('${escapeAttr(item.lead_id)}')">Copy Packet</button>
        <button class="btn btn-secondary" ${hasPacket ? "" : "disabled"} onclick="downloadWritingPacket('${escapeAttr(item.lead_id)}')">Download Packet</button>
        <button class="btn btn-primary" onclick="importArticleForLead('${escapeAttr(item.lead_id)}')">Import Article</button>
        <button class="btn btn-download queue-draft-btn" ${canDraft ? "" : "disabled"} onclick="createWordPressDraft('${escapeAttr(item.lead_id)}')">Create WordPress Draft</button>
        ${queueItem.wp_edit_url ? `<a class="btn btn-secondary" href="${escapeAttr(queueItem.wp_edit_url)}" target="_blank" rel="noreferrer">Open WP Draft</a>` : ""}
        ${decisionButtons(item.lead_id, item.decision, savingDecisionIds.has(item.lead_id))}
      </div>
    `;
    list.appendChild(row);
  });
}

function leadDomId(leadId) {
  return String(leadId).replace(/[^a-zA-Z0-9_-]/g, "-");
}

function productionStatusLabel(status) {
  return {
    commissioned: "Commissioned",
    writing_packet_prepared: "Packet Prepared",
    article_imported: "Article Imported",
    wp_draft_created: "WP Draft Created",
    wp_draft_failed: "WP Draft Failed",
  }[status] || status;
}

async function prepareWritingPacket(leadId) {
  hideEditorialError();
  const lead = allKnownLeads().find((item) => item.lead_id === leadId) || null;
  const assessment = assessmentMap()[leadId] || null;
  try {
    const res = await fetch(`/api/editorial/production-queue/${encodeURIComponent(leadId)}/writing-packet`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lead, assessment }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to prepare writing packet"));
    applyProductionQueueLocally({
      lead_id: leadId,
      status: data.status,
      source_lead: lead,
      assessment,
      writing_packet: data.packet,
      writing_packet_markdown: data.packet.markdown,
      updated_at: new Date().toISOString(),
    });
    renderProductionQueue();
  } catch (e) {
    showEditorialError(e.message);
  }
}

async function copyWritingPacket(leadId) {
  const markdown = editorialResults?.production_queue?.[leadId]?.writing_packet_markdown;
  if (!markdown) return;
  await navigator.clipboard.writeText(markdown);
}

function downloadWritingPacket(leadId) {
  const markdown = editorialResults?.production_queue?.[leadId]?.writing_packet_markdown;
  if (!markdown) return;
  const blob = new Blob([markdown], { type: "text/markdown" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${leadDomId(leadId)}-writing-packet.md`;
  link.click();
  URL.revokeObjectURL(url);
}

async function importArticleForLead(leadId) {
  hideEditorialError();
  const input = document.getElementById(`article-import-${leadDomId(leadId)}`);
  let article;
  try {
    article = JSON.parse(input.value);
  } catch (e) {
    showEditorialError("The pasted article is not valid JSON.");
    return;
  }
  const lead = allKnownLeads().find((item) => item.lead_id === leadId) || null;
  const assessment = assessmentMap()[leadId] || null;
  try {
    const res = await fetch(`/api/editorial/production-queue/${encodeURIComponent(leadId)}/article`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ article, lead, assessment }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to import article"));
    applyProductionQueueLocally({
      lead_id: leadId,
      status: data.status,
      source_lead: lead,
      assessment,
      article: data.article,
      headline: data.article.headline,
      slug: data.article.slug,
      updated_at: new Date().toISOString(),
    });
    input.value = "";
    renderProductionQueue();
  } catch (e) {
    showEditorialError(e.message);
  }
}

async function createWordPressDraft(leadId) {
  hideEditorialError();
  try {
    const res = await fetch(`/api/editorial/production-queue/${encodeURIComponent(leadId)}/wp-draft`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(getErrorMessage(data, "Failed to create WordPress draft"));
    applyProductionQueueLocally({
      lead_id: leadId,
      status: data.status,
      wp_draft_id: data.wp_draft_id,
      wp_draft_url: data.wp_draft_url,
      wp_edit_url: data.wp_edit_url,
      wp_yoast_status: data.wp_yoast_status,
      wp_error: "",
      updated_at: new Date().toISOString(),
    });
    renderProductionQueue();
  } catch (e) {
    showEditorialError(e.message);
    await refreshEditorialResults();
  }
}

function formatArray(value) {
  return Array.isArray(value) ? value.join(", ") : (value || "");
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttr(value) {
  return escapeHtml(value).replaceAll("`", "&#096;");
}

refreshEditorialResults();
refreshToday();
checkClaudeScanJob();
loadLatestAgentReview();
