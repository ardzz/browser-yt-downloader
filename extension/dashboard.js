/* dashboard.js -- Full management page for the Native YouTube Downloader.
 *
 * Renders the complete job history from chrome.storage.local via shared
 * storage.js helpers.  Re-renders reactively on every storage change.
 *
 * Loaded after storage.js in dashboard.html.  Plain-JS IIFE -- no modules.
 */

/* global readJobs, readActiveId, writeJobs, subscribeStorage */

"use strict";

(function () {
  // -----------------------------------------------------------------------
  // DOM references
  // -----------------------------------------------------------------------

  var jobList       = document.getElementById("jobList");
  var emptyState    = document.getElementById("emptyState");
  var summaryBar    = document.getElementById("summaryBar");
  var clearHistory  = document.getElementById("clearHistory");

  // -----------------------------------------------------------------------
  // Constants
  // -----------------------------------------------------------------------

  var BADGE_CLASS = {
    queued:      "badge badge-queued",
    downloading: "badge badge-downloading",
    processing:  "badge badge-processing",
    complete:    "badge badge-complete",
    failed:      "badge badge-failed",
  };

  var FILL_CLASS = {
    queued:      "progress-fill progress-fill-queued",
    downloading: "progress-fill progress-fill-downloading",
    processing:  "progress-fill progress-fill-processing",
    complete:    "progress-fill progress-fill-complete",
    failed:      "progress-fill progress-fill-failed",
  };

  // -----------------------------------------------------------------------
  // Timestamp formatter
  // -----------------------------------------------------------------------

  /**
   * Format an epoch-ms timestamp as a short locale string.
   * Returns empty string for falsy values.
   *
   * @param {number} ts  Epoch milliseconds.
   * @returns {string}
   */
  function formatTime(ts) {
    if (!ts) return "\u2014";
    var d = new Date(ts);
    // Use compact locale format: "3/26/2026, 2:45 PM"
    try {
      return d.toLocaleString(undefined, {
        month: "numeric",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
    } catch (_e) {
      return d.toLocaleString();
    }
  }

  // -----------------------------------------------------------------------
  // Badge / mode helpers
  // -----------------------------------------------------------------------

  /**
   * Apply the correct badge class and label for a status string.
   * @param {HTMLElement} el
   * @param {string} status
   */
  function setBadge(el, status) {
    el.className = BADGE_CLASS[status] || "badge badge-queued";
    el.textContent = status || "queued";
  }

  /**
   * Return the CSS class string for a mode badge.
   * @param {string} mode  "mp3" or "mp4"
   * @returns {string}
   */
  function modeClass(mode) {
    return "mode-badge " + (mode === "mp3" ? "mode-mp3" : "mode-mp4");
  }

  // -----------------------------------------------------------------------
  // Summary bar
  // -----------------------------------------------------------------------

  /**
   * Update the summary bar with counts.
   * @param {Array} jobs
   */
  function renderSummary(jobs) {
    if (!jobs || jobs.length === 0) {
      summaryBar.textContent = "";
      return;
    }

    var total = jobs.length;
    var active = 0;
    var queued = 0;
    var failed = 0;

    for (var i = 0; i < jobs.length; i++) {
      var s = jobs[i].status;
      if (s === "downloading" || s === "processing") active++;
      else if (s === "queued") queued++;
      else if (s === "failed") failed++;
    }

    var parts = [total + " total"];
    if (active) parts.push(active + " active");
    if (queued) parts.push(queued + " queued");
    if (failed) parts.push(failed + " failed");

    summaryBar.textContent = parts.join(" \u00B7 ");
  }

  // -----------------------------------------------------------------------
  // Build a single job row
  // -----------------------------------------------------------------------

  /**
   * Create a DOM element for a single job record.
   *
   * @param {object} record  A JobRecord from storage.
   * @returns {HTMLElement}
   */
  function createJobRow(record) {
    var row = document.createElement("div");
    row.className = "job-row";
    row.setAttribute("data-job-id", record.job_id);

    // -- Top line: title + mode badge + status badge --
    var top = document.createElement("div");
    top.className = "job-top";

    var title = document.createElement("span");
    title.className = "job-title";
    title.textContent = record.title || record.url || "(untitled)";
    title.title = record.title || record.url || "";

    var modeBadge = document.createElement("span");
    modeBadge.className = modeClass(record.mode);
    modeBadge.textContent = (record.mode || "mp4").toUpperCase();

    var statusBadge = document.createElement("span");
    setBadge(statusBadge, record.status);

    top.appendChild(title);
    top.appendChild(modeBadge);
    top.appendChild(statusBadge);
    row.appendChild(top);

    // -- Progress bar --
    var pct = typeof record.percent === "number" ? record.percent : 0;
    var track = document.createElement("div");
    track.className = "progress-track";

    var fill = document.createElement("div");
    fill.className = FILL_CLASS[record.status] || "progress-fill progress-fill-queued";
    fill.style.width = pct + "%";

    track.appendChild(fill);
    row.appendChild(track);

    // -- Detail line --
    var detailText = buildDetailText(record);
    if (detailText) {
      var detail = document.createElement("div");
      detail.className = "job-detail";
      detail.textContent = detailText;
      detail.title = detailText;
      row.appendChild(detail);
    }

    // -- Timestamps --
    var timestamps = document.createElement("div");
    timestamps.className = "job-timestamps";

    if (record.started_at) {
      var started = document.createElement("span");
      started.textContent = "Started: " + formatTime(record.started_at);
      timestamps.appendChild(started);
    }

    if (record.finished_at) {
      var finished = document.createElement("span");
      finished.textContent = "Finished: " + formatTime(record.finished_at);
      timestamps.appendChild(finished);
    }

    if (timestamps.childNodes.length > 0) {
      row.appendChild(timestamps);
    }

    // -- Action buttons --
    var hasActions = false;
    var actions = document.createElement("div");
    actions.className = "job-actions";

    // Retry: available on failed or complete
    if (record.status === "failed" || record.status === "complete") {
      var retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn-sm btn-retry";
      retryBtn.textContent = "Retry";
      retryBtn.setAttribute("data-action", "retry");
      retryBtn.setAttribute("data-job-id", record.job_id);
      actions.appendChild(retryBtn);
      hasActions = true;
    }

    // Open Folder: available on complete with non-empty output_path
    if (record.status === "complete" && record.output_path) {
      var folderBtn = document.createElement("button");
      folderBtn.type = "button";
      folderBtn.className = "btn-sm btn-folder";
      folderBtn.textContent = "Open Folder";
      folderBtn.setAttribute("data-action", "open_folder");
      folderBtn.setAttribute("data-job-id", record.job_id);
      actions.appendChild(folderBtn);
      hasActions = true;
    }

    if (hasActions) {
      row.appendChild(actions);
    }

    return row;
  }

  /**
   * Build the detail text string for a record.
   * Shows percent + detail for active states, reason for failed, detail for others.
   *
   * @param {object} record
   * @returns {string}
   */
  function buildDetailText(record) {
    var parts = [];

    if (record.status === "downloading" || record.status === "processing") {
      if (typeof record.percent === "number" && record.percent > 0) {
        parts.push(record.percent + "%");
      }
    }

    if (record.status === "failed" && record.reason) {
      parts.push(record.reason);
    }

    if (record.detail) {
      parts.push(record.detail);
    }

    return parts.join(" \u2014 ");
  }

  // -----------------------------------------------------------------------
  // Full render
  // -----------------------------------------------------------------------

  /**
   * Render the full job list from a snapshot.
   * @param {{ jobs: Array, activeId: string|null }} snapshot
   */
  function render(snapshot) {
    var jobs = snapshot.jobs || [];

    // Show/hide empty state
    if (jobs.length === 0) {
      emptyState.style.display = "";
      jobList.style.display = "none";
      renderSummary(jobs);
      return;
    }

    emptyState.style.display = "none";
    jobList.style.display = "";

    // Rebuild the job list — full re-render to keep it simple and correct.
    // Jobs are already newest-first from storage.
    var fragment = document.createDocumentFragment();

    for (var i = 0; i < jobs.length; i++) {
      fragment.appendChild(createJobRow(jobs[i]));
    }

    // Clear and replace
    while (jobList.firstChild) {
      jobList.removeChild(jobList.firstChild);
    }
    jobList.appendChild(fragment);

    renderSummary(jobs);
  }

  // -----------------------------------------------------------------------
  // Action handlers (delegated click)
  // -----------------------------------------------------------------------

  /**
   * Handle clicks on action buttons via event delegation on the job list.
   */
  jobList.addEventListener("click", function (e) {
    var target = e.target;
    if (!target || target.tagName !== "BUTTON") return;

    var action = target.getAttribute("data-action");
    var jobId  = target.getAttribute("data-job-id");
    if (!action || !jobId) return;

    if (action === "retry") {
      handleRetry(jobId, target);
    } else if (action === "open_folder") {
      handleOpenFolder(jobId, target);
    }
  });

  /**
   * Send a retry_job message to the background service worker.
   *
   * @param {string} jobId
   * @param {HTMLElement} btn
   */
  function handleRetry(jobId, btn) {
    btn.disabled = true;
    btn.textContent = "Retrying\u2026";

    chrome.runtime.sendMessage(
      { type: "retry_job", job_id: jobId },
      function (_response) {
        // The list will re-render via subscribeStorage when the new
        // queued record appears in storage. Reset the button as a
        // fallback in case the subscription fires before the response.
        btn.disabled = false;
        btn.textContent = "Retry";
      }
    );
  }

  /**
   * Send an open_folder message to the background service worker.
   *
   * @param {string} jobId
   * @param {HTMLElement} btn
   */
  function handleOpenFolder(jobId, btn) {
    btn.disabled = true;

    chrome.runtime.sendMessage(
      { type: "open_folder", job_id: jobId },
      function (_response) {
        btn.disabled = false;
      }
    );
  }

  // -----------------------------------------------------------------------
  // Clear History
  // -----------------------------------------------------------------------

  clearHistory.addEventListener("click", function () {
    readJobs().then(function (jobs) {
      // Preserve records that are still active or queued.
      var preserved = [];
      for (var i = 0; i < jobs.length; i++) {
        var s = jobs[i].status;
        if (s === "downloading" || s === "processing" || s === "queued") {
          preserved.push(jobs[i]);
        }
      }
      return writeJobs(preserved);
    });
    // The list re-renders via subscribeStorage once the write completes.
  });

  // -----------------------------------------------------------------------
  // Initial load + reactive subscription
  // -----------------------------------------------------------------------

  /**
   * Build the initial snapshot and render.
   */
  Promise.all([readJobs(), readActiveId()]).then(function (values) {
    render({ jobs: values[0], activeId: values[1] });
  });

  /** Re-render on every relevant storage change. */
  subscribeStorage(function (snapshot) {
    render(snapshot);
  });
})();
