(() => {
  const storyList = document.getElementById("storyList");
  const statusFilter = document.getElementById("statusFilter");
  const selectedStory = document.getElementById("selectedStory");
  const frameworkPath = document.getElementById("frameworkPath");
  const browseFrameworkButton = document.getElementById("browseFramework");
  const frameworkBrowser = document.getElementById("frameworkBrowser");
  const frameworkDirectoryList = document.getElementById("frameworkDirectoryList");
  const frameworkBrowseUp = document.getElementById("frameworkBrowseUp");
  const featureSelect = document.getElementById("featureSelect");
  const updateFeatureSelect = document.getElementById("updateFeatureSelect");
  const updateStorySelect = document.getElementById("updateStorySelect");
  const updateArtifactButton = document.getElementById("updateArtifactButton");
  const allowHostedUpdate = document.getElementById("allowHostedUpdate");
  const allowHostedFailureInvestigation = document.getElementById("allowHostedFailureInvestigation");
  const tagExpression = document.getElementById("tagExpression");
  const frameworkGuidance = document.getElementById("frameworkGuidance");
  const includeFrameworkContext = document.getElementById("includeFrameworkContext");
  const analysisModel = document.getElementById("analysisModel");
  const generateModel = document.getElementById("generateModel");
  const updateModel = document.getElementById("updateModel");
  const generateProposalsButton = document.getElementById("generateProposals");
  const generationContextDialog = document.getElementById("generationContextDialog");
  const generationBlueprintDialog = document.getElementById("generationBlueprintDialog");
  const generationContextStatus = document.getElementById("generationContextStatus");
  const generationContextFrameworkSharing = document.getElementById("generationContextFrameworkSharing");
  const generateWithPreparedContextButton = document.getElementById("generateWithPreparedContext");
  const approveGenerationBlueprintButton = document.getElementById("approveGenerationBlueprint");
  const rejectGenerationBlueprintButton = document.getElementById("rejectGenerationBlueprint");
  const jiraStoryId = document.getElementById("jiraStoryId");
  const fetchAnalyzeJiraButton = document.getElementById("fetchAnalyzeJira");
  const jiraFetchStatus = document.getElementById("jiraFetchStatus");
  const jiraStoryDetails = document.getElementById("jiraStoryDetails");
  const generationStatus = document.getElementById("generationStatus");
  const artifactReviewDialog = document.getElementById("artifactReviewDialog");
  const artifactReviewList = document.getElementById("artifactReviewList");
  const artifactReviewStatus = document.getElementById("artifactReviewStatus");
  const artifactReviewProgress = document.getElementById("artifactReviewProgress");
  const artifactReviewAnalysis = document.getElementById("artifactReviewAnalysis");
  const runButton = document.getElementById("runButton");
  const indexFrameworkButton = document.getElementById("indexFramework");
  const executable = document.getElementById("executable");
  const argumentsInput = document.getElementById("arguments");
  const activityState = document.getElementById("activityState");
  const activityEmpty = document.getElementById("activityEmpty");
  const activityEmptyMessage = document.getElementById("activityEmptyMessage");
  const executionReport = document.getElementById("executionReport");
  const reportOutcome = document.getElementById("reportOutcome");
  const reportFeature = document.getElementById("reportFeature");
  const reportStartedAt = document.getElementById("reportStartedAt");
  const reportDuration = document.getElementById("reportDuration");
  const reportExitCode = document.getElementById("reportExitCode");
  const reportPath = document.getElementById("reportPath");
  const reportOutput = document.getElementById("reportOutput");
  const reportOutputHint = document.getElementById("reportOutputHint");
  const reportDetailsOutput = document.getElementById("reportDetailsOutput");
  const refreshRunReportButton = document.getElementById("refreshRunReport");
  const runReportRefreshStatus = document.getElementById("runReportRefreshStatus");
  const frameworkReportActions = document.getElementById("frameworkReportActions");
  const openFrameworkReport = document.getElementById("openFrameworkReport");
  const downloadFrameworkReport = document.getElementById("downloadFrameworkReport");
  const frameworkReportPreview = document.getElementById("frameworkReportPreview");
  const frameworkReportFrame = document.getElementById("frameworkReportFrame");
  const resultOutput = document.getElementById("resultOutput");
  const failureActions = document.getElementById("failureActions");
  const investigateFailureButton = document.getElementById("investigateFailure");
  const repairDialog = document.getElementById("repairDialog");
  const closeRepairDialogButton = document.getElementById("closeRepairDialog");
  const failureModel = document.getElementById("failureModel");
  const startInvestigationButton = document.getElementById("startInvestigation");
  const repairDiagnosis = document.getElementById("repairDiagnosis");
  const repairPlanSection = document.getElementById("repairPlanSection");
  const repairPlan = document.getElementById("repairPlan");
  const repairQuestionSection = document.getElementById("repairQuestionSection");
  const repairQuestion = document.getElementById("repairQuestion");
  const repairAnswer = document.getElementById("repairAnswer");
  const continueRepairButton = document.getElementById("continueRepair");
  const repairDiffSection = document.getElementById("repairDiffSection");
  const repairDiffs = document.getElementById("repairDiffs");
  const repairStatus = document.getElementById("repairStatus");
  const rejectFixButton = document.getElementById("rejectFix");
  let repairApprovalInProgress = false;
  const toast = document.getElementById("toast");
  const generationConsoleSection = document.getElementById("generationConsoleSection");
  const generationConsole = document.getElementById("generationConsole");
  const generationProgressPanel = document.getElementById("generationProgress");
  const generationProgressStage = document.getElementById("generationProgressStage");
  const generationProgressPercent = document.getElementById("generationProgressPercent");
  const generationProgressTrack = document.getElementById("generationProgressTrack");
  const generationProgressFill = document.getElementById("generationProgressFill");
  const generationProgressMessage = document.getElementById("generationProgressMessage");
  const applicationNotesList = document.getElementById("applicationNotesList");
  let stories = [];
  let currentStory = null;
  let toastTimer;
  let frameworkBrowserState = null;
  let runCommandEdited = false;
  let lastRunReport = null;
  let lastRunFeature = "";
  let lastRunFrameworkPath = "";
  let latestRunRequestId = 0;
  let runConsoleVisible = false;
  let testRunInProgress = false;
  let repairResult = null;
  let repairConversation = "";
  let analyzedStoryId = null;
  let generationReview = null;
  let generationReviewActionInProgress = false;
  let generationJobId = null;
  let preparedGenerationContext = null;
  let pendingBlueprintContextId = null;
  let pendingBlueprintId = null;
  let frameworkEvidenceComplete = false;

  const savedPath = localStorage.getItem("oasis.frameworkPath");
  if (savedPath) frameworkPath.value = savedPath;
  includeFrameworkContext.addEventListener("change", () => {
    generationContextFrameworkSharing.checked = includeFrameworkContext.checked;
    updateGenerationContextAvailability();
  });
  generationContextFrameworkSharing.addEventListener("change", () => {
    includeFrameworkContext.checked = generationContextFrameworkSharing.checked;
    updateGenerationContextAvailability();
  });
  frameworkPath.addEventListener("change", () => {
    if (testRunInProgress) {
      frameworkPath.value = lastRunFrameworkPath;
      showToast("Wait for the current test run to finish before changing frameworks.");
      return;
    }
    localStorage.setItem("oasis.frameworkPath", frameworkPath.value.trim());
    analyzedStoryId = null;
    frameworkEvidenceComplete = false;
    preparedGenerationContext = null;
    jiraStoryDetails.hidden = true;
    document.getElementById("jiraFrameworkEvidence").hidden = true;
    generateProposalsButton.disabled = true;
    loadKnowledgeStatus();
  });
  executable.addEventListener("input", () => {
    runCommandEdited = true;
  });
  argumentsInput.addEventListener("input", () => {
    runCommandEdited = true;
  });

  function showToast(message) {
    toast.textContent = message;
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 4500);
  }

  function setRunReportRefreshStatus(label) {
    const time = new Date().toLocaleTimeString([], {
      hour: "numeric",
      minute: "2-digit",
      second: "2-digit",
    });
    runReportRefreshStatus.textContent = `${label} ${time}`;
  }

  function renderGenerationProgress(progress, status) {
    const rawPercentage = progress?.percentage;
    const percentage = Number.isFinite(rawPercentage)
      ? Math.max(0, Math.min(100, Math.round(rawPercentage)))
      : 0;
    const stage = progress?.stage || "queued";
    const stageLabels = {
      queued: "Queued",
      "local-preparation": "Local preparation",
      "fetch-story": "Fetch story",
      "index-framework": "Index framework",
      "retrieve-evidence": "Retrieve evidence",
      "model-proposal": "Generate proposal",
      "candidate-validation": "Validate candidate",
      "feedback-memory": "Save local learning",
      "quality-gates": "Quality gates",
      "review-staging": "Stage for review",
      "awaiting-clarification": "Needs clarification",
      complete: "Complete",
      failed: "Stopped",
    };
    const label = stageLabels[stage] || stage;
    generationProgressPanel.hidden = false;
    generationProgressPanel.dataset.state = status;
    generationProgressStage.textContent = label;
    generationProgressPercent.textContent = `${percentage}%`;
    generationProgressFill.style.width = `${percentage}%`;
    generationProgressTrack.setAttribute("aria-valuenow", String(percentage));
    generationProgressTrack.setAttribute(
      "aria-valuetext",
      `${percentage}% — ${label.toLowerCase()}`,
    );
    generationProgressMessage.textContent = progress?.message || "Waiting for pipeline updates.";
  }

  function activateView(name) {
    document.querySelectorAll("[data-view]").forEach((view) => {
      view.hidden = view.dataset.view !== name;
    });
    document.querySelectorAll(".nav-item[data-view-target]").forEach((item) => {
      const active = item.dataset.viewTarget === name;
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
    const titles = {
      overview: "Overview",
      jira: "Jira",
      "story-teller": "Story Teller",
      run: "Run",
      settings: "Settings",
    };
    document.getElementById("activePageTitle").textContent = titles[name] || "Overview";
    localStorage.setItem("oasis.activeView", name);
  }

  document.querySelectorAll("[data-view-target]").forEach((button) => {
    button.addEventListener("click", () => {
      const view = button.dataset.viewTarget;
      activateView(view);
      if (view === "run" && frameworkPath.value.trim() && !testRunInProgress) {
        void loadLatestRunReport(frameworkPath.value.trim());
      }
    });
  });
  const savedView = localStorage.getItem("oasis.activeView");
  activateView(["overview", "jira", "story-teller", "run", "settings"].includes(savedView)
    ? savedView
    : "overview");

  async function request(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
    const body = await response.text();
    let payload;
    try {
      payload = JSON.parse(body);
    } catch {
      throw new Error(
        response.ok
          ? "The server returned an invalid response."
          : body || `Request failed (${response.status})`,
      );
    }
    if (!response.ok) {
      const detail = payload.detail;
      const message = typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((item) => typeof item === "string" ? item : item?.msg || JSON.stringify(item)).join("; ")
          : `Request failed (${response.status})`;
      throw new Error(message);
    }
    return payload;
  }

  function setActivity(state, label) {
    activityState.className = `activity-state ${state}`;
    activityState.innerHTML = '<span class="health-dot"></span>';
    activityState.append(document.createTextNode(` ${label}`));
  }

  function renderExecutionReport(report, showConsole = true) {
    const passed = report.passed;
    reportOutcome.textContent = passed ? "PASSED" : "FAILED";
    reportOutcome.className = `report-outcome ${passed ? "success" : "failure"}`;
    reportFeature.textContent = report.featurePath || lastRunFeature || "Full suite";
    const startedAt = report.startedAt ? new Date(report.startedAt) : null;
    reportStartedAt.textContent = startedAt && Number.isFinite(startedAt.valueOf())
      ? startedAt.toLocaleString()
      : "—";
    const duration = Number(report.durationSeconds);
    reportDuration.textContent = Number.isFinite(duration)
      ? duration >= 60
        ? `${Math.floor(duration / 60)}m ${(duration % 60).toFixed(0)}s`
        : `${duration.toFixed(1)}s`
      : "—";
    reportExitCode.textContent = report.exitCode ?? "—";
    reportPath.textContent = report.reportPath || "—";
    const output = [
      report.stdout?.trim(),
      report.stderr?.trim() ? `stderr:\n${report.stderr.trim()}` : "",
      report.feedback?.recorded
        ? `Learning feedback: ${report.feedback.labelStrength || report.feedback.attribution}.`
        : report.feedback?.warning,
    ].filter(Boolean).join("\n\n") || "No test output was recorded.";
    reportOutput.textContent = showConsole ? output : "";
    reportOutputHint.textContent = showConsole
      ? "Stdout and stderr are shown after the test process completes."
      : report.stdout?.trim() || report.stderr?.trim()
        ? "Previous run console output is hidden. Select Refresh latest to load it."
        : "No test output was recorded.";
    reportDetailsOutput.textContent = JSON.stringify(report, null, 2);
    const htmlReport = Array.isArray(report.frameworkReports)
      ? report.frameworkReports.find((item) => item?.format === "html" && typeof item.path === "string")
      : null;
    if (htmlReport && lastRunFrameworkPath) {
      const base = `/api/run/report?framework_path=${encodeURIComponent(lastRunFrameworkPath)}&report_path=${encodeURIComponent(htmlReport.path)}`;
      openFrameworkReport.href = base;
      downloadFrameworkReport.href = `${base}&download=true`;
      downloadFrameworkReport.download = htmlReport.path.split("/").pop() || "test-report.html";
      frameworkReportActions.hidden = false;
      frameworkReportPreview.hidden = false;
      frameworkReportFrame.src = base;
    } else {
      openFrameworkReport.removeAttribute("href");
      downloadFrameworkReport.removeAttribute("href");
      downloadFrameworkReport.removeAttribute("download");
      frameworkReportActions.hidden = true;
      frameworkReportPreview.hidden = true;
      frameworkReportPreview.open = false;
      frameworkReportFrame.removeAttribute("src");
    }
  }

  function clearExecutionReport(message) {
    lastRunReport = null;
    activityEmptyMessage.textContent = message;
    activityEmpty.hidden = false;
    executionReport.hidden = true;
    resultOutput.hidden = true;
    resultOutput.textContent = "";
    reportOutcome.textContent = "";
    reportFeature.textContent = "";
    reportStartedAt.textContent = "";
    reportDuration.textContent = "";
    reportExitCode.textContent = "";
    reportPath.textContent = "";
    reportOutput.textContent = "";
    reportOutputHint.textContent = "Stdout and stderr are shown after the test process completes.";
    reportDetailsOutput.textContent = "";
    frameworkReportActions.hidden = true;
    frameworkReportPreview.hidden = true;
    frameworkReportPreview.open = false;
    frameworkReportFrame.removeAttribute("src");
    openFrameworkReport.removeAttribute("href");
    downloadFrameworkReport.removeAttribute("href");
    downloadFrameworkReport.removeAttribute("download");
    failureActions.hidden = true;
  }

  function displayResult(result, state = "success", scrollToResult = true, showConsole = true) {
    activityEmpty.hidden = true;
    const hasExecutionReport = result && typeof result === "object"
      && typeof result.passed === "boolean"
      && (result.reportPath || Object.hasOwn(result, "stdout"));
    executionReport.hidden = !hasExecutionReport;
    resultOutput.hidden = hasExecutionReport;
    if (hasExecutionReport) {
      renderExecutionReport(result, showConsole);
      runConsoleVisible = showConsole;
    } else {
      resultOutput.textContent = typeof result === "string" ? result : JSON.stringify(result, null, 2);
    }
    setActivity(state, state === "success" ? "COMPLETE" : "FAILED");
    lastRunReport = state === "failure" && result?.passed === false && result.reportPath
      ? result
      : null;
    failureActions.hidden = !lastRunReport;
    if (!lastRunReport) {
      repairResult = null;
      repairConversation = "";
    }
    if (scrollToResult) {
      document.getElementById("activity").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function selectStory(story) {
    const changed = currentStory?.id !== story.id;
    currentStory = story;
    if ([...updateStorySelect.options].some((option) => option.value === story.id)) {
      updateStorySelect.value = story.id;
      updateArtifactButton.disabled = !updateFeatureSelect.value;
    }
    if (changed) {
      analyzedStoryId = null;
      frameworkEvidenceComplete = false;
      preparedGenerationContext = null;
      jiraStoryDetails.hidden = true;
      jiraStoryId.value = story.id;
      generationStatus.textContent = "";
    }
    selectedStory.innerHTML = "";
    const icon = document.createElement("span");
    icon.className = "selection-icon";
    icon.textContent = "✓";
    const text = document.createElement("span");
    const title = document.createElement("strong");
    title.textContent = `${story.id} · ${story.title}`;
    const detail = document.createElement("small");
    detail.textContent = `${story.acceptanceCriteria.length} acceptance criteria selected`;
    text.append(title, detail);
    selectedStory.append(icon, text);
    generateProposalsButton.disabled = analyzedStoryId !== story.id || !frameworkEvidenceComplete;
    document.querySelectorAll(".story-card").forEach((card) => {
      card.classList.toggle("selected", card.dataset.storyId === story.id);
      card.setAttribute("aria-pressed", card.dataset.storyId === story.id ? "true" : "false");
    });
  }

  function renderStories() {
    const status = statusFilter.value;
    const visibleStories = stories.filter((story) => !status || story.status === status);
    storyList.replaceChildren();
    document.getElementById("visibleCount").textContent = `${visibleStories.length} ${visibleStories.length === 1 ? "STORY" : "STORIES"}`;
    if (!visibleStories.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No stories match this status.";
      storyList.append(empty);
      return;
    }

    for (const story of visibleStories) {
      const card = document.createElement("button");
      card.className = "story-card";
      card.type = "button";
      card.dataset.storyId = story.id;
      card.setAttribute("aria-pressed", "false");
      const top = document.createElement("span");
      top.className = "story-topline";
      const id = document.createElement("span");
      id.className = "story-id";
      id.textContent = story.id;
      const badge = document.createElement("span");
      badge.className = `status-badge${story.status === "In Progress" ? " in-progress" : ""}`;
      badge.textContent = story.status;
      top.append(id, badge);
      const title = document.createElement("span");
      title.className = "story-title";
      title.textContent = story.title;
      const description = document.createElement("span");
      description.className = "story-description";
      description.textContent = story.description;
      const criteria = document.createElement("span");
      criteria.className = "criteria-count";
      criteria.textContent = `◇ ${story.acceptanceCriteria.length} acceptance criteria`;
      card.append(top, title, description, criteria);
      card.addEventListener("click", () => selectStory(story));
      storyList.append(card);
    }
    if (currentStory) {
      const selected = visibleStories.find((story) => story.id === currentStory.id);
      if (selected) selectStory(selected);
    }
  }

  async function loadStories() {
    storyList.innerHTML = '<div class="loading-state"><span class="spinner"></span>Loading stories from Jira MCP…</div>';
    try {
      stories = await request("/api/stories");
      const previousUpdateStory = updateStorySelect.value;
      updateStorySelect.replaceChildren();
      const chooseStory = document.createElement("option");
      chooseStory.value = "";
      chooseStory.textContent = "Choose a mocked Jira story…";
      updateStorySelect.append(chooseStory);
      for (const story of stories) {
        const option = document.createElement("option");
        option.value = story.id;
        option.textContent = `${story.id} · ${story.title}`;
        updateStorySelect.append(option);
      }
      if (stories.some((story) => story.id === previousUpdateStory)) {
        updateStorySelect.value = previousUpdateStory;
      } else if (currentStory && stories.some((story) => story.id === currentStory.id)) {
        updateStorySelect.value = currentStory.id;
      }
      updateArtifactButton.disabled = !updateStorySelect.value || !updateFeatureSelect.value;
      document.getElementById("storyCount").textContent = String(stories.length).padStart(2, "0");
      document.getElementById("readyCount").textContent = String(stories.filter((story) => story.status === "Ready").length).padStart(2, "0");
      renderStories();
    } catch (error) {
      storyList.replaceChildren();
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "Unable to load stories. Check the Jira MCP and refresh.";
      storyList.append(empty);
      showToast(error.message);
    }
  }

  function renderJiraStory(result) {
    const { story } = result;
    const analysis = result.analysis || {};
    selectStory(story);
    analyzedStoryId = story.id;
    document.getElementById("jiraStoryKey").textContent = story.id;
    document.getElementById("jiraStoryTitle").textContent = story.title;
    document.getElementById("jiraStoryDescription").textContent = story.description;
    const status = document.getElementById("jiraStoryStatus");
    status.textContent = story.status;
    status.classList.toggle("in-progress", story.status === "In Progress");

    const criteria = document.getElementById("jiraCriteria");
    criteria.replaceChildren();
    for (const criterion of story.acceptanceCriteria) {
      const item = document.createElement("li");
      item.textContent = criterion;
      criteria.append(item);
    }
    document.getElementById("jiraAnalysisSummary").textContent =
      analysis.summary || `Model analysis unavailable: ${result.analysisError || "No analysis was returned."}`;
    const criterionAnalysis = document.getElementById("jiraCriterionAnalysis");
    criterionAnalysis.replaceChildren();
    for (const item of analysis.criteria || []) {
      const note = document.createElement("p");
      note.textContent = `${item.criterion} — ${item.test_focus}`;
      criterionAnalysis.append(note);
      for (const unknown of item.unknowns || []) {
        const detail = document.createElement("p");
        detail.className = "analysis-unknown";
        detail.textContent = `Needs clarification: ${unknown}`;
        criterionAnalysis.append(detail);
      }
    }
    const questions = document.getElementById("jiraAnalysisQuestions");
    questions.replaceChildren();
    for (const question of analysis.questions || []) {
      const item = document.createElement("li");
      item.textContent = question;
      questions.append(item);
    }
    questions.hidden = !(analysis.questions || []).length;
    const implementationPlan = document.getElementById("jiraImplementationPlan");
    const implementationNotes = document.getElementById("jiraAnalysisImplementationNotes");
    implementationNotes.replaceChildren();
    for (const note of analysis.implementationNotes || []) {
      const item = document.createElement("li");
      item.textContent = note;
      implementationNotes.append(item);
    }
    implementationPlan.hidden = !(analysis.implementationNotes || []).length;
    renderFrameworkEvidence(result.frameworkEvidence);
    frameworkEvidenceComplete = result.frameworkEvidence?.metadataComplete === true
      && result.frameworkEvidence?.analysisComplete === true;
    jiraStoryDetails.hidden = false;
    generateProposalsButton.disabled = !frameworkEvidenceComplete;
    jiraFetchStatus.textContent = frameworkEvidenceComplete
      ? `Fetched ${story.id} and scanned the selected framework.${result.analysisError ? ` Model analysis is unavailable: ${result.analysisError}` : " Acceptance criteria analysis is available."}`
      : `Fetched ${story.id}, but the selected framework scan is incomplete. Generation is disabled until framework unknowns are resolved.`;
  }

  function renderFrameworkEvidence(evidence) {
    const panel = document.getElementById("jiraFrameworkEvidence");
    panel.hidden = !evidence;
    if (!evidence) return;
    document.getElementById("frameworkEvidenceSummary").textContent =
      `${evidence.frameworkType} · ${evidence.featureFileCount} feature files · ${evidence.testCaseCount} recorded scenarios · ` +
      `${evidence.pageObjects.length} page objects · ${evidence.callHierarchy.length} verified call links · ` +
      `metadata ${evidence.metadataFingerprint.slice(0, 12)}${evidence.analysisComplete ? "" : " · INCOMPLETE SCAN"}`;
    const flows = document.getElementById("frameworkFlows");
    flows.replaceChildren();
    const flowRecords = evidence.navigation.flatMap((feature) =>
      feature.scenarios.map((scenario) => ({
        path: feature.path,
        name: scenario.name,
        steps: scenario.steps || [],
        tags: scenario.tags || [],
      })),
    );
    for (const flow of flowRecords) {
      const item = document.createElement("li");
      item.textContent = `${flow.name} · ${flow.path} · ${flow.steps.length} recorded steps${flow.tags.length ? ` · ${flow.tags.join(" ")}` : ""}`;
      flows.append(item);
    }
    if (!flowRecords.length) {
      const empty = document.createElement("li");
      empty.textContent = "No scenarios were recorded by the static feature scanner.";
      flows.append(empty);
    }
    const objects = document.getElementById("frameworkPageObjects");
    objects.replaceChildren();
    for (const pageObject of evidence.pageObjects) {
      const item = document.createElement("li");
      item.textContent = `${pageObject.name} · ${pageObject.path} · methods: ${pageObject.methods.join(", ") || "none recorded"}`;
      objects.append(item);
    }
    if (!evidence.pageObjects.length) {
      const empty = document.createElement("li");
      empty.textContent = "No page-object classes were recorded by the scanner.";
      objects.append(empty);
    }
    document.getElementById("frameworkPropertyNote").textContent = evidence.propertyInventoryLimitation;
    const calls = document.getElementById("frameworkCallHierarchy");
    calls.replaceChildren();
    for (const link of evidence.callHierarchy) {
      const item = document.createElement("li");
      item.textContent = `${link.from} → ${link.to}`;
      calls.append(item);
    }
    if (!evidence.callHierarchy.length) {
      const empty = document.createElement("li");
      empty.textContent = "No static step-to-page-object calls were resolved.";
      calls.append(empty);
    }
  }

  async function fetchAndAnalyzeJira() {
    setBusy(fetchAnalyzeJiraButton, true, "Fetching and analysing…");
    jiraFetchStatus.textContent = "Reading the mocked Jira record and matching saved application requirements…";
    try {
      const result = await request("/api/jira/fetch-analyze", {
        method: "POST",
        body: JSON.stringify({
          story_id: jiraStoryId.value.trim(),
          framework_path: validateFramework(),
          ...(analysisModel.value ? { model_profile: analysisModel.value } : {}),
          allow_cloud_sharing: selectedModelIsExternal(analysisModel),
        }),
      });
      renderJiraStory(result);
    } catch (error) {
      currentStory = null;
      analyzedStoryId = null;
      frameworkEvidenceComplete = false;
      jiraStoryDetails.hidden = true;
      selectedStory.innerHTML = "";
      const icon = document.createElement("span");
      icon.className = "selection-icon";
      icon.textContent = "＋";
      const prompt = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = "No story selected";
      const detail = document.createElement("small");
      detail.textContent = "Fetch a mocked Jira story to begin";
      prompt.append(title, detail);
      selectedStory.append(icon, prompt);
      generateProposalsButton.disabled = true;
      jiraFetchStatus.textContent = error.message;
      showToast(error.message);
    } finally {
      setBusy(fetchAnalyzeJiraButton, false);
    }
  }

  function generationMetadataSummary(inventory) {
    if (!inventory?.metadataFile || !inventory.metadataComplete) return "";
    return `Mandatory framework metadata: ${inventory.featureFileCount} feature files, ${inventory.testCaseCount} test cases, ${inventory.hookCount} hooks; ${inventory.metadataFile} (${inventory.metadataFingerprint.slice(0, 12)}).`;
  }

  function appendGenerationReviewSummary(artifacts) {
    if (!artifacts.length) return;
    const summary = document.createElement("ul");
    summary.className = "artifact-review-summary";
    for (const artifact of artifacts) {
      const item = document.createElement("li");
      item.textContent = `${artifact.path}: ${artifact.status}`;
      summary.append(item);
    }
    artifactReviewList.append(summary);
  }

  function renderGenerationReview(result, { pauseBeforeNext = false } = {}) {
    generationReview = result;
    const inventory = result.frameworkAnalysis;
    const quality = result.qualityReport;
    const inventorySummary = inventory
      ? `Framework scan: ${inventory.fileCount} files, ${inventory.classCount} classes, ${inventory.methodCount} methods, ${inventory.stepDefinitionCount} step definitions, ${inventory.featureCoverage.length} feature steps matched, and ${inventory.callHierarchy.length} verified call links.`
      : "";
    const metadataSummary = generationMetadataSummary(inventory);
    const callExamples = inventory?.callHierarchy?.slice(0, 5)
      .map((link) => `${link.from} → ${link.to}`);
    artifactReviewAnalysis.textContent = [
      inventorySummary,
      metadataSummary,
      quality?.status === "passed"
        ? `Quality gates passed: ${quality.checks.map((check) => `${check.id} — ${check.detail}`).join("; ")}`
        : "",
      ...(callExamples || []),
      result.analysis || "No generation rationale was returned.",
    ].filter(Boolean).join("\n");
    artifactReviewList.replaceChildren();
    const pending = result.artifacts.filter((artifact) => artifact.status === "pending");
    const reviewed = result.artifacts.filter((artifact) => artifact.status !== "pending");
    const currentArtifact = pauseBeforeNext ? null : pending[0];
    if (pending.length && pauseBeforeNext) {
      artifactReviewProgress.textContent =
        `${reviewed.length} of ${result.artifacts.length} files reviewed. The next file is still pending.`;
      appendGenerationReviewSummary(reviewed);
      const card = document.createElement("article");
      card.className = "artifact-review-card";
      const message = document.createElement("p");
      message.textContent =
        `${pending.length} file${pending.length === 1 ? "" : "s"} remain. Review the next file before deciding whether to write it.`;
      const next = document.createElement("button");
      next.className = "button button-primary";
      next.type = "button";
      next.textContent = "Review next file";
      next.addEventListener("click", (event) => {
        if (event.detail > 1) return;
        renderGenerationReview(result);
      });
      card.append(message, next);
      artifactReviewList.append(card);
    } else if (currentArtifact) {
      artifactReviewProgress.textContent =
        `Reviewing file ${reviewed.length + 1} of ${result.artifacts.length}. Each approval writes only this file.`;
      appendGenerationReviewSummary(reviewed);
      const artifact = currentArtifact;
      const card = document.createElement("article");
      card.className = "artifact-review-card";
      const heading = document.createElement("div");
      heading.className = "artifact-review-card-heading";
      const title = document.createElement("h4");
      title.textContent = artifact.path;
      const state = document.createElement("span");
      state.className = `artifact-review-state ${artifact.status}`;
      state.textContent = artifact.status === "pending"
        ? artifact.operation === "create" ? "NEW FILE · PENDING" : "REPLACE FILE · PENDING"
        : artifact.status.toUpperCase();
      heading.append(title, state);
      const purpose = document.createElement("p");
      purpose.textContent = artifact.purpose;
      const evidence = document.createElement("p");
      evidence.textContent = `Framework evidence: ${(artifact.evidencePaths || []).join(", ") || "none"}`;
      const criteria = document.createElement("p");
      criteria.textContent = `Acceptance criteria: ${(artifact.criteriaCovered || []).join(", ") || "none"}`;
      const diff = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = artifact.operation === "create" ? "Review proposed file" : "Review full-file replacement";
      const diffContent = document.createElement("pre");
      diffContent.className = "repair-diff";
      diffContent.textContent = artifact.diff || artifact.content;
      diff.append(summary, diffContent);
      const actions = document.createElement("div");
      actions.className = "artifact-review-actions";
      if (artifact.status === "pending") {
        const approve = document.createElement("button");
        approve.className = "button button-primary";
        approve.type = "button";
        approve.textContent = "Approve and write this file";
        approve.addEventListener("click", (event) => {
          if (event.detail > 1) return;
          reviewGenerationFile(artifact, "approve");
        });
        const skip = document.createElement("button");
        skip.className = "button button-secondary";
        skip.type = "button";
        skip.textContent = "Skip this file";
        skip.addEventListener("click", (event) => {
          if (event.detail > 1) return;
          reviewGenerationFile(artifact, "skip");
        });
        actions.append(approve, skip);
      }
      card.append(heading, purpose, evidence, criteria, diff, actions);
      artifactReviewList.append(card);
    } else {
        artifactReviewProgress.textContent =
          `All ${result.artifacts.length} proposed files have been reviewed.`;
        appendGenerationReviewSummary(result.artifacts);
    }
    artifactReviewStatus.textContent = pending.length
        ? pauseBeforeNext
          ? "The next file remains unchanged until you review and approve that specific file."
          : reviewed.length
            ? "Only individually approved files were written; the displayed file is still pending."
            : "No framework files have been changed. Approve or skip the displayed file to continue."
        : "Review complete. Approved files were written; skipped files were left unchanged.";
    const cancelButton = document.getElementById("cancelArtifactReview");
    cancelButton.textContent = pending.length ? "Discard pending files" : "Done";
    cancelButton.disabled = generationReviewActionInProgress;
    if (!artifactReviewDialog.open) artifactReviewDialog.showModal();
  }

  async function reviewGenerationFile(artifact, decision) {
    if (
        !generationReview?.proposalId
        || artifact.status !== "pending"
        || generationReviewActionInProgress
    ) return;
    generationReviewActionInProgress = true;
    for (const button of artifactReviewList.querySelectorAll("button")) {
      button.disabled = true;
    }
    document.getElementById("cancelArtifactReview").disabled = true;
    artifactReviewStatus.textContent = `Applying this file's ${decision} decision…`;
    const endpoint = decision === "approve"
      ? "/api/generate/approve-file"
      : "/api/generate/skip-file";
    let result;
    let requestError;
    try {
      result = await request(endpoint, {
        method: "POST",
        body: JSON.stringify({
          proposal_id: generationReview.proposalId,
          file_id: artifact.fileId,
        }),
      });
      artifact.status = result.status;
    } catch (error) {
      requestError = error;
    } finally {
      generationReviewActionInProgress = false;
    }
    if (requestError) {
      renderGenerationReview(generationReview);
      artifactReviewStatus.textContent = requestError.message;
      showToast(requestError.message);
      return;
    }
    renderGenerationReview(generationReview, { pauseBeforeNext: result.remaining > 0 });
    const feedbackMessage = result.feedback?.recorded
      ? " Feedback was recorded locally."
      : result.feedback?.warning
        ? ` ${result.feedback.warning}`
        : "";
    const reviewMessage = result.remaining
      ? `${result.path}: ${result.status}. ${result.remaining} file${result.remaining === 1 ? "" : "s"} remain pending; each requires its own review.`
      : "All files reviewed. Approved files were written; skipped files were left unchanged.";
    artifactReviewStatus.textContent = `${reviewMessage}${feedbackMessage}`;
    generationStatus.textContent = artifactReviewStatus.textContent;
  }

  async function closeGenerationReview() {
    if (generationReviewActionInProgress) return;
    if (generationReview?.proposalId && generationReview.artifacts.some((item) => item.status === "pending")) {
      try {
        await request("/api/generate/cancel", {
          method: "POST",
          body: JSON.stringify({ proposal_id: generationReview.proposalId }),
        });
        generationStatus.textContent = "Unapproved generated files were discarded; previously approved files remain.";
      } catch (error) {
        artifactReviewStatus.textContent = error.message;
        showToast(error.message);
        return;
      }
    }
    artifactReviewDialog.close();
    generationReview = null;
  }

  function updateGenerationContextAvailability() {
    const framework = preparedGenerationContext?.framework;
    const metadataComplete = framework?.metadataComplete === true;
    const sharingEnabled = includeFrameworkContext.checked;
    generateWithPreparedContextButton.disabled = !metadataComplete || !sharingEnabled;
    if (!framework) return;
    if (!metadataComplete) {
      generationContextStatus.textContent =
        "Context is prepared, but framework metadata is incomplete; resolve the framework scan before generating.";
    } else if (!sharingEnabled) {
      generationContextStatus.textContent =
        "Context is prepared locally. Enable framework-excerpt sharing here to include it in the model request.";
    } else {
      generationContextStatus.textContent =
        "Context prepared locally. No model request has been sent; inspect the evidence before continuing.";
    }
  }

  function renderPreparedGenerationContext(context) {
    preparedGenerationContext = context;
    document.getElementById("generationContextStory").textContent =
      `${context.story.id} · ${context.story.title}\n${context.story.description || ""}`;
    const criteria = document.getElementById("generationContextCriteria");
    criteria.replaceChildren();
    for (const item of context.acceptanceCriteria) {
      const row = document.createElement("li");
      row.textContent = `${item.id}: ${item.text}`;
      criteria.append(row);
    }
    document.getElementById("generationContextApplication").textContent =
      JSON.stringify(context.applicationContext, null, 2);
    const framework = context.framework;
    document.getElementById("generationContextFrameworkSummary").textContent =
      `${framework.type || "Framework"} · ${framework.fileCount} files · ${framework.featureCount} feature files · ` +
      `${framework.scenarioCount} scenarios · ${framework.hookCount} hooks · metadata ${framework.metadataFingerprint}`;
    const destinations = document.getElementById("generationContextDestinations");
    destinations.replaceChildren();
    for (const folder of context.destinationDirectories) {
      const row = document.createElement("li");
      row.textContent = folder;
      destinations.append(row);
    }
    const evidence = document.getElementById("generationContextEvidence");
    evidence.replaceChildren();
    for (const item of context.evidence) {
      const row = document.createElement("li");
      row.textContent = `${item.kind} · ${item.label} · ${item.source}`;
      evidence.append(row);
    }
    if (!context.evidence.length) {
      const row = document.createElement("li");
      row.textContent = "No matching framework snippets were retrieved.";
      evidence.append(row);
    }
    document.getElementById("generationContextExcerpts").textContent = context.frameworkContext;
    generationContextFrameworkSharing.checked = includeFrameworkContext.checked;
    updateGenerationContextAvailability();
  }

  async function generateStoryArtifacts() {
    try {
      const path = validateFramework();
      if (!currentStory) throw new Error("Select a Jira story before preparing generation context.");
      preparedGenerationContext = null;
      generationContextDialog.showModal();
      generationContextStatus.textContent = "Preparing Jira, application, Graph RAG, and framework context locally. No model request has been sent.";
      generateWithPreparedContextButton.disabled = true;
      setBusy(generateProposalsButton, true, "Preparing context…");
      const context = await request("/api/generate/context", {
        method: "POST",
        body: JSON.stringify({
          story_id: currentStory.id,
          framework_path: path,
        }),
      });
      renderPreparedGenerationContext(context);
    } catch (error) {
      generationContextStatus.textContent = error.message;
      generationStatus.textContent = error.message;
      showToast(error.message);
    } finally {
      setBusy(generateProposalsButton, false);
      generateProposalsButton.disabled = analyzedStoryId !== currentStory?.id || !frameworkEvidenceComplete;
    }
  }

  function renderGenerationBlueprint(result, contextId) {
    const artifact = result.artifacts?.[0];
    if (!artifact || !result.blueprintId) {
      throw new Error("The blueprint response omitted its target file or approval token.");
    }
    pendingBlueprintContextId = contextId;
    pendingBlueprintId = result.blueprintId;
    document.getElementById("generationBlueprintStatus").textContent =
      "Review the feature path, create/update operation, and scenario changes before implementation code is generated.";
    document.getElementById("generationBlueprintTarget").textContent =
      `${artifact.path} — ${artifact.operation === "replace" ? "update existing file" : "create new file"}`;
    document.getElementById("generationBlueprintAnalysis").textContent = result.analysis || "";
    document.getElementById("generationBlueprintDiff").textContent = artifact.diff || "(No textual changes.)";
    document.getElementById("generationBlueprintContent").textContent = artifact.content || "";
    const plan = result.implementationPlan || {};
    const artifactBlueprints = document.getElementById("generationArtifactBlueprints");
    artifactBlueprints.replaceChildren();
    const plannedArtifacts = plan.artifactBlueprints || [];
    if (plannedArtifacts.length === 0) {
      const empty = document.createElement("li");
      empty.textContent = "No new step definitions or page-object changes are planned.";
      artifactBlueprints.append(empty);
    } else {
      plannedArtifacts.forEach((blueprint) => {
        const item = document.createElement("li");
        const heading = document.createElement("strong");
        heading.textContent =
          `${blueprint.path} — ${blueprint.operation === "update" ? "update existing file" : "create new file"}`;
        item.append(heading);

        const purpose = document.createElement("p");
        purpose.textContent = blueprint.purpose;
        item.append(purpose);

        const changes = [
          ...(blueprint.planned_steps || []).map((step) => `Step: ${step}`),
          ...(blueprint.planned_methods || []).map((method) => `Method: ${method}`),
        ];
        const changeSummary = document.createElement("p");
        changeSummary.textContent = `Planned changes: ${changes.join("; ") || "None specified"}`;
        item.append(changeSummary);

        const evidence = document.createElement("p");
        evidence.textContent = `Evidence: ${(blueprint.evidence_paths || []).join(", ") || "None"}`;
        item.append(evidence);
        artifactBlueprints.append(item);
      });
    }
    document.getElementById("generationBlueprintPlan").textContent = JSON.stringify({
      reusableSteps: plan.reusableSteps || [],
      unmatchedStepsToImplement: plan.missingSteps || [],
      plannedArtifactCount: plannedArtifacts.length,
      existingStepFileCandidates: plan.existingStepFileCandidates || [],
      linkedPageObjectCandidates: plan.linkedPageObjectCandidates || [],
      existingPageObjectCandidates: plan.existingPageObjectCandidates || [],
      note: plan.note || "",
    }, null, 2);
    generationBlueprintDialog.showModal();
  }

  async function startGenerationJob(contextId, blueprintId = null) {
    if (!preparedGenerationContext || preparedGenerationContext.contextId !== contextId) {
      generationStatus.textContent = "The prepared context is no longer available. Prepare it again.";
      return;
    }
    if (!includeFrameworkContext.checked) {
      generationContextStatus.textContent = "Enable framework-context sharing before sending source excerpts.";
      return;
    }
    const phase = blueprintId ? "implementation" : "blueprint";
    setBusy(
      generateProposalsButton,
      true,
      phase === "blueprint" ? "Preparing blueprint…" : "Generating code…",
    );
    if (generationContextDialog.open) generationContextDialog.close();
    if (generationBlueprintDialog.open) generationBlueprintDialog.close();
    generationStatus.textContent =
      phase === "blueprint"
        ? "Preparing the feature blueprint. No implementation code is generated in this phase."
        : "Generating and evaluating implementation proposals; OASIS may perform up to two self-correction attempts.";
    generationConsoleSection.hidden = false;
    generationConsole.textContent = "";
    let latestProgress = {
      percentage: 0,
      stage: "queued",
      message: "Waiting for the generation service to accept the job.",
    };
    renderGenerationProgress(latestProgress, "running");
    try {
      const job = await request("/api/generate/jobs", {
        method: "POST",
        body: JSON.stringify({
          story_id: currentStory.id,
          framework_path: validateFramework(),
          context_id: contextId,
          phase,
          ...(blueprintId ? { blueprint_id: blueprintId } : {}),
          ...(generateModel.value ? { model_profile: generateModel.value } : {}),
          ...(frameworkGuidance.value.trim()
            ? { framework_guidance: frameworkGuidance.value.trim() }
            : {}),
          include_framework_context: includeFrameworkContext.checked,
          allow_cloud_sharing: selectedModelIsExternal(generateModel),
        }),
      });
      generationJobId = job.jobId;
      const deadline = Date.now() + 1_900_000;
      let result;
      let lastSequence = 0;
      while (Date.now() < deadline) {
        const state = await request(`/api/generate/jobs/${encodeURIComponent(generationJobId)}`);
        latestProgress = state.progress || latestProgress;
        renderGenerationProgress(latestProgress, state.status);
        for (const event of state.events) {
          if (event.sequence <= lastSequence) continue;
          generationConsole.textContent += `${new Date(event.timestamp).toLocaleTimeString()}  ${event.message}\n`;
          lastSequence = event.sequence;
        }
        generationConsole.scrollTop = generationConsole.scrollHeight;
        if (state.status === "completed") {
          result = state.result;
          break;
        }
        if (state.status === "failed") {
          const failure = state.error || "Generation failed without an error message.";
          throw new Error(
            state.feedbackError ? `${failure} ${state.feedbackError}` : failure,
          );
        }
        await new Promise((resolve) => setTimeout(resolve, 450));
      }
      if (!result) throw new Error("Generation exceeded its configured deadline. No files were staged.");
      const inventory = result.frameworkAnalysis;
      const inventorySummary = inventory
        ? `Framework scan: ${inventory.fileCount} files, ${inventory.classCount} classes, ${inventory.methodCount} methods, ${inventory.stepDefinitionCount} step definitions, ${inventory.featureCoverage.length} feature steps matched, ${inventory.callHierarchy.length} verified call links. `
        : "";
      const metadataSummary = generationMetadataSummary(inventory);
      if (phase === "blueprint") {
        if (result.question) {
          generationStatus.textContent = `${inventorySummary}${metadataSummary} Blueprint paused for clarification: ${result.question}`;
          return;
        }
        renderGenerationBlueprint(result, contextId);
        generationStatus.textContent =
          `${inventorySummary}${metadataSummary} Feature blueprint ready; implementation has not started.`;
        return;
      }
      if (result.question) {
        generationStatus.textContent = `${inventorySummary}${metadataSummary} Generation paused for clarification: ${result.question}`;
        return;
      }
      if (!result.artifacts?.length) {
        generationStatus.textContent = `${inventorySummary}${metadataSummary} No artifact changes were justified by the retrieved evidence. No framework files were changed.`;
        return;
      }
      renderGenerationReview(result);
      const learnedExamples = result.feedbackMemory?.examples || 0;
      const learningSummary = learnedExamples
        ? ` Added ${learnedExamples} exact-pass, QA-approved local example${learnedExamples === 1 ? "" : "s"} as reference patterns.`
        : result.feedbackMemory?.status === "unavailable"
          ? ` ${result.feedbackMemory.warning || "Local experience retrieval was unavailable."}`
          : "";
      generationStatus.textContent = `${inventorySummary}${metadataSummary} Quality gates passed. ${result.artifacts.length} artifact${result.artifacts.length === 1 ? "" : "s"} ready for sequential review.${learningSummary}`;
    } catch (error) {
      renderGenerationProgress(latestProgress, "failed");
      generationStatus.textContent = error.message;
      generationConsole.textContent += `Stopped: ${error.message}\n`;
      showToast(error.message);
    } finally {
      generationJobId = null;
      setBusy(generateProposalsButton, false);
      generateProposalsButton.disabled = analyzedStoryId !== currentStory?.id || !frameworkEvidenceComplete;
    }
  }

  function closeGenerationContext() {
    if (generationContextDialog.open) generationContextDialog.close();
    preparedGenerationContext = null;
  }

  async function loadModelRoutes() {
    const status = document.getElementById("modelRoutingStatus");
    const routeContainer = document.getElementById("modelRoutes");
    try {
      const summary = await request("/api/models");
      const activeProfiles = summary.profiles.length;
      status.textContent = activeProfiles
        ? `${activeProfiles} PROFILE${activeProfiles === 1 ? "" : "S"} CONFIGURED`
        : "OFFLINE TEMPLATE MODE";
      status.classList.toggle("configured", activeProfiles > 0);
      routeContainer.replaceChildren();

      for (const capability of ["story_analysis", "code_generation", "code_update"]) {
        const candidates = summary.routes[capability] || [];
        const chip = document.createElement("span");
        chip.className = `route-chip${candidates.length ? "" : " template"}`;
        chip.title = candidates.length
          ? candidates.map((candidate) => `${candidate.profile}: ${candidate.model}`).join(" · ")
          : "No model configured. The offline pytest template will be used.";
        const label = capability === "story_analysis"
          ? "ANALYZE"
          : capability === "code_generation" ? "GENERATE" : "UPDATE";
        chip.textContent = candidates.length
          ? `${label} · ${candidates[0].profile}${candidates.length > 1 ? ` +${candidates.length - 1} OPTIONS` : ""}`
          : `${label} · TEMPLATE`;
        routeContainer.append(chip);
      }
      populateModelSelect(analysisModel, summary, "story_analysis");
      populateModelSelect(generateModel, summary, "code_generation");
      populateModelSelect(updateModel, summary, "code_update");
      populateModelSelect(failureModel, summary, "code_update", "failure_investigation");
    } catch (error) {
      status.textContent = "ROUTING UNAVAILABLE";
      routeContainer.replaceChildren();
      const chip = document.createElement("span");
      chip.className = "route-chip template";
      chip.textContent = error.message;
      routeContainer.append(chip);
    }
  }

  function renderKnowledgeStatus(summary) {
    const status = document.getElementById("knowledgeStatus");
    const details = document.getElementById("knowledgeDetails");
    const vector = summary.vectorSearch || {};
    status.textContent = !summary.frameworkExists
      ? "FRAMEWORK NOT FOUND"
      : summary.indexed
      ? vector.status === "ready"
        ? "HYBRID INDEXED LOCALLY"
        : "INDEXED LOCALLY · VECTOR FALLBACK"
      : "NOT INDEXED";
    status.classList.toggle("configured", summary.indexed && summary.frameworkExists);
    details.textContent = !summary.frameworkExists
      ? `Framework directory not found: ${summary.frameworkPath}`
      : summary.indexed
      ? `${summary.filesIndexed} files · ${summary.nodes} graph nodes · ${summary.relationships} relationships. ` +
        (vector.status === "ready"
          ? `Local ${vector.modelId} embeddings active (${vector.embeddingCount} vectors, ${vector.dimensions} dimensions).`
          : `Semantic retrieval ${vector.status || "unavailable"}; using keyword and graph retrieval. ${vector.detail || ""}`)
      : `Ready to index ${summary.frameworkPath}. Source remains local until you opt in to sharing excerpts.`;
    if (!frameworkPath.value.trim()) {
      frameworkPath.value = summary.frameworkPath;
    }
    document.getElementById("runFrameworkPathSummary").textContent =
      summary.frameworkExists
        ? summary.frameworkPath
        : "No existing framework is selected.";
    document.getElementById("storyTellerFrameworkPath").textContent =
      summary.frameworkExists
        ? summary.frameworkPath
        : "No existing framework is selected.";
  }

  function renderFlywheelStatus(summary) {
    const readiness = document.getElementById("flywheelReadiness");
    const details = document.getElementById("flywheelDetails");
    if (!summary) {
      readiness.textContent = "STATUS UNAVAILABLE";
      details.textContent = "The local feedback ledger could not be read.";
      return;
    }
    const cases = summary.cases;
    const artifacts = summary.artifacts;
    const runs = summary.runs;
    readiness.textContent = summary.mlRouting?.status === "ready"
      ? "CALIBRATED LEARNED ROUTE AVAILABLE"
      : `LOCAL EXPERIENCE MEMORY · ${summary.embeddedVerifiedExamples || 0} EMBEDDED EXAMPLES`;
    details.textContent =
      `${cases.total} cases · ${artifacts.approved} approved · ${artifacts.skipped} skipped · ` +
      `${runs.linked} exact-artifact runs linked (${runs.passed} passed, ${runs.failed} failed). ` +
      `${summary.verifiedPositiveArtifacts} exact passing artifacts; ` +
      `${summary.embeddedVerifiedExamples || 0} have locally stored story embeddings. ` +
      `Learned-generator routing: ${summary.mlRouting?.reason || "disabled pending held-out calibration."}`;
  }

  async function loadKnowledgeStatus() {
    try {
      const path = frameworkPath.value.trim();
      const query = path ? `?framework_path=${encodeURIComponent(path)}` : "";
      const summary = await request(`/api/knowledge/status${query}`);
      renderKnowledgeStatus(summary);
      const feedback = await request(`/api/flywheel/status${query}`);
      renderFlywheelStatus(feedback);
      await loadFrameworkFeatures(summary.frameworkPath);
    } catch (error) {
      const status = document.getElementById("knowledgeStatus");
      status.textContent = "INDEX STATUS UNAVAILABLE";
      document.getElementById("knowledgeDetails").textContent = error.message;
      renderFlywheelStatus(null);
    }
  }

  async function loadFrameworkFeatures(path) {
    latestRunRequestId += 1;
    lastRunFrameworkPath = path;
    lastRunFeature = "";
    repairResult = null;
    repairConversation = "";
    clearExecutionReport("Loading the latest test run…");
    investigateFailureButton.textContent = "Investigate failure";
    setActivity("success", "READY");
    if (repairDialog.open) repairDialog.close();
    featureSelect.replaceChildren();
    const loading = document.createElement("option");
    loading.value = "";
    loading.textContent = "Loading framework features…";
    featureSelect.append(loading);
    featureSelect.disabled = true;
    try {
      const data = await request(`/api/frameworks/features?framework_path=${encodeURIComponent(path)}`);
      const previousUpdateFeature = updateFeatureSelect.value;
      const allFeatures = document.createElement("option");
      allFeatures.value = "";
      allFeatures.textContent = "All features (run full suite)";
      featureSelect.replaceChildren(allFeatures);
      for (const feature of data.features) {
        const option = document.createElement("option");
        option.value = feature;
        option.textContent = feature;
        featureSelect.append(option);
      }
      updateFeatureSelect.replaceChildren();
      const chooseFeature = document.createElement("option");
      chooseFeature.value = "";
      chooseFeature.textContent = "Choose an existing feature…";
      updateFeatureSelect.append(chooseFeature);
      for (const feature of data.features) {
        const option = document.createElement("option");
        option.value = feature;
        option.textContent = feature;
        updateFeatureSelect.append(option);
      }
      updateFeatureSelect.disabled = data.features.length === 0;
      if (data.features.includes(previousUpdateFeature)) {
        updateFeatureSelect.value = previousUpdateFeature;
      }
      featureSelect.disabled = data.features.length === 0;
      tagExpression.disabled = !data.supportsTags;
      document.getElementById("tagHint").textContent = data.supportsTags
        ? "Cucumber tag expressions filter scenarios without changing the selected feature. Example: @smoke and not @slow."
        : "Tag filtering is disabled because this framework is not detected as Playwright/Cucumber.";
      const savedFeature = localStorage.getItem(`oasis.featurePath:${path.toLowerCase()}`);
      if (savedFeature && data.features.includes(savedFeature)) {
        featureSelect.value = savedFeature;
      } else {
        featureSelect.value = "";
      }
      document.getElementById("featureHint").textContent = data.features.length
        ? `${data.features.length} feature file${data.features.length === 1 ? "" : "s"} found. Choose one to run only that file, or run the full suite.`
        : "No .feature files found in this framework. The runner will execute the full suite.";
      if (data.runner && !runCommandEdited) {
        executable.value = data.runner.executable;
        argumentsInput.value = data.runner.args.join("\n");
      }
      await loadLatestRunReport(path);
    } catch (error) {
      featureSelect.replaceChildren();
      const unavailable = document.createElement("option");
      unavailable.value = "";
      unavailable.textContent = "Features unavailable";
      featureSelect.append(unavailable);
      featureSelect.disabled = true;
      updateFeatureSelect.replaceChildren();
      const updateUnavailable = document.createElement("option");
      updateUnavailable.value = "";
      updateUnavailable.textContent = "Features unavailable";
      updateFeatureSelect.append(updateUnavailable);
      updateFeatureSelect.disabled = true;
      updateArtifactButton.disabled = true;
      tagExpression.disabled = true;
      document.getElementById("tagHint").textContent = error.message;
      document.getElementById("featureHint").textContent = error.message;
    }
  }

  async function loadLatestRunReport(path, showConsole = runConsoleVisible) {
    const requestId = ++latestRunRequestId;
    lastRunFrameworkPath = path;
    try {
      const { report } = await request(
        `/api/run/latest?framework_path=${encodeURIComponent(path)}`,
        { cache: "no-store" },
      );
      if (requestId !== latestRunRequestId) return;
      setRunReportRefreshStatus("Checked");
      if (!report) {
        lastRunFeature = "";
        repairResult = null;
        repairConversation = "";
        runConsoleVisible = false;
        clearExecutionReport("No completed test runs are available for this framework.");
        setActivity("success", "READY");
        return;
      }
      lastRunFeature = report.featurePath || featureSelect.value;
      displayResult(report, report.passed ? "success" : "failure", false, showConsole);
    } catch (error) {
      if (requestId !== latestRunRequestId) return;
      runReportRefreshStatus.textContent = "Refresh failed";
      showToast(`Could not load the latest run report: ${error.message}`);
    }
  }

  async function loadFrameworkBrowser(path) {
    const query = path ? `?path=${encodeURIComponent(path)}` : "";
    const data = await request(`/api/frameworks/browse${query}`);
    frameworkBrowserState = data;
    document.getElementById("frameworkBrowserPath").textContent =
      `${data.currentPath}${data.isFramework ? " · framework detected" : ""}`;
    frameworkBrowseUp.disabled = !data.parentPath;
    frameworkDirectoryList.replaceChildren();
    if (!data.directories.length) {
      const empty = document.createElement("p");
      empty.className = "browser-empty";
      empty.textContent = "No folders in this location.";
      frameworkDirectoryList.append(empty);
      return;
    }
    for (const directory of data.directories) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "directory-option";
      button.title = directory.path;
      const icon = document.createElement("span");
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = "▸";
      const name = document.createElement("span");
      name.textContent = directory.name;
      button.append(icon, name);
      button.addEventListener("click", async () => {
        try {
          await loadFrameworkBrowser(directory.path);
        } catch (error) {
          showToast(error.message);
        }
      });
      frameworkDirectoryList.append(button);
    }
  }

  async function openFrameworkBrowser() {
    try {
      await loadFrameworkBrowser(frameworkPath.value.trim());
      frameworkBrowser.showModal();
    } catch (error) {
      showToast(error.message);
    }
  }
  browseFrameworkButton.addEventListener("click", openFrameworkBrowser);
  document.getElementById("browseFrameworkFromRun").addEventListener("click", openFrameworkBrowser);
  document.getElementById("browseFrameworkFromStoryTeller").addEventListener("click", openFrameworkBrowser);
  frameworkBrowseUp.addEventListener("click", async () => {
    if (!frameworkBrowserState?.parentPath) return;
    try {
      await loadFrameworkBrowser(frameworkBrowserState.parentPath);
    } catch (error) {
      showToast(error.message);
    }
  });
  document.getElementById("selectFrameworkFolder").addEventListener("click", () => {
    if (!frameworkBrowserState) return;
    frameworkPath.value = frameworkBrowserState.currentPath;
    frameworkPath.dispatchEvent(new Event("change", { bubbles: true }));
    frameworkBrowser.close();
  });
  document.getElementById("closeFrameworkBrowser").addEventListener("click", () => {
    frameworkBrowser.close();
  });
  document.getElementById("cancelFrameworkBrowser").addEventListener("click", () => {
    frameworkBrowser.close();
  });
  featureSelect.addEventListener("change", () => {
    const framework = frameworkPath.value.trim().toLowerCase();
    if (framework) {
      localStorage.setItem(`oasis.featurePath:${framework}`, featureSelect.value);
    }
  });
  updateStorySelect.addEventListener("change", () => {
    updateArtifactButton.disabled = !updateStorySelect.value || !updateFeatureSelect.value;
  });
  updateFeatureSelect.addEventListener("change", () => {
    updateArtifactButton.disabled = !updateStorySelect.value || !updateFeatureSelect.value;
  });
  tagExpression.value = localStorage.getItem("oasis.tagExpression") || "";
  tagExpression.addEventListener("change", () => {
    localStorage.setItem("oasis.tagExpression", tagExpression.value.trim());
  });
  analysisModel.addEventListener("change", () => {
    localStorage.setItem("oasis.model.story_analysis", analysisModel.value);
  });
  function populateModelSelect(select, summary, capability, preferenceKey = capability) {
    const available = summary.profiles.filter((profile) => profile.capabilities.includes(capability));
    const storageKey = `oasis.model.${preferenceKey}`;
    const saved = localStorage.getItem(storageKey);
    select.replaceChildren();
    if (!available.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "Offline template";
      select.append(option);
      return;
    }

    for (const profile of available) {
      const option = document.createElement("option");
      option.value = profile.name;
      option.textContent = `${profile.name} · ${profile.model}`;
      option.title = `${profile.model} · priority ${profile.priority}`;
      option.dataset.model = profile.model;
      option.dataset.local = String(profile.model.toLowerCase().startsWith("ollama"));
      select.append(option);
    }
    const preferred = available.find((profile) => profile.name === saved)
      || available.find((profile) => profile.default)
      || available[0];
    select.value = preferred.name;
    localStorage.setItem(storageKey, preferred.name);
  }

  function selectedModelIsExternal(select) {
    const option = select.selectedOptions[0];
    return Boolean(option && option.dataset.local !== "true");
  }

  function setBusy(button, busy, label) {
    button.disabled = busy;
    if (busy) {
      button.dataset.originalText = button.textContent;
      button.textContent = label;
    } else if (button.dataset.originalText) {
      button.textContent = button.dataset.originalText;
      delete button.dataset.originalText;
    }
  }

  function validateFramework() {
    const path = frameworkPath.value.trim();
    if (!path) {
      frameworkPath.focus();
      throw new Error("Enter the existing test framework directory first.");
    }
    localStorage.setItem("oasis.frameworkPath", path);
    return path;
  }

  async function runAction(button, label, action) {
    setBusy(button, true, label);
    setActivity("running", "WORKING");
    try {
      const result = await action();
      const failedRun = Object.hasOwn(result, "passed") && !result.passed;
      displayResult(result, failedRun ? "failure" : "success");
      if (failedRun) showToast("The test command failed. Review its output and report below.");
    } catch (error) {
      displayResult({ error: error.message }, "failure");
      if (button === runButton) runReportRefreshStatus.textContent = "Run failed";
      showToast(error.message);
    } finally {
      setBusy(button, false);
      generateProposalsButton.disabled = !currentStory
        || analyzedStoryId !== currentStory.id
        || !frameworkEvidenceComplete;
    }
  }

  function renderRepairResult(result) {
    repairResult = result;
    repairDiagnosis.textContent = result.diagnosis || "No diagnosis was returned.";
    repairPlan.replaceChildren();
    for (const item of result.fixPlan || []) {
      const step = document.createElement("li");
      step.textContent = item;
      repairPlan.append(step);
    }
    repairPlanSection.hidden = !result.fixPlan?.length;
    repairQuestionSection.hidden = !result.question;
    repairQuestion.textContent = result.question || "";
    repairDiffs.replaceChildren();
    for (const change of result.changes || []) {
      const fileReview = document.createElement("article");
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      const diff = document.createElement("pre");
      const approveFileButton = document.createElement("button");
      fileReview.className = "repair-file-review";
      summary.textContent = change.path;
      diff.className = "repair-diff";
      diff.textContent = change.diff;
      details.append(summary, diff);
      approveFileButton.type = "button";
      approveFileButton.className = "button button-secondary";
      approveFileButton.textContent = change.status === "approved"
        ? "Approved"
        : change.status === "rejected"
          ? "Rejected"
          : "Approve this file";
      approveFileButton.setAttribute(
        "aria-label",
        change.status === "pending" ? `Approve ${change.path}` : `${change.path} ${change.status}`,
      );
      approveFileButton.dataset.repairFileApproval = "true";
      approveFileButton.disabled = change.status !== "pending" || !result.proposalId;
      approveFileButton.addEventListener("click", () => approveRepairFile(change, approveFileButton));
      fileReview.append(details, approveFileButton);
      repairDiffs.append(fileReview);
    }
    repairDiffSection.hidden = !result.changes?.length;
    continueRepairButton.hidden = !result.question;
    startInvestigationButton.hidden = true;
    rejectFixButton.hidden = !result.proposalId;
    investigateFailureButton.textContent = result.proposalId
      ? "Review proposed fix"
      : result.question
        ? "Review investigation"
        : "Investigate again";
    if (result.question) {
      repairStatus.textContent = "Answer the question and continue. No framework files have been changed.";
    } else if (result.proposalId) {
      repairStatus.textContent = "Review each diff. Nothing has changed; each file requires separate approval.";
    } else {
      repairStatus.textContent = "No safe code change was proposed. No framework files have been changed.";
    }
  }

  async function approveRepairFile(change, button) {
    if (!repairResult?.proposalId || change.status !== "pending" || repairApprovalInProgress) return;
    repairApprovalInProgress = true;
    for (const approvalButton of repairDiffs.querySelectorAll("[data-repair-file-approval]")) {
      approvalButton.disabled = true;
    }
    setBusy(button, true, "Applying…");
    repairStatus.textContent = `Verifying ${change.path} has not changed, then applying only this approved file…`;
    try {
      const result = await request("/api/run/approve-fix", {
        method: "POST",
        body: JSON.stringify({
          proposal_id: repairResult.proposalId,
          file_id: change.fileId,
        }),
      });
      change.status = "approved";
      if (result.readyForRerun) repairResult.proposalId = null;
      renderRepairResult(repairResult);
      repairStatus.textContent = result.readyForRerun
        ? `Approved ${change.path}. All proposed files were approved individually; ready for the next run.`
        : `Approved ${change.path}. ${result.remaining} file(s) remain pending; each needs separate approval.`;
      if (result.readyForRerun) {
        failureActions.hidden = true;
        showToast("All proposed files were individually approved. Run the selected feature again when ready.");
      } else {
        showToast(`${change.path} approved. Other files remain unchanged until separately approved.`);
      }
    } catch (error) {
      renderRepairResult(repairResult);
      repairStatus.textContent = error.message;
      showToast(error.message);
    } finally {
      repairApprovalInProgress = false;
      setBusy(button, false);
    }
  }

  async function submitFailureInvestigation(answer = "") {
    const activeButton = answer ? continueRepairButton : startInvestigationButton;
    if (!lastRunReport?.reportPath) {
      showToast("Run a test and select a failed report before investigating.");
      return;
    }
    if (!failureModel.value) {
      repairStatus.textContent = "Configure a model with the code-update capability before investigating.";
      return;
    }
    const hostedInvestigation = selectedModelIsExternal(failureModel);
    if (hostedInvestigation && !allowHostedFailureInvestigation.checked) {
      repairStatus.textContent =
        "Check the per-request consent box before sending this investigation to the selected hosted model.";
      allowHostedFailureInvestigation.focus();
      return;
    }
    setBusy(activeButton, true, answer ? "Continuing…" : "Investigating…");
    repairStatus.textContent = "Reviewing the run report and framework evidence…";
    try {
      let nextConversation = repairConversation;
      if (answer && repairResult?.question) {
        nextConversation = [
          nextConversation,
          `OASIS question: ${repairResult.question}`,
          `User answer: ${answer}`,
        ].filter(Boolean).join("\n");
      }
      const result = await request("/api/run/investigate", {
        method: "POST",
        body: JSON.stringify({
          framework_path: validateFramework(),
          report_path: lastRunReport.reportPath,
          ...(lastRunFeature ? { feature_path: lastRunFeature } : {}),
          model_profile: failureModel.value,
          include_framework_context: includeFrameworkContext.checked,
          allow_cloud_sharing: hostedInvestigation && allowHostedFailureInvestigation.checked,
          ...(nextConversation ? { user_context: nextConversation } : {}),
        }),
      });
      repairConversation = nextConversation;
      if (answer) repairAnswer.value = "";
      renderRepairResult(result);
    } catch (error) {
      repairStatus.textContent = error.message;
      showToast(error.message);
    } finally {
      allowHostedFailureInvestigation.checked = false;
      setBusy(activeButton, false);
    }
  }

  investigateFailureButton.addEventListener("click", () => {
    repairDialog.showModal();
    if (repairResult?.proposalId || repairResult?.question) return;
    repairConversation = "";
    repairResult = null;
    repairDiagnosis.textContent = "";
    repairPlan.replaceChildren();
    repairPlanSection.hidden = true;
    repairQuestionSection.hidden = true;
    repairDiffs.replaceChildren();
    repairDiffSection.hidden = true;
    continueRepairButton.hidden = true;
    rejectFixButton.hidden = true;
    startInvestigationButton.hidden = false;
    repairStatus.textContent = "Review the selected model and sharing choices, then start the investigation.";
  });
  startInvestigationButton.addEventListener("click", () => submitFailureInvestigation());
  closeRepairDialogButton.addEventListener("click", () => repairDialog.close());
  continueRepairButton.addEventListener("click", () => {
    const answer = repairAnswer.value.trim();
    if (!answer) {
      repairAnswer.focus();
      return;
    }
    submitFailureInvestigation(answer);
  });
  rejectFixButton.addEventListener("click", async () => {
    if (!repairResult?.proposalId) return;
    setBusy(rejectFixButton, true, "Rejecting…");
    try {
      const result = await request("/api/run/reject-fix", {
        method: "POST",
        body: JSON.stringify({ proposal_id: repairResult.proposalId }),
      });
      const approvedPaths = repairResult.changes
        .filter((change) => change.status === "approved")
        .map((change) => change.path);
      repairResult.proposalId = null;
      for (const change of repairResult.changes) {
        if (change.status === "pending") change.status = "rejected";
      }
      renderRepairResult(repairResult);
      repairStatus.textContent = approvedPaths.length
        ? `Remaining proposals rejected. Previously approved files remain changed: ${approvedPaths.join(", ")}.`
        : `Proposal rejected. No files were written; discarded: ${result.discarded.join(", ")}.`;
      repairConversation = "";
      investigateFailureButton.textContent = "Investigate failure again";
    } catch (error) {
      repairStatus.textContent = error.message;
      showToast(error.message);
    } finally {
      setBusy(rejectFixButton, false);
    }
  });

  fetchAnalyzeJiraButton.addEventListener("click", fetchAndAnalyzeJira);
  jiraStoryId.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      fetchAndAnalyzeJira();
    }
  });
  generateProposalsButton.addEventListener("click", generateStoryArtifacts);
  generateWithPreparedContextButton.addEventListener("click", () => {
    if (preparedGenerationContext) {
      startGenerationJob(preparedGenerationContext.contextId);
    }
  });
  approveGenerationBlueprintButton.addEventListener("click", () => {
    if (pendingBlueprintContextId && pendingBlueprintId) {
      startGenerationJob(pendingBlueprintContextId, pendingBlueprintId);
    }
  });
  rejectGenerationBlueprintButton.addEventListener("click", () => {
    pendingBlueprintContextId = null;
    pendingBlueprintId = null;
    generationBlueprintDialog.close();
    generationStatus.textContent =
      "Feature blueprint rejected. No implementation code was generated and no framework files were changed.";
  });
  document.getElementById("closeGenerationBlueprint").addEventListener("click", () => {
    pendingBlueprintContextId = null;
    pendingBlueprintId = null;
    generationBlueprintDialog.close();
  });
  generationBlueprintDialog.addEventListener("close", () => {
    pendingBlueprintContextId = null;
    pendingBlueprintId = null;
  });
  document.getElementById("closeGenerationContext").addEventListener("click", closeGenerationContext);
  document.getElementById("cancelGenerationContext").addEventListener("click", closeGenerationContext);
  generationContextDialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeGenerationContext();
  });
  document.getElementById("closeArtifactReview").addEventListener("click", closeGenerationReview);
  document.getElementById("cancelArtifactReview").addEventListener("click", closeGenerationReview);
  artifactReviewDialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeGenerationReview();
  });

  indexFrameworkButton.addEventListener("click", () => {
    runAction(indexFrameworkButton, "Indexing…", async () => {
      const summary = await request("/api/knowledge/index", {
        method: "POST",
        body: JSON.stringify({ framework_path: validateFramework() }),
      });
      renderKnowledgeStatus(summary);
      return summary;
    });
  });

  generateModel.addEventListener("change", () => {
    localStorage.setItem("oasis.model.code_generation", generateModel.value);
  });
  updateModel.addEventListener("change", () => {
    localStorage.setItem("oasis.model.code_update", updateModel.value);
  });
  failureModel.addEventListener("change", () => {
    localStorage.setItem("oasis.model.failure_investigation", failureModel.value);
    allowHostedFailureInvestigation.checked = false;
  });

  runButton.addEventListener("click", async () => {
    lastRunFeature = featureSelect.value;
    latestRunRequestId += 1;
    lastRunFrameworkPath = frameworkPath.value.trim();
    runConsoleVisible = false;
    clearExecutionReport("Test run in progress. Final output will appear when the process completes.");
    setActivity("running", "RUNNING");
    runReportRefreshStatus.textContent = "Run in progress";
    testRunInProgress = true;
    refreshRunReportButton.disabled = true;
    repairResult = null;
    repairConversation = "";
    allowHostedFailureInvestigation.checked = false;
    investigateFailureButton.textContent = "Investigate failure";
    if (repairDialog.open) repairDialog.close();
    try {
      await runAction(runButton, "Running…", async () => {
        const command = executable.value.trim();
        if (!command) {
          executable.focus();
          throw new Error("Enter the test runner executable.");
        }
        const args = argumentsInput.value.split(/\r?\n/).map((arg) => arg.trim()).filter(Boolean);
        const report = await request("/api/run", {
          method: "POST",
          body: JSON.stringify({
            framework_path: validateFramework(),
            executable: command,
            args,
            ...(featureSelect.value ? { feature_path: featureSelect.value } : {}),
            ...(tagExpression.value.trim() ? { tags: tagExpression.value.trim() } : {}),
          }),
        });
        setRunReportRefreshStatus("Updated");
        return report;
      });
    } finally {
      testRunInProgress = false;
      refreshRunReportButton.disabled = false;
    }
  });

  refreshRunReportButton.addEventListener("click", async () => {
    if (testRunInProgress) return;
    const path = frameworkPath.value.trim();
    if (!path) {
      showToast("Select a framework before refreshing its latest run.");
      return;
    }
    setBusy(refreshRunReportButton, true, "Refreshing…");
    try {
      await loadLatestRunReport(path, true);
    } finally {
      setBusy(refreshRunReportButton, false);
    }
  });

  statusFilter.addEventListener("change", renderStories);
  document.getElementById("refreshStories").addEventListener("click", loadStories);

  async function loadApplicationNotes() {
    try {
      const notes = await request("/api/knowledge/application-notes");
      applicationNotesList.replaceChildren();
      if (!notes.length) {
        const empty = document.createElement("p");
        empty.className = "field-hint";
        empty.textContent = "No application details have been added yet.";
        applicationNotesList.append(empty);
        return;
      }
      for (const note of notes) {
        const card = document.createElement("article");
        card.className = "application-note";
        const heading = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = note.title;
        const provenance = document.createElement("span");
        provenance.textContent = note.provenance;
        heading.append(title, provenance);
        const content = document.createElement("p");
        content.textContent = note.content;
        card.append(heading, content);
        applicationNotesList.append(card);
      }
    } catch (error) {
      applicationNotesList.textContent = `Unable to load application notes: ${error.message}`;
    }
  }

  document.getElementById("storyTellerForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("saveApplicationNote");
    const status = document.getElementById("storyTellerStatus");
    setBusy(button, true, "Saving…");
    status.textContent = "Saving user-provided application details to the local knowledge base…";
    try {
      const note = await request("/api/knowledge/application-notes", {
        method: "POST",
        body: JSON.stringify({
          title: document.getElementById("applicationNoteTitle").value,
          content: document.getElementById("applicationNoteContent").value,
        }),
      });
      status.textContent = `Saved "${note.title}" as user-provided application knowledge.`;
      event.target.reset();
      await loadApplicationNotes();
      showToast("Application details saved locally and labeled as user-provided.");
    } catch (error) {
      status.textContent = error.message;
      showToast(error.message);
    } finally {
      setBusy(button, false);
    }
  });

  updateArtifactButton.addEventListener("click", async () => {
    const status = document.getElementById("updateArtifactStatus");
    if (!includeFrameworkContext.checked) {
      status.textContent =
        "Enable framework-context sharing in Automation tools before preparing an update.";
      return;
    }
    const hostedUpdate = selectedModelIsExternal(updateModel);
    if (hostedUpdate && !allowHostedUpdate.checked) {
      status.textContent =
        "Confirm per-request consent before sending this update to the selected hosted model.";
      return;
    }
    setBusy(updateArtifactButton, true, "Preparing preview…");
    status.textContent = "Indexing the selected framework and preparing an update preview…";
    try {
      const result = await request("/api/update/proposals", {
        method: "POST",
        body: JSON.stringify({
          story_id: updateStorySelect.value,
          framework_path: validateFramework(),
          artifact_path: updateFeatureSelect.value,
          ...(frameworkGuidance.value.trim()
            ? { framework_guidance: frameworkGuidance.value.trim() }
            : {}),
          ...(updateModel.value ? { model_profile: updateModel.value } : {}),
          include_framework_context: includeFrameworkContext.checked,
          allow_cloud_sharing: hostedUpdate && allowHostedUpdate.checked,
        }),
      });
      allowHostedUpdate.checked = false;
      if (!result.artifacts?.length) {
        status.textContent = "No update preview was returned. No framework files were changed.";
        return;
      }
      status.textContent = `Prepared a preview for ${updateFeatureSelect.value}. No framework file has been changed.`;
      renderGenerationReview({
        ...result,
        analysis: result.analysis || `Update MCP preview for ${result.artifactPath || updateFeatureSelect.value}.`,
      });
    } catch (error) {
      allowHostedUpdate.checked = false;
      status.textContent = error.message;
      showToast(error.message);
    } finally {
      setBusy(updateArtifactButton, false);
      updateArtifactButton.disabled = !updateStorySelect.value || !updateFeatureSelect.value;
    }
  });

  const themeSelect = document.getElementById("themeSelect");
  const storedTheme = localStorage.getItem("oasis.theme");
  const savedTheme = ["oasis", "indigo", "ember"].includes(storedTheme) ? storedTheme : "oasis";
  document.documentElement.dataset.theme = savedTheme;
  themeSelect.value = savedTheme;
  themeSelect.addEventListener("change", () => {
    document.documentElement.dataset.theme = themeSelect.value;
    localStorage.setItem("oasis.theme", themeSelect.value);
  });

  loadStories();
  loadModelRoutes();
  loadKnowledgeStatus();
  loadApplicationNotes();
})();
