let resultRunId = null;
let finishedRun = null;
let activeResearchRunId = null;
let selectedResearchId = null;
// State
    let allTopics = [];
    let currentPage = 1;
    let topicTotal = 0;
    let topicCounts = null;
    let lastDecision = null;
    let topicRequest = 0;
    let searchDebounce = null;
    let pollingFailures = 0;
    async function agentFetch(url, options = {}) {
      const {timeoutMs = 20000, ...requestOptions} = options;
      const headers = new Headers(options.headers || {});
      const token = sessionStorage.getItem("agent_access_key");
      if (token) headers.set("Authorization", `Bearer ${token}`);
      const res = await fetch(url, {...requestOptions, headers, signal: AbortSignal.timeout(timeoutMs)});
      if (res.status === 401) throw new Error("Enter your access key and choose Connect.");
      if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try { detail = (await res.clone().json()).detail || detail; } catch (_) {}
        const error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
        error.status = res.status;
        throw error;
      }
      return res;
    }

    function connectAgent() {
      const input = document.getElementById("access-key");
      if (input.value.trim()) sessionStorage.setItem("agent_access_key", input.value.trim());
      else sessionStorage.removeItem("agent_access_key");
      input.value = "";
      loadReadiness(); loadTopics(); loadSchedule(); loadRunHistory(); checkInitialProgress();
    }

    async function downloadExport(event) {
      event.preventDefault();
      try {
        const res = await agentFetch("/export?status=Approved&format=csv");
        const url = URL.createObjectURL(await res.blob());
        const link = document.createElement("a"); link.href = url; link.download = "research_export.csv"; link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (err) { showToast("Export failed", err.message, "error"); }
    }

    async function loadReadiness() {
      let message;
      try {
        message = (await (await agentFetch("/ready")).json()).message;
      } catch (error) {
        message = "Unable to check research configuration. " + error.message;
      }
      document.querySelectorAll(".research-readiness").forEach(el => el.textContent = message);
    }

    function savedTopics(run) {
      return run.result?.saved ?? run.counts?.records_saved ?? 0;
    }

    function reviewLabel(count) {
      return `Review ${count} new topic${count === 1 ? "" : "s"}`;
    }

    function openRunResults(runId) {
      openOverviewQueue("All");
      resultRunId = runId;
      clearTimeout(searchDebounce);
      return loadTopics();
    }

    async function loadSchedule() {
      try {
        const data = await (await agentFetch("/api/schedule")).json();
        document.getElementById("schedule-time").textContent = data.enabled ? `Daily at ${String(data.hour).padStart(2,"0")}:${String(data.minute).padStart(2,"0")} (${data.timezone})` : "Automatic research is disabled";
        document.getElementById("schedule-detail").textContent = `Catch-up ${data.catch_up_enabled ? "enabled" : "disabled"}. ${data.next_run ? "Next run: " + new Date(data.next_run).toLocaleString() : "No run scheduled."}`;
        document.getElementById("run-max-topics").max = data.max_topics;
      } catch (err) { document.getElementById("schedule-time").textContent = err.message; }
    }

    async function loadRunHistory() {
      const container = document.getElementById("run-history");
      if (!container) return;
      try {
        const history = await (await agentFetch("/api/research/runs")).json();
        container.innerHTML = history.length ? history.map(run => `<article style="padding:12px 0;border-bottom:1px solid currentColor"><strong>${escapeHtml(run.state)}</strong> | ${escapeHtml(new Date(run.started_at * 1000).toLocaleString())}<p>${escapeHtml(run.detail || "")}</p>${run.error ? `<p>${escapeHtml(run.error)}</p>` : ""}${run.result?.errors?.length ? `<details><summary>Failure details</summary>${run.result.errors.map(e => `<p>${escapeHtml(e.title || e.query || "Article")}: ${escapeHtml(e.error)}</p>`).join("")}</details>` : ""}<p>${escapeHtml(run.brief || "Broad AI discovery")}</p><small>Run ${escapeHtml(run.run_id)}</small> ${savedTopics(run) ? `<button class="topic-control-button" data-run="${escapeHtml(run.run_id)}" onclick="openRunResults(this.dataset.run)">${reviewLabel(savedTopics(run))}</button>` : ""}</article>`).join("") : "No runs recorded yet.";
      } catch (err) { container.textContent = err.message; }
    }

    function resetTopicPage() {
      currentPage = 1;
      // Invalidate in-flight responses before the debounced replacement starts.
      topicRequest++;
      document.getElementById("page-prev").disabled = true;
      document.getElementById("page-next").disabled = true;
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(loadTopics, 250);
    }

    function clearTopicFilters(reload = true) {
      resultRunId = null;
      searchQuery = "";
      for (const id of ["global-search", "source-filter", "date-from", "date-until"]) {
        document.getElementById(id).value = "";
      }
      currentPage = 1;
      topicRequest++;
      clearTimeout(searchDebounce);
      if (reload) return loadTopics();
    }

    function updateFilterSummary() {
      const criteria = resultRunId ? [`Results from run ${resultRunId}`] : [];
      if (searchQuery) criteria.push(`Search: "${searchQuery}"`);
      const publisher = document.getElementById("source-filter").value.trim();
      if (publisher) criteria.push(`Publisher: ${publisher}`);
      for (const [id, label] of [["date-from", "From"], ["date-until", "Through"]]) {
        if (document.getElementById(id).value) criteria.push(`${label}: ${document.getElementById(id).value}`);
      }
      document.getElementById("active-filters").textContent = criteria.length
        ? criteria.join(" | ") + ". Clear filters to see all topics in this view."
        : "Showing all topics in this view. Status counts include all saved topics.";
    }
    function changePage(delta) {
      clearTimeout(searchDebounce);
      const lastPage = Math.max(1, Math.ceil(topicTotal / 20));
      currentPage = Math.max(1, Math.min(lastPage, currentPage + delta));
      return loadTopics();
    }

    async function undoReview() {
      if (!lastDecision) return;
      try {
        await agentFetch(`/topics/${lastDecision.topic_id}/undo?event_id=${lastDecision.event_id}`, {method:"POST"});
        lastDecision = null; document.getElementById("undo-review").hidden = true; await loadTopics();
        showToast("Decision restored", "The previous review status has been restored.", "success");
      } catch (err) { showToast("Undo failed", err.message, "error"); }
    }

    let currentFilter = "Pending";
    let searchQuery = "";
    let activeNav = "overview";
    let progressPollTimer = null;
    let fallbackSteps = [
      "Searching sources",
      "Fetching pages",
      "Tracing primary sources",
      "Checking duplicates",
      "Summarizing",
      "Saving records"
    ];

    /* -----------------------------------------------------------
       DOM & Theme Initialization
       ----------------------------------------------------------- */
    document.addEventListener("DOMContentLoaded", () => {
      // Check stored theme
      const savedTheme = localStorage.getItem("research_theme_v18") || "dark";
      document.documentElement.classList.remove("dark", "light");
      document.documentElement.classList.add(savedTheme === "dark" ? "dark" : "light");
      // Browsers may restore old form values on reload. Start from a clean inbox.
      clearTopicFilters(false);
      loadTopics();
      loadSchedule();
      loadRunHistory();
      loadUiSettings();
      loadReadiness();
      // Check if a run is already active on load (e.g. page refresh or scheduled)
      checkInitialProgress();
    });

    async function loadUiSettings() {
      try {
        const data=await (await fetch("/health")).json();
        document.getElementById("access-key-panel").hidden = data.auth_required === false;
      } catch (_) { /* Keep the access control available if configuration cannot be read. */ }
    }

    function renderRunBanner(data) {
      const state = data.running ? "running" : data.state || "idle";
      const labels = {cancelled:"Last run cancelled",running:"Research in progress",completed:"Last run completed",partial:"Last run partially completed",failed:"Last run failed",interrupted:"Last run interrupted",idle:"Ready for research"};
      document.getElementById("lr-status").textContent=labels[state] || "Ready for research";
      document.getElementById("last-run-banner").dataset.state=state;
      const result=data.result || {};
      const counts=data.counts || {};
      for (const [id,value] of [["lr-found",result.found ?? counts.articles_found ?? 0],
        ["lr-saved",result.saved ?? counts.records_saved ?? 0],["lr-duplicates",result.duplicates ?? counts.duplicates_skipped ?? 0],
        ["lr-skipped",result.skipped ?? 0],["lr-rejected",result.rejected ?? 0]])
        document.getElementById(id).textContent=String(value);
    }

    function toggleTheme() {
      const isDark = document.documentElement.classList.contains("dark");
      if (isDark) {
        document.documentElement.classList.remove("dark");
        document.documentElement.classList.add("light");
        localStorage.setItem("research_theme_v18", "light");
      } else {
        document.documentElement.classList.remove("light");
        document.documentElement.classList.add("dark");
        localStorage.setItem("research_theme_v18", "dark");
      }
    }

    /* Navigation & Views */
    function navigateView(viewName) {
      activeNav = viewName;

      // Update sidebar nav active buttons if present
      document.querySelectorAll(".nav-btn").forEach(btn => {btn.classList.remove("active");btn.setAttribute("aria-pressed","false");});
      const activeBtn = document.getElementById(`nav-${viewName}`);
      if (activeBtn) {activeBtn.classList.add("active");activeBtn.setAttribute("aria-pressed","true");}

      // Hide all views
      document.querySelectorAll(".view-container").forEach(v => v.classList.remove("active"));

      if (viewName === "overview") {
        document.getElementById("view-overview").classList.add("active");
        setTopicFilter("Pending");
      } else if (viewName === "verifications") {
        document.getElementById("view-overview").classList.add("active");
        setTopicFilter("Needs Verification");
      } else if (viewName === "approvals") {
        document.getElementById("view-overview").classList.add("active");
        setTopicFilter("Approved");
      } else if (viewName === "duplicates") {
        document.getElementById("view-overview").classList.add("active");
        setTopicFilter("Duplicate");
      } else if (viewName === "run") {
        document.getElementById("view-run").classList.add("active");
      } else if (viewName === "monitoring") {
        document.getElementById("view-monitoring").classList.add("active");
        loadRunHistory(); loadSchedule();
      }
    }

    function openOverviewQueue(filterName) {
      navigateView("overview");
      setTopicFilter(filterName);
      document.getElementById("research-library")?.scrollIntoView({
        behavior:globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
        block:"start"
      });
    }

    function setTopicFilter(filterName, btnEl) {
      currentFilter = filterName;
      // A status chip opens the full queue represented by its count.
      clearTopicFilters(false);

      // Update horizontal filter chips
      document.querySelectorAll(".filter-chip").forEach(chip => {
        if (chip.getAttribute("data-filter") === filterName) {
          chip.classList.add("active");
        } else {
          chip.classList.remove("active");
        }
      });

      resetTopicPage();
    }

    function handleSearch(query, event) {
      // Credential autofill emits a generic input event without an edit type.
      // Accept actual text edits and the search clear action, rather than an
      // autofilled username arriving while another control is being clicked.
      if (event && !event.inputType && event.type !== "search") {
        document.getElementById("global-search").value = searchQuery;
        return;
      }
      searchQuery = (query || "").trim().toLowerCase();
      resetTopicPage();
    }

    /* -----------------------------------------------------------
       Fetching Topics (GET /topics)
       ----------------------------------------------------------- */
    async function loadTopics() {
      const requestId = ++topicRequest;
      updateFilterSummary();
      renderSkeletons();
      try {
        const params = new URLSearchParams({status:currentFilter, q:searchQuery, page:currentPage, page_size:20,
          source:document.getElementById("source-filter").value.trim()});
        if (resultRunId) params.set("run_id", resultRunId);
        if (document.getElementById("date-from").value) params.set("since", document.getElementById("date-from").value);
        if (document.getElementById("date-until").value) params.set("until", document.getElementById("date-until").value);
        const res = await agentFetch(`/api/topics?${params}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (requestId !== topicRequest) return;
        allTopics = data.items; topicTotal = data.total; topicCounts = data.counts;
        const lastPage = Math.max(1, Math.ceil(topicTotal / 20));
        if (currentPage > lastPage) { currentPage = lastPage; return loadTopics(); }
        document.getElementById("page-label").textContent = `${topicTotal} topics | Page ${currentPage} of ${Math.max(1,Math.ceil(topicTotal/20))}`;
        document.getElementById("page-prev").disabled = currentPage <= 1;
        document.getElementById("page-next").disabled = currentPage * 20 >= topicTotal;
        updateCounts();
        applyFiltersAndRender();
      } catch (err) {
        if (requestId !== topicRequest) return;
        resetResearchReader("Research could not be loaded. Use Retry to reconnect.", true);
        showToast("Error loading topics", err.message, "error");
        document.getElementById("topics-list-container").innerHTML = `
          <div class="glass-panel empty-state">
            <div class="empty-icon">!</div>
            <h3>Unable to load research topics</h3>
            <p>${escapeHtml(err.message)}</p>
            <button class="btn-run-primary" style="margin-top: 14px;" onclick="loadTopics()">Retry</button>
          </div>
        `;
      }
    }

    /* -----------------------------------------------------------
       Stats & Badges Counters
       ----------------------------------------------------------- */
    function updateCounts() {
      const counts = {
        total: allTopics.length,
        needsVerification: 0,
        verified: 0,
        approved: 0,
        rejected: 0,
        duplicate: 0
      };

      allTopics.forEach(t => {
        if (t.status === "Approved") counts.approved++;
        else if (t.status === "Rejected") counts.rejected++;
        else if (t.status === "Verified") counts.verified++;
        else if (t.status === "Duplicate") counts.duplicate++;
        else counts.needsVerification++;
      });

      if (topicCounts) {
        counts.total = Object.values(topicCounts).reduce((a,b) => a+b, 0);
        counts.needsVerification = topicCounts["Needs Verification"] || 0;
        counts.verified = topicCounts.Verified || 0; counts.approved = topicCounts.Approved || 0;
        counts.rejected = topicCounts.Rejected || 0; counts.duplicate = topicCounts.Duplicate || 0;
      }
      // Top Stat Cards
      document.getElementById("stat-total").textContent = counts.total.toLocaleString();
      document.getElementById("stat-needs-verification").textContent = counts.needsVerification.toLocaleString();
      document.getElementById("stat-approved").textContent = counts.approved.toLocaleString();
      document.getElementById("stat-duplicate").textContent = counts.duplicate.toLocaleString();

      // Sidebar Badges
      const navVer = document.getElementById("nav-count-verifications");
      if (navVer) navVer.textContent = counts.needsVerification.toLocaleString();
      const navApp = document.getElementById("nav-count-approvals");
      if (navApp) navApp.textContent = counts.approved.toLocaleString();
      const navDup = document.getElementById("nav-count-duplicates");
      if (navDup) navDup.textContent = counts.duplicate.toLocaleString();

      // Horizontal Chip Badges
      const nonDupTotal = counts.total - counts.duplicate;
      const pendingCount = counts.needsVerification + counts.verified;
      const heroPending = document.getElementById("hero-pending");
      if (heroPending) heroPending.textContent = `${pendingCount.toLocaleString()} topics to review`;
      const chipPending = document.getElementById("chip-count-pending");
      if (chipPending) chipPending.textContent = pendingCount.toLocaleString();

      document.getElementById("chip-count-all").textContent = nonDupTotal.toLocaleString();
      document.getElementById("chip-count-needs-verification").textContent = counts.needsVerification.toLocaleString();
      document.getElementById("chip-count-verified").textContent = counts.verified.toLocaleString();
      document.getElementById("chip-count-approved").textContent = counts.approved.toLocaleString();
      document.getElementById("chip-count-rejected").textContent = counts.rejected.toLocaleString();
      document.getElementById("chip-count-duplicate").textContent = counts.duplicate.toLocaleString();
      renderPipelineOverview(counts);
    }

    function renderPipelineOverview(counts) {
      const bar = document.getElementById("pipeline-bar");
      const legend = document.getElementById("pipeline-legend");
      const total = document.getElementById("pipeline-total");
      if (!bar || !legend || !total) return;
      const stages = [
        {label:"Needs verification", count:counts.needsVerification, color:"#6b7e96"},
        {label:"Source supported", count:counts.verified, color:"#9bb5ca"},
        {label:"Approved", count:counts.approved, color:"#408c7c"},
        {label:"Rejected", count:counts.rejected, color:"#a57b73"},
        {label:"Duplicates", count:counts.duplicate, color:"#aaa798"}
      ];
      total.textContent = `${counts.total.toLocaleString()} saved topics`;
      bar.setAttribute("aria-label", stages.map(stage => `${stage.label}: ${stage.count}`).join(", "));
      bar.innerHTML = stages.map(stage => `<span class="pipeline-segment" style="width:${counts.total ? stage.count / counts.total * 100 : 0}%;background:${stage.color}"></span>`).join("");
      legend.innerHTML = stages.map(stage => `<span><i style="background:${stage.color}" aria-hidden="true"></i>${stage.label} <b>${stage.count.toLocaleString()}</b></span>`).join("");
    }

    /* -----------------------------------------------------------
       Render Topics Cards Grid
       ----------------------------------------------------------- */
    function applyFiltersAndRender() {
      const container = document.getElementById("topics-list-container");
      let list = allTopics;

      if (!list || list.length === 0) {
        container.innerHTML = `
          <div class="glass-panel empty-state">
            <div class="empty-icon">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>
              </svg>
            </div>
            <h3 style="font-size: 16px; font-weight: 700; color: hsl(var(--foreground));">No topics in this view</h3>
            <p style="font-size: 13px; margin-top: 4px;">No records match your active filter criteria.</p>
            <button class="topic-control-button" style="margin-top:16px" onclick="clearTopicFilters()">Clear filters and show this queue</button>
          </div>
        `;
        resetResearchReader("No research matches these filters.");
        return;
      }

      container.innerHTML = list.map((topic, index) => {
        const score = typeof topic.score === "number" ? Math.round(topic.score) : (parseInt(topic.score, 10) || 0);
        const scoreClass = score >= 70 ? "score-high" : (score >= 40 ? "score-mid" : "score-low");
        const statusClass = getStatusClass(topic.status);
        const displayStatus = topic.status || "Needs Verification";
        const decision = ["Approved", "Rejected", "Duplicate"].includes(displayStatus) ? displayStatus : "Pending review";
        const evidenceStatus = topic.evidence_status || (displayStatus === "Verified" ? "Source supported" : "Needs verification");
        const statusLabel = decision + " / " + evidenceStatus;
        const rawDate = topic.published_date || topic.created_at;
        const date = rawDate ? new Date(rawDate) : null;
        const dateOptions = /^\d{4}-\d{2}$/.test(rawDate || "") ? {month:"short",year:"numeric"} : {day:"numeric",month:"short",year:"numeric"};
        const dateStr = date && !Number.isNaN(date.getTime()) ? `${topic.published_date ? "Published" : "Added"} ${date.toLocaleDateString(undefined,dateOptions)}` : "Date not recorded";
        const sourceName = topic.primary_source_name || topic.secondary_source_name || getDomain(topic.source_url) || "Research Source";
        
        // Confidence evaluation values
        const rawConf = (topic.confidence || "medium").toLowerCase();
        const confClass = (rawConf === "high" || rawConf === "low") ? rawConf : "medium";
        const confLabel = confClass.charAt(0).toUpperCase() + confClass.slice(1) + " Confidence";
        const confReason = topic.confidence_reason || (
          confClass === "high" ? "Historical confidence label; inspect recorded evidence before relying on it." :
          (confClass === "medium" ? "Primary evidence may be available; inspect recorded passages." :
          "Reported without direct primary research paper from official lab domains.")
        );

        const showActions = displayStatus === "Needs Verification" || displayStatus === "Verified";
        const summaryHasPageChrome = /skip to main|content selection saved|describe the issue below|opens in a new window|license:\s*CC|x\.comFacebook|Preferences Links Images|Mail Copy link/i.test(topic.summary || "");
        const displaySummary = summaryHasPageChrome
          ? "This older summary includes page navigation or metadata. Review the original source before approving this topic."
          : topic.summary || "No summary available. Review the original source before approval.";
        const isLongSummary = displaySummary.length > 280;

        const points = (topic.key_points || "").split("\n")
          .map(point => point.replace(/^[-*\u2022]\s*/, "").trim()).filter(Boolean)
          .filter(point => !/skip to main|content selection saved|describe the issue below/i.test(point));
        if (!points.length) points.push("No key facts recorded. Read the original source before approval.");
        let evidenceText = topic.evidence || "No supporting passages were recorded. Review the original source.";
        if (/^Analysis method:/i.test(evidenceText)) {
          const excerpts = evidenceText.split(/Supporting passages:|Source-matched passages:/i)[1];
          evidenceText = (evidenceStatus === "Source supported"
            ? "Supporting passages were found in the primary source. Independent corroboration has not been checked."
            : "Claim support is incomplete. Compare the summary with the original source before approval.");
          if (excerpts && !/skip to main|content selection saved|describe the issue below/i.test(excerpts))
            evidenceText += " Source passages: " + excerpts.trim();
        }
        const links = [];
        for (const role of ["primary", "secondary"]) {
          const url = topic[`${role}_source_url`];
          if (url && !links.some(link=>link.url===url)) links.push({url, name:topic[`${role}_source_name`] || `${role} source`});
        }
        if (!links.length && topic.source_url) links.push({url:topic.source_url,name:sourceName});
        const sourceLinks = links.map(link=>`<a class="source-link-tag" href="${escapeHtml(safeSourceUrl(link.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(link.name)} <span aria-hidden="true">&#8599;</span></a>`).join("");

        return `
          <article class="glass-panel topic-card" id="topic-card-${topic.id}" style="--row-delay:${Math.min(index, 7) * 35}ms">
            <div class="research-row">
              <div class="research-row-title"><span class="row-source-mark" aria-hidden="true">${escapeHtml(sourceName.charAt(0).toUpperCase())}</span><div><h3><button class="topic-title-link" onclick="selectResearchTopic(${topic.id}, true)" aria-pressed="false">${escapeHtml(topic.title)}</button></h3><p>${escapeHtml(displaySummary)}</p></div></div>
              <div class="research-row-source"><strong>${escapeHtml(sourceName)}</strong><span>${escapeHtml(dateStr)}</span></div>
              <div><span class="status-badge ${statusClass}"><span aria-hidden="true">&#9679;</span> ${escapeHtml(statusLabel)}</span></div>
              <div class="research-row-score" title="Evidence coverage is a heuristic, not a probability of truth."><div><strong>${score}</strong><span>/100</span></div><span class="coverage-track"><i style="width:${Math.max(0, Math.min(100, score))}%"></i></span></div>
              <button class="row-open" onclick="selectResearchTopic(${topic.id}, true)" aria-label="Review ${escapeHtml(topic.title)}">Review <span aria-hidden="true">&#8599;</span></button>
            </div>
            <div class="topic-detail-template" hidden><div>
              <div class="topic-card-header">
                <h3 class="topic-title"><button class="topic-title-link" onclick="selectResearchTopic(${topic.id}, true)" aria-pressed="false">${escapeHtml(topic.title)}</button></h3>
                <span class="score-badge ${scoreClass}" title="Evidence coverage: ${score}/100. A heuristic, not a probability of truth." aria-label="Evidence coverage ${score} out of 100">${score}/100</span>
              </div>

              <div class="topic-meta">
                <span>${escapeHtml(sourceName)}</span>
                <span class="meta-divider" aria-hidden="true">•</span>
                <span>${escapeHtml(dateStr)}</span>
                <span class="meta-divider" aria-hidden="true">•</span>
                <span class="status-badge ${statusClass}">
                  <span>●</span>
                  <span>${escapeHtml(statusLabel)}</span>
                </span>
                <span class="meta-divider" aria-hidden="true">•</span>
                <span class="confidence-badge confidence-${confClass}">
                  <span>●</span>
                  <span>${escapeHtml(confLabel)}</span>
                </span>
              </div>

              <div class="confidence-reason-bar">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0; margin-top:2px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
                <span>${escapeHtml(confReason)}</span>
              </div>

              <div class="topic-summary ${isLongSummary ? 'clamped' : ''}" id="summary-${topic.id}">
                    ${escapeHtml(displaySummary)}
              </div>

              ${isLongSummary ? `
                <button class="btn-toggle-more" onclick="toggleSummary(${topic.id}, this)">Read more</button>
              ` : ''}

              <div class="card-sources" aria-label="Original sources">${sourceLinks}</div>

              <!-- Expandable Inspection Drawer -->
              <div class="topic-details-drawer" id="details-${topic.id}">
                <div>
                  <div class="detail-block-title">Key facts and writing guidance</div>
                  <ul class="detail-points-list">
                    ${points.map(pt => `<li>${escapeHtml(pt)}</li>`).join("")}
                  </ul>
                </div>

                <div>
                  <div class="detail-block-title">Verification Evidence</div>
                  <div style="font-size: 12px; color: hsl(var(--muted-foreground)); line-height: 1.45;">
                    ${escapeHtml(evidenceText)}
                  </div>
                </div>

              </div>

            </div>

            <!-- Actions Row -->
            <div class="topic-actions">
              <button class="btn-action" style="background: hsl(var(--secondary)); color: hsl(var(--muted-foreground));" onclick="toggleDetails(${topic.id}, this)" aria-expanded="false" aria-controls="details-${topic.id}">
                <span>Inspect</span>
              </button>
              ${showActions ? `
                <button class="btn-action btn-action-approve" onclick="approveTopic(${topic.id})">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
                  <span>Approve</span>
                </button>
                <button class="btn-action btn-action-reject" onclick="rejectTopic(${topic.id})">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                  <span>Reject</span>
                </button>
              ` : ''}
            </div></div>
          </article>
        `;
      }).join("");
      const nextSelection = list.find(topic => topic.id === selectedResearchId) || list[0];
      selectResearchTopic(nextSelection.id);
    }

    function resetResearchReader(message, preserveSelection = false) {
      const reader = document.getElementById("reader-content");
      if (!reader || typeof reader.querySelector !== "function") return;
      reader.innerHTML = `<div class="reader-placeholder">${escapeHtml(message)}</div>`;
      const actions = document.getElementById("reader-actions");
      actions.replaceChildren();
      actions.hidden = true;
      document.getElementById("reader-position").textContent = "";
      document.getElementById("reader-prev").disabled = true;
      document.getElementById("reader-next").disabled = true;
      if (!preserveSelection) { selectedResearchId = null; closeResearchReader(); }
    }

    function selectResearchTopic(id, userInitiated = false) {
      const reader = document.getElementById("reader-content");
      const source = document.getElementById(`topic-card-${id}`);
      if (!reader || !source || typeof source.cloneNode !== "function") return;
      selectedResearchId = id;
      document.querySelectorAll("#topics-list-container .topic-card").forEach(card => {
        const selected = card.id === `topic-card-${id}`;
        card.classList.toggle("selected", selected);
        card.querySelector(".topic-title-link").setAttribute("aria-pressed", String(selected));
      });
      const article = source.querySelector(".topic-detail-template").cloneNode(true);
      article.hidden = false;
      article.removeAttribute("id");
      article.removeAttribute("style");
      article.className = "reader-article";
      article.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
      const titleButton = article.querySelector(".topic-title-link");
      titleButton.replaceWith(document.createTextNode(titleButton.textContent));
      article.querySelectorAll(".btn-toggle-more, .topic-actions button[aria-controls]").forEach(node => node.remove());
      const actions = document.getElementById("reader-actions");
      const actionButtons = article.querySelector(".topic-actions");
      actions.replaceChildren(actionButtons);
      actions.hidden = !actionButtons.children.length;
      article.querySelector(".topic-summary").classList.remove("clamped");
      article.querySelector(".topic-details-drawer").classList.add("open");
      const summary = article.querySelector(".topic-summary");
      const label = document.createElement("h4");
      label.className = "reader-section-label";
      label.textContent = "Research summary";
      summary.before(label);
      reader.replaceChildren(article);
      const index = allTopics.findIndex(topic => topic.id === id);
      document.getElementById("reader-position").textContent = `${index + 1} / ${allTopics.length}`;
      document.getElementById("reader-prev").disabled = index <= 0;
      document.getElementById("reader-next").disabled = index >= allTopics.length - 1;
      const dialog = document.getElementById("research-reader");
      if (userInitiated && !dialog.open) {
        dialog.appendChild(document.getElementById("toast-container"));
        dialog.showModal();
      }
      reader.scrollTop = 0;
    }

    function restoreToastContainer() {
      document.body.appendChild(document.getElementById("toast-container"));
    }

    function handleResearchBackdrop(event) {
      const dialog = document.getElementById("research-reader");
      if (event.target !== dialog) return;
      const bounds = dialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) closeResearchReader();
    }

    function closeResearchReader() {
      const dialog = document.getElementById("research-reader");
      if (dialog && typeof dialog.close === "function") dialog.close();
    }

    function moveResearchSelection(delta) {
      const index = allTopics.findIndex(topic => topic.id === selectedResearchId);
      const next = allTopics[index + delta];
      if (next) selectResearchTopic(next.id);
    }

    function toggleSummary(id, btn) {
      const el = document.getElementById(`summary-${id}`);
      if (!el) return;
      if (el.classList.contains("clamped")) {
        el.classList.remove("clamped");
        btn.textContent = "Show less";
      } else {
        el.classList.add("clamped");
        btn.textContent = "Read more";
      }
    }

    function toggleDetails(id, btn) {
      btn.setAttribute("aria-expanded", btn.getAttribute("aria-expanded") !== "true");
      const drawer = document.getElementById(`details-${id}`);
      if (!drawer) return;
      if (drawer.classList.contains("open")) {
        drawer.classList.remove("open");
        btn.innerHTML = `<span>Inspect</span>`;
      } else {
        drawer.classList.add("open");
        btn.innerHTML = `<span>Close</span>`;
      }
    }

    /* -----------------------------------------------------------
       Approve / Reject API Handlers
       ----------------------------------------------------------- */
    async function approveTopic(id) {
      try {
        const res = await agentFetch(`/topics/${id}/approve`, { method: "POST" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        
        // Update local state
        const topic = allTopics.find(t => t.id === id);
        if (topic) topic.status = "Approved";
        
        lastDecision = await res.json(); document.getElementById("undo-review").hidden = false;
        showToast("Topic approved", "Available to the connected main UI and content agent through the approved-data endpoints.", "success");
        await loadTopics();
      } catch (err) {
        showToast("Approval failed", err.message, "error");
      }
    }

    async function rejectTopic(id) {
      try {
        const res = await agentFetch(`/topics/${id}/reject`, { method: "POST" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        
        const topic = allTopics.find(t => t.id === id);
        if (topic) topic.status = "Rejected";
        
        lastDecision = await res.json(); document.getElementById("undo-review").hidden = false;
        showToast("Topic rejected", "Review decision recorded. You can undo this action.", "info");
        await loadTopics();
      } catch (err) {
        showToast("Rejection failed", err.message, "error");
      }
    }

    /* -----------------------------------------------------------
       Live Progress Flow UI & Polling (Dark Glass & Amber Accent)
       ----------------------------------------------------------- */
    const APPROVED_SOURCE_CHIPS = [
      "OpenAI",
      "DeepMind",
      "Anthropic",
      "Hugging Face Papers",
      "arXiv",
      "TechCrunch",
      "The Verge",
      "WIRED",
      "Stanford AI Index",
      "The Rundown / TLDR AI",
      "Google News"
    ];

    const STEP_ICONS = [
      // 0: Search sources
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
      // 1: Fetching pages
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>`,
      // 2: Tracing primary sources
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>`,
      // 3: Checking duplicates
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`,
      // 4: Summarizing
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/></svg>`,
      // 5: Saving records
      `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>`
    ];

    const STEP_LABELS = ["Search", "Fetch", "Trace", "Dedupe", "Summarize", "Save"];

    let progressTimerInterval = null;
    let localStartedAt = null;
    let lastRenderedDetail = "";
    let isSuccessViewActive = false;

    function setProgressCardVisible(visible) {
      const overlay = document.getElementById("progress-overlay");
      const grid = document.getElementById("topics-list-container");
      const btn = document.getElementById("run-research-btn");
      const btnText = document.getElementById("run-btn-text");

      if (visible) {
        if (overlay) overlay.classList.remove("hidden");
        if (grid) grid.classList.add("blurred");
        if (btn) btn.disabled = true;
        if (btnText) btnText.textContent = "Researching...";
      } else {
        if (overlay) overlay.classList.add("hidden");
        if (grid) grid.classList.remove("blurred");
        if (btn) btn.disabled = false;
        if (btnText) btnText.textContent = "Run Research";
        resetProgressViews();
      }
    }

    function resetProgressViews() {
      isSuccessViewActive = false;
      const runningView = document.getElementById("progress-running-view");
      const successView = document.getElementById("progress-success-view");
      if (runningView) runningView.style.display = "block";
      if (successView) successView.style.display = "none";
      if (progressTimerInterval) {
        clearInterval(progressTimerInterval);
        progressTimerInterval = null;
      }
      localStartedAt = null;
    }

    function animateCounter(elementId, targetVal) {
      const el = document.getElementById(elementId);
      if (!el) return;
      const target = typeof targetVal === "number" ? targetVal : parseInt(targetVal, 10) || 0;
      if (globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) {
        el.textContent = target;
        return;
      }
      const current = parseInt(el.textContent, 10) || 0;
      if (current === target) return;

      const duration = 350;
      const start = current;
      const diff = target - start;
      const startTime = performance.now();

      function update(now) {
        const elapsed = now - startTime;
        const ratio = Math.min(1, elapsed / duration);
        el.textContent = Math.round(start + diff * ratio);
        if (ratio < 1) requestAnimationFrame(update);
      }
      requestAnimationFrame(update);
    }

    function formatTime(seconds) {
      const s = Math.max(0, Math.floor(seconds));
      const mm = String(Math.floor(s / 60)).padStart(2, "0");
      const ss = String(s % 60).padStart(2, "0");
      return `${mm}:${ss}`;
    }

    function renderSourceChips(activeSources = []) {
      const row = document.getElementById("progress-chips-row");
      if (!row) return;

      const lowerActives = (activeSources || []).map(s => String(s).toLowerCase().trim());
      row.innerHTML = APPROVED_SOURCE_CHIPS.map(chip => {
        const cLower = chip.toLowerCase();
        const isActive = lowerActives.some(a => a.includes(cLower) || cLower.includes(a));
        return `
          <span class="source-chip ${isActive ? 'active' : ''}">
            <svg class="source-chip-tick" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="20 6 9 17 4 12"/>
            </svg>
            <span>${escapeHtml(chip)}</span>
          </span>
        `;
      }).join("");
    }

    async function cancelResearch() {
      if (!activeResearchRunId) return;
      const button = document.getElementById("cancel-research-btn");
      button.disabled = true;
      try {
        await agentFetch(`/api/research/cancel?run_id=${encodeURIComponent(activeResearchRunId)}`, {method:"POST"});
        document.getElementById("cancel-research-note").textContent = "Cancellation requested. Waiting for the current request to finish.";
      } catch (error) {
        button.disabled = false;
        document.getElementById("cancel-research-note").textContent = `Could not cancel: ${error.message}`;
      }
    }

    function renderProgressState(data) {
      activeResearchRunId = data.run_id || null;
      const cancelButton = document.getElementById("cancel-research-btn");
      if (cancelButton) {
        cancelButton.disabled = !data.running || !activeResearchRunId || Boolean(data.cancel_requested);
        cancelButton.textContent = data.cancel_requested ? "Cancelling?" : "Cancel research";
        if (data.cancel_requested) document.getElementById("cancel-research-note").textContent = "Stopping after the current request finishes. Saved topics will be kept.";
        else document.getElementById("cancel-research-note").textContent = "";
      }

      if (isSuccessViewActive) return;

      const steps = data.steps && data.steps.length ? data.steps : fallbackSteps;
      const currentStep = typeof data.step === "number" ? data.step : 0;
      const totalSteps = steps.length;
      const hasError = Boolean(data.error);
      const counts = data.counts || {};

      // 1. Elapsed timer
      if (!localStartedAt && data.started_at) {
        localStartedAt = data.started_at;
      }
      if (!localStartedAt && data.running) {
        localStartedAt = Date.now() / 1000;
      }
      const elapsedSeconds = localStartedAt ? Math.max(0, (Date.now() / 1000) - localStartedAt) : 0;
      const elapsedFormatted = formatTime(elapsedSeconds);
      const timerEl = document.getElementById("progress-elapsed");
      if (timerEl) timerEl.textContent = elapsedFormatted;

      // 2. Percentage calculation: smooth intra-step advance
      let percentage = 8;
      if (data.running) {
        const base = (currentStep / totalSteps) * 100;
        let intra = 0;
        if (currentStep === 0 && (counts.sources_total || 11) > 0) {
          intra = ((counts.sources_checked || 0) / (counts.sources_total || 11)) * 14;
        } else if ((currentStep === 4 || currentStep === 5) && (counts.articles_found || 0) > 0) {
          intra = ((counts.records_saved || 0) / Math.max(counts.articles_found || 1, 1)) * 14;
        }
        percentage = Math.min(97, Math.max(8, Math.round(base + intra)));
      } else if (currentStep >= totalSteps && !hasError) {
        percentage = 100;
      }

      const percentEl = document.getElementById("progress-percent");
      if (percentEl) percentEl.textContent = hasError ? "Run interrupted" : `Stage ${Math.min(currentStep + 1, totalSteps)} of ${totalSteps}`;

      // 3. Progress bar width
      const barFill = document.getElementById("progress-bar-fill");
      if (barFill) barFill.style.width = `${percentage}%`;

      // 4. Horizontal Stepper & Connecting Fill Line
      const stepperRow = document.getElementById("stepper-steps-row");
      if (stepperRow) {
        stepperRow.innerHTML = steps.map((name, idx) => {
          let stateClass = "upcoming";

          if (hasError) {
            if (idx < currentStep) stateClass = "done";
            else if (idx === currentStep) stateClass = "error";
            else stateClass = "upcoming";
          } else {
            if (idx < currentStep) {
              stateClass = "done";
            } else if (idx === currentStep) {
              if (data.running || currentStep < totalSteps) stateClass = "active";
              else stateClass = "done";
            } else {
              stateClass = "upcoming";
            }
          }

          const iconMarkup = stateClass === "done"
            ? `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`
            : stateClass === "error"
            ? `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>`
            : (STEP_ICONS[idx] || STEP_ICONS[0]);

          const labelText = name;

          return `
            <li class="stepper-step-col ${stateClass}" ${stateClass === "active" ? 'aria-current="step"' : ""}>
              <div class="stepper-circle" title="${escapeHtml(name)}">
                ${iconMarkup}
              </div>
              <span class="stepper-step-label">${escapeHtml(labelText)}</span><span class="step-state-label">${({done:"Completed",active:"In progress",error:"Needs attention",upcoming:"Waiting"})[stateClass]}</span>
            </li>
          `;
        }).join("");
      }

      // Stepper connecting line fill width
      const lineFill = document.getElementById("stepper-line-fill");
      if (lineFill) {
        const completedRatio = Math.min(1, Math.max(0, currentStep / (totalSteps - 1)));
        lineFill.style.width = `${Math.round(completedRatio * 100)}%`;
      }

      // 5. Live Detail Text with fade transition
      const detailTextEl = document.getElementById("progress-detail-text");
      if (detailTextEl) {
        const newDetail = data.detail || (steps[currentStep] ? `${steps[currentStep]}...` : "Researching...");
        if (newDetail !== lastRenderedDetail) {
          detailTextEl.style.opacity = "0.3";
          setTimeout(() => {
            detailTextEl.textContent = newDetail;
            detailTextEl.style.opacity = "1";
          }, 120);
          lastRenderedDetail = newDetail;
        }
      }

      // 6. Live Counters with smooth counting animation
      animateCounter("cnt-sources-checked", counts.sources_checked || 0);
      animateCounter("cnt-articles-found", counts.articles_found || 0);
      animateCounter("cnt-duplicates-skipped", counts.duplicates_skipped || 0);
      animateCounter("cnt-records-saved", counts.records_saved || 0);

      // 7. Approved Source Chips
      renderSourceChips(data.active_sources || []);

      // 8. Error display
      const errorEl = document.getElementById("progress-error-line");
      if (errorEl) {
        if (data.error) {
          errorEl.textContent = `Error: ${data.error}`;
          errorEl.style.display = "block";
        } else {
          errorEl.textContent = "";
          errorEl.style.display = "none";
        }
      }
    }

    function showFinishSuccess(counts = {}, elapsedStr = "00:00") {
      isSuccessViewActive = true;
      const runningView = document.getElementById("progress-running-view");
      const successView = document.getElementById("progress-success-view");
      if (runningView) runningView.style.display = "none";
      if (successView) successView.style.display = "block";

      const summaryLine = document.getElementById("finish-summary-line");
      if (summaryLine) {
        const saved = counts.records_saved || 0;
        const dups = counts.duplicates_skipped || 0;
        const needsVerif = counts.needs_verification || 0;
        summaryLine.textContent = `${saved} new topics · ${dups} duplicates skipped · ${needsVerif} need verification`;
      }

      const timeLine = document.getElementById("finish-time-line");
      if (timeLine) {
        timeLine.textContent = `Completed in ${elapsedStr}`;
      }

      const count = savedTopics(finishedRun);
      document.getElementById("btn-view-results").textContent = count ? reviewLabel(count) : "Close";
      if (!count && summaryLine) summaryLine.textContent = finishedRun.detail || "No new topics saved.";
    }

    async function handleFinishViewResults() {
      setProgressCardVisible(false);
      if (finishedRun && savedTopics(finishedRun)) await openRunResults(finishedRun.run_id);
      loadRunHistory();
    }

    function startProgressPolling() {
      if (progressPollTimer) clearTimeout(progressPollTimer);

      const poll = async () => {
        try {
          const res = await agentFetch("/api/research/progress");
          if (!res.ok) return;
          const data = await res.json();
          pollingFailures = 0;

          renderRunBanner(data);
          renderProgressState(data);

          if (data.running) {
            setProgressCardVisible(true);
            progressPollTimer = setTimeout(poll, 1000);
          } else {
            // Pipeline finished
            clearTimeout(progressPollTimer);
            progressPollTimer = null;

            if (data.state === "cancelled") {
              setProgressCardVisible(false);
              showToast("Research cancelled", "Previously saved topics are retained.", "info");
              loadTopics(); loadRunHistory();
            } else if (data.error) {
              // On error, let user inspect the error before auto-clearing
              setTimeout(() => {
                setProgressCardVisible(false);
                showToast(data.state === "partial" ? "Run partially completed" : "Research failed", data.error + " Open Recent runs for details.", "error");
                loadTopics(); loadRunHistory();
              }, 4000);
            } else {
              const timerEl = document.getElementById("progress-elapsed");
              const elapsedStr = timerEl ? timerEl.textContent : "00:00";
              finishedRun = data;
              showFinishSuccess(data.counts || {}, elapsedStr);
            }
          }
        } catch (err) {
          pollingFailures++;
          if (pollingFailures >= 5) {
            setProgressCardVisible(false);
            showToast("Connection interrupted", "The run may still be active. Refresh to reconnect. " + err.message, "error");
          } else { progressPollTimer = setTimeout(poll, Math.min(10000, 1000 * 2 ** pollingFailures)); }
        }
      };

      pollingFailures = 0;
      poll();
    }

    async function checkInitialProgress() {
      try {
        const res = await agentFetch("/api/research/progress");
        if (res.ok) {
          const data = await res.json();
          renderRunBanner(data);
          if (data.running) {
            setProgressCardVisible(true);
            renderProgressState(data);
            startProgressPolling();
          }
        }
      } catch (e) {
        // Silent catch on load
      }
    }

    /* -----------------------------------------------------------
       Trigger Research Run (POST /api/research/run?max_topics=10)
       ----------------------------------------------------------- */
    async function triggerResearch(maxTopics = 10) {
      const btn = document.getElementById("run-research-btn");
      const btnText = document.getElementById("run-btn-text");
      if (btn) btn.disabled = true;
      if (btnText) btnText.textContent = "Researching...";

      resetProgressViews();
      localStartedAt = Date.now() / 1000;

      // Immediately show overlay and render starting state
      renderProgressState({
        running: true,
        step: 0,
        error: null,
        steps: fallbackSteps,
        detail: "Initializing research sources...",
        counts: { sources_checked: 0, sources_total: 11, articles_found: 0, duplicates_skipped: 0, records_saved: 0, needs_verification: 0 },
        active_sources: []
      });
      setProgressCardVisible(true);

      try {
        const params = new URLSearchParams({max_topics: maxTopics});
        const brief = document.getElementById("research-question").value.trim();
        if (brief) params.set("brief", brief);
        const res = await agentFetch(`/api/research/run?${params}`, { method: "POST" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();

        if (data.status === "already_running") {
          showToast("Notice", "A research run is already in progress.", "info");
        } else if (data.status === "started") {
          showToast("Research Started", "Searching the configured sources...", "info");
        }

        // Begin polling for live updates
        startProgressPolling();
      } catch (err) {
        showToast("Run failed", err.message, "error");
        setProgressCardVisible(false);
        if (progressPollTimer) {
          clearTimeout(progressPollTimer);
          progressPollTimer = null;
        }
      }
    }

    function triggerResearchFromStudio() {
      const input = document.getElementById("run-max-topics");
      if (!input.reportValidity()) return;
      triggerResearch(Number(input.value));
      navigateView("overview");
    }

    /* -----------------------------------------------------------
       Helpers
       ----------------------------------------------------------- */
    function getStatusClass(status) {
      switch (status) {
        case "Approved": return "status-badge-approved";
        case "Rejected": return "status-badge-rejected";
        case "Verified": return "status-badge-verified";
        case "Duplicate": return "status-badge-duplicate";
        default: return "status-badge-needs-verification";
      }
    }

    function safeSourceUrl(value) {
      try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) ? url.href : "#"; }
      catch (_) { return "#"; }
    }

    function getDomain(urlStr) {
      if (!urlStr) return "";
      try {
        return new URL(urlStr).hostname.replace(/^www\./, "");
      } catch (e) {
        return urlStr;
      }
    }

    function escapeHtml(text) {
      if (!text) return "";
      return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }

    function renderSkeletons() {
      resetResearchReader("Loading research…", true);
      const container = document.getElementById("topics-list-container");
      container.innerHTML = Array.from({ length: 6 }).map(() => `
        <div class="glass-panel skeleton-card">
          <div class="sk-line" style="width: 70%; height: 20px;"></div>
          <div class="sk-line" style="width: 40%;"></div>
          <div class="sk-line" style="width: 100%; height: 36px; margin-top: 8px;"></div>
        </div>
      `).join("");
    }

    function showToast(title, desc, type = "info") {
      const container = document.getElementById("toast-container");
      const box = document.createElement("div");
      box.className = "toast-box";

      let iconColor = "hsl(var(--primary))";
      if (type === "success") iconColor = "hsl(var(--success))";
      if (type === "error") iconColor = "hsl(var(--destructive))";

      box.innerHTML = `
        <div style="color: ${iconColor}; margin-top: 2px;">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>
          </svg>
        </div>
        <div>
          <div class="toast-title">${escapeHtml(title)}</div>
          <div class="toast-desc">${escapeHtml(desc)}</div>
        </div>
      `;
      container.appendChild(box);

      setTimeout(() => {
        box.style.opacity = "0";
        box.style.transform = "translateY(10px)";
        box.style.transition = "all 0.25s ease";
        setTimeout(() => box.remove(), 250);
      }, 4200);
    }
