"use strict";

const state = {
  profileId: null,
  dashboard: null,
  kits: [],
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const agentMessages = [
  "Scanning official job boards for fresh roles...",
  "Checking ATS keywords & matching your CV projects...",
  "Crafting tailored resume bullets, cover letter & recruiter DM...",
  "Fact-checking claims so everything stays true to your CV...",
];

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function withProfile(url) {
  if (!state.profileId) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}profile_id=${encodeURIComponent(state.profileId)}`;
}

async function requestJson(url, options = {}) {
  const response = await fetch(withProfile(url), options);
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json")
    ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = typeof body === "object" ? body.detail : body;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

function toast(message, isError = false) {
  const element = document.createElement("div");
  element.className = `toast${isError ? " error" : ""}`;
  element.textContent = message;
  $("#toast-region").append(element);
  window.setTimeout(() => element.remove(), 4200);
}

function safeExternalUrl(value) {
  if (typeof value !== "string" || !value.trim()) return "";
  try {
    const url = new URL(value, window.location.href);
    return ["https:", "http:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function renderPreferences() {
  const prefs = state.dashboard?.agent_preferences;
  if (!prefs) return;
  $("#target-roles").value = (prefs.target_roles || []).join(", ");
  const modes = new Set((prefs.work_modes || []).map((mode) =>
    String(mode).toLowerCase().replace("-", ""),
  ));
  $$('input[name="work-mode"]').forEach((input) => {
    input.checked = modes.has(input.value);
  });
}

function sourceName(source) {
  return ({
    the_muse: "The Muse",
    himalayas: "Himalayas",
    arbeitnow: "Arbeitnow",
    jobicy: "Jobicy",
    remotive: "Remotive",
    adzuna: "Adzuna",
    local_demo: "HireTrail",
  })[source] || source || "Job board";
}

function tagList(values, isMissing = false) {
  if (!values?.length) return '<span class="metric-pill">None found</span>';
  return `<div class="tag-list">${values.map((value) =>
    `<span class="keyword${isMissing ? " missing" : ""}">${escapeHtml(value)}</span>`
  ).join("")}</div>`;
}

function renderKits() {
  $("#kit-count").textContent = `${state.kits.length} ${state.kits.length === 1 ? "kit" : "kits"}`;
  $("#kits-empty").classList.toggle("hidden", state.kits.length > 0);
  $("#kit-grid").innerHTML = state.kits.map((kit) => {
    const vacancy = kit.vacancy || {};
    const gap = kit.gap_analysis || {};
    const role = vacancy.role || "Application kit";
    const company = vacancy.company || "Unknown company";
    const applyUrl = safeExternalUrl(vacancy.apply_url || vacancy.source_url);
    const linkedinUrl = safeExternalUrl(vacancy.linkedin_search_url);
    const rozeeUrl = safeExternalUrl(vacancy.rozee_search_url);
    const bullets = kit.tailored_bullets || [];
    const questions = kit.interview_prep || [];
    const copyDm = encodeURIComponent(kit.recruiter_dm || "");
    const copyLetter = encodeURIComponent(kit.cover_letter || "");
    const status = kit.application_status || "pending";
    return `<article class="kit-card" data-kit="${escapeHtml(kit.job_id)}">
      <header class="kit-card-header">
        <div>
          <span class="kit-source">${escapeHtml(sourceName(vacancy.source))}</span>
          <h3 class="kit-title">${escapeHtml(role)}</h3>
          <div class="kit-company">${escapeHtml(company)}${vacancy.location ? ` · ${escapeHtml(vacancy.location)}` : ""}</div>
          <div class="kit-metrics">
            <span class="metric-pill ats">ATS Match ${Number(gap.ats_score || 0)}%</span>
            <span class="metric-pill">Quality ${Number(kit.critic_score || 0).toFixed(1)}/10</span>
            <span class="metric-pill">Status: ${escapeHtml(status.replaceAll("_", " "))}</span>
          </div>
        </div>
        <span class="kit-quality">${escapeHtml(vacancy.work_mode || "Role match")}</span>
      </header>
      <div class="kit-content">
        <section class="kit-detail">
          <h3>KEYWORDS ALREADY IN YOUR RESUME</h3>${tagList(gap.matched_keywords || gap.matched_skills)}
        </section>
        <section class="kit-detail">
          <h3>KEYWORDS TO CONSIDER ADDING (IF ACCURATE)</h3>${tagList(gap.missing_keywords || gap.skill_gaps, true)}
        </section>
        <section class="kit-detail wide">
          <h3>TAILORED RESUME BULLETS</h3>
          ${bullets.length ? `<ul>${bullets.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : "<p>No tailored bullets were recorded.</p>"}
        </section>
        <section class="kit-detail wide">
          <h3>COVER LETTER <button class="copy-button" data-copy="${escapeHtml(copyLetter)}">Copy</button></h3>
          <p class="cover-letter">${escapeHtml(kit.cover_letter || "No cover letter was recorded.")}</p>
        </section>
        <section class="kit-detail">
          <h3>LINKEDIN RECRUITER NOTE <button class="copy-button" data-copy="${escapeHtml(copyDm)}">Copy</button></h3>
          <p>${escapeHtml(kit.recruiter_dm || "No recruiter note was recorded.")}</p>
          <small>${(kit.recruiter_dm || "").length}/299 characters</small>
        </section>
        <section class="kit-detail">
          <h3>INTERVIEW PREP</h3>
          ${questions.length ? `<ol>${questions.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ol>` : "<p>No interview questions were recorded.</p>"}
        </section>
        <section class="kit-detail wide">
          <h3>COLD EMAIL</h3><p class="cover-letter">${escapeHtml(kit.cold_email || "No cold email was recorded.")}</p>
        </section>
      </div>
      <footer class="kit-actions">
        ${applyUrl ? `<a class="button button-dark" href="${escapeHtml(applyUrl)}" target="_blank" rel="noopener noreferrer">Apply on Official Site ↗</a>` : ""}
        ${linkedinUrl ? `<a class="button button-secondary" href="${escapeHtml(linkedinUrl)}" target="_blank" rel="noopener noreferrer">Search Similar on LinkedIn ↗</a>` : ""}
        ${rozeeUrl ? `<a class="button button-secondary" href="${escapeHtml(rozeeUrl)}" target="_blank" rel="noopener noreferrer">Search on Rozee ↗</a>` : ""}
        <button class="button button-dark" data-status="approved" data-job="${escapeHtml(kit.job_id)}">Approve &amp; Download Kit</button>
        <button class="button button-applied" data-status="applied" data-job="${escapeHtml(kit.job_id)}">Mark as Applied</button>
        <button class="button button-secondary" data-status="interview" data-job="${escapeHtml(kit.job_id)}">Track Interview</button>
        <button class="button button-not-for-me" data-feedback-toggle="${escapeHtml(kit.job_id)}">Not For Me</button>
      </footer>
      <div class="feedback-row hidden" data-feedback-row="${escapeHtml(kit.job_id)}">
        <input type="text" maxlength="500" placeholder="A quick reason helps us learn (e.g. location, seniority)">
        <button class="button button-secondary" data-feedback="${escapeHtml(kit.job_id)}">Share reason</button>
      </div>
    </article>`;
  }).join("");
}

async function refreshData() {
  const dashboard = await requestJson("/api/state");
  state.dashboard = dashboard;
  state.profileId = dashboard.profile_id;
  const [kits] = await Promise.all([requestJson("/api/kits")]);
  state.kits = kits.kits || [];
  renderPreferences();
  renderKits();
}

function setAgentStage(index) {
  $$(".robot-card").forEach((card, cardIndex) => {
    card.classList.toggle("active", cardIndex === index);
    card.classList.toggle("complete", cardIndex < index);
  });
  $("#stage-status").textContent = index < 0
    ? "Your application kits are being prepared..."
    : agentMessages[index];
}

async function uploadResume(file) {
  const button = $("#upload-button");
  button.disabled = true;
  button.textContent = "Reading your resume...";
  try {
    const form = new FormData();
    form.append("file", file);
    const result = await requestJson("/api/cv/upload", { method: "POST", body: form });
    const skillCount = (result.skills || []).length;
    const projectCount = (result.projects || []).length;
    $("#resume-summary").textContent =
      `✨ Resume ready · ${skillCount} skills & ${projectCount} projects found`;
    $("#resume-summary").classList.remove("hidden");
    $("#upload-result").textContent =
      `We found ${skillCount} skills and ${projectCount} projects. Your resume is ready for matching.`;
    $("#upload-result").classList.remove("hidden");
    await refreshData();
    $("#cv-file").value = "";
    $("#selected-file").textContent = "";
    $("#step-preferences").scrollIntoView({ behavior: "smooth", block: "center" });
    toast("Resume read and ready!");
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = "Read my resume <span>↗</span>";
  }
}

$("#upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const file = $("#cv-file").files[0];
  if (!file) return toast("Choose your resume first.", true);
  uploadResume(file);
});

$("#cv-file").addEventListener("change", (event) => {
  $("#selected-file").textContent = event.target.files[0]?.name || "";
});

const dropZone = $("#drop-zone");
["dragenter", "dragover"].forEach((name) => dropZone.addEventListener(name, (event) => {
  event.preventDefault();
  dropZone.classList.add("drag-over");
}));
["dragleave", "drop"].forEach((name) => dropZone.addEventListener(name, (event) => {
  event.preventDefault();
  dropZone.classList.remove("drag-over");
}));
dropZone.addEventListener("drop", (event) => {
  const file = event.dataTransfer.files[0];
  if (!file) return;
  const transfer = new DataTransfer();
  transfer.items.add(file);
  $("#cv-file").files = transfer.files;
  $("#selected-file").textContent = file.name;
  uploadResume(file);
});

$("#preferences-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const roles = $("#target-roles").value.split(",").map((role) => role.trim()).filter(Boolean);
  if (!roles.length) return toast("Add at least one role to search for.", true);
  const selectedModes = $$('input[name="work-mode"]:checked').map((input) => input.value);
  const modes = selectedModes.length ? selectedModes : ["remote", "hybrid", "onsite"];
  const button = $("#launch-button");
  button.disabled = true;
  $("#step-agents").classList.remove("hidden");
  $("#step-agents").scrollIntoView({ behavior: "smooth", block: "start" });
  let agentIndex = 0;
  setAgentStage(agentIndex);
  const timer = window.setInterval(() => {
    if (agentIndex < agentMessages.length - 1) {
      agentIndex += 1;
      setAgentStage(agentIndex);
    }
  }, 1700);
  try {
    await requestJson("/api/preferences", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        target_roles: roles,
        work_modes: modes,
        change_reason: "Updated from guided job search.",
      }),
    });
    const result = await requestJson("/api/cycle/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model_mode: "live",
        include_external: true,
        max_jobs: 15,
        location: $("#job-location").value.trim() || null,
      }),
    });
    window.clearInterval(timer);
    $$(".robot-card").forEach((card) => {
      card.classList.remove("active");
      card.classList.add("complete");
    });
    $("#stage-status").textContent = result.job_sources_fallback_used
      ? "The job boards were unavailable, so your crew used bundled sample listings."
      : result.fallback_used
        ? "Your crew finished with a reliable offline backup."
        : "Your crew finished! Your application kits are ready.";
    await refreshData();
    $("#step-kits").classList.remove("hidden");
    $("#step-kits").scrollIntoView({ behavior: "smooth", block: "start" });
    toast(result.job_sources_fallback_used
      ? "Job boards were unavailable; bundled sample listings were used."
      : result.fallback_used
        ? "Search complete using a graceful offline backup."
        : "Your application kits are ready!");
  } catch (error) {
    window.clearInterval(timer);
    setAgentStage(-1);
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
});

async function updateKitStatus(jobId, status) {
  await requestJson(`/api/kits/${encodeURIComponent(jobId)}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
}

document.addEventListener("click", async (event) => {
  const copy = event.target.closest("[data-copy]");
  if (copy) {
    try {
      await navigator.clipboard.writeText(decodeURIComponent(copy.dataset.copy));
      toast("Copied to clipboard.");
    } catch {
      toast("Clipboard access isn't available in this browser.", true);
    }
    return;
  }
  const statusButton = event.target.closest("[data-status]");
  if (statusButton) {
    const { job, status } = statusButton.dataset;
    statusButton.disabled = true;
    try {
      await updateKitStatus(job, status);
      if (status === "approved") {
        window.location.href = withProfile(`/api/kits/${encodeURIComponent(job)}/download`);
        toast("Kit approved and downloading.");
      } else {
        await refreshData();
        toast(status === "applied" ? "Application marked as applied." : "Interview status saved.");
      }
    } catch (error) {
      toast(error.message, true);
      statusButton.disabled = false;
    }
    return;
  }
  const toggle = event.target.closest("[data-feedback-toggle]");
  if (toggle) {
    const row = document.querySelector(`[data-feedback-row="${CSS.escape(toggle.dataset.feedbackToggle)}"]`);
    row?.classList.toggle("hidden");
    return;
  }
  const feedback = event.target.closest("[data-feedback]");
  if (feedback) {
    const row = document.querySelector(`[data-feedback-row="${CSS.escape(feedback.dataset.feedback)}"]`);
    const reason = row?.querySelector("input").value.trim();
    if (!reason) return toast("Add a short reason so we can learn from it.", true);
    feedback.disabled = true;
    try {
      await requestJson(`/api/kits/${encodeURIComponent(feedback.dataset.feedback)}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason }),
      });
      $(`[data-kit="${CSS.escape(feedback.dataset.feedback)}"]`)?.remove();
      state.kits = state.kits.filter((kit) => kit.job_id !== feedback.dataset.feedback);
      renderKits();
      toast("Thanks — we’ll remember that preference.");
    } catch (error) {
      toast(error.message, true);
      feedback.disabled = false;
    }
    return;
  }
  const drawerButton = event.target.closest("[data-drawer]");
  if (drawerButton) openDrawer(drawerButton.dataset.drawer);
});

async function openDrawer(type) {
  const drawer = $("#inspector-drawer");
  const content = $("#drawer-content");
  $("#drawer-title").textContent = type === "traces"
    ? "Behind the Scenes (Agent Traces)" : "System Memory & Logs";
  $("#drawer-backdrop").classList.remove("hidden");
  drawer.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
  content.innerHTML = '<div class="drawer-item">Loading details...</div>';
  try {
    if (type === "traces") {
      const response = await requestJson("/api/traces");
      content.innerHTML = (response.traces || []).map((trace) => `
        <article class="drawer-item"><strong>${escapeHtml(trace.agent_name.replaceAll("_", " "))} · ${escapeHtml(trace.job_id)}</strong>
        <p>${escapeHtml(trace.output_summary)}</p><p>${escapeHtml(trace.input_summary)}</p></article>
      `).join("") || '<div class="drawer-item">Traces will appear after your first search.</div>';
    } else {
      const response = await requestJson("/api/logs?limit=50");
      content.innerHTML = `
        <form class="drawer-form" id="drawer-recall-form">
          <input id="drawer-recall-query" maxlength="4000" placeholder="Ask what the system remembers..." required>
          <button class="button button-dark" type="submit">Recall</button>
        </form>
        <div id="drawer-recall-results"></div>
        <p class="eyebrow">RECENT ACTIVITY</p>
        ${(response.logs || []).map((log) => `
          <article class="drawer-item"><strong>${escapeHtml(log.tool_name)} · ${escapeHtml(log.status)}</strong>
          <p>${escapeHtml(log.output_summary || log.error_message || log.input_summary || "")}</p>
          <p>${escapeHtml(log.started_at)}</p></article>
        `).join("") || '<div class="drawer-item">System activity will appear here.</div>'}`;
    }
  } catch (error) {
    content.innerHTML = `<div class="drawer-item">${escapeHtml(error.message)}</div>`;
  }
}

$("#drawer-content").addEventListener("submit", async (event) => {
  if (event.target.id !== "drawer-recall-form") return;
  event.preventDefault();
  const resultHost = $("#drawer-recall-results");
  resultHost.innerHTML = '<div class="drawer-item">Looking through saved notes...</div>';
  try {
    const result = await requestJson("/api/memory/recall", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: $("#drawer-recall-query").value.trim(), top_k: 5 }),
    });
    resultHost.innerHTML = (result.episodes || []).map((episode) => `
      <article class="drawer-item"><strong>${escapeHtml(episode.source_type)} · ${escapeHtml(episode.job_id || "general")}</strong>
      <p>${escapeHtml(episode.memory_text)}</p></article>
    `).join("") || '<div class="drawer-item">No related saved notes found.</div>';
  } catch (error) {
    resultHost.innerHTML = `<div class="drawer-item">${escapeHtml(error.message)}</div>`;
  }
});

function closeDrawer() {
  $("#inspector-drawer").classList.remove("open");
  $("#inspector-drawer").setAttribute("aria-hidden", "true");
  $("#drawer-backdrop").classList.add("hidden");
}

$("#close-drawer").addEventListener("click", closeDrawer);
$("#drawer-backdrop").addEventListener("click", closeDrawer);
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeDrawer();
});

window.addEventListener("DOMContentLoaded", async () => {
  try {
    await refreshData();
  } catch (error) {
    toast(error.message, true);
  }
});
