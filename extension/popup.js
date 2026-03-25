/* popup.js -- Toolbar popup for the Native YouTube Downloader.
 *
 * Reads job state from chrome.storage.local via the shared storage.js
 * helpers and re-renders reactively on every storage change.
 *
 * Loaded after storage.js in popup.html.  Plain-JS IIFE -- no modules.
 */

/* global readJobs, readActiveId, subscribeStorage */

"use strict";

(function () {
  // -----------------------------------------------------------------------
  // DOM references (cached once at load)
  // -----------------------------------------------------------------------

  var activeSection  = document.getElementById("activeSection");
  var activeEmpty    = document.getElementById("activeEmpty");
  var activeJob      = document.getElementById("activeJob");
  var activeTitle    = document.getElementById("activeTitle");
  var activePercent  = document.getElementById("activePercent");
  var activeBadge    = document.getElementById("activeBadge");
  var activeBar      = document.getElementById("activeBar");
  var activeDetail   = document.getElementById("activeDetail");
  var recentList     = document.getElementById("recentList");
  var recentEmpty    = document.getElementById("recentEmpty");
  var openDashboard  = document.getElementById("openDashboard");

  var MAX_RECENT = 5;
  var DASHBOARD_PATH = "dashboard.html";

  // -----------------------------------------------------------------------
  // Relative-time formatter
  // -----------------------------------------------------------------------

  /**
   * Return a short human-readable relative time string.
   * @param {number} ts  Epoch milliseconds.
   * @returns {string}
   */
  function relativeTime(ts) {
    if (!ts) return "";
    var diff = Date.now() - ts;
    if (diff < 0) diff = 0;

    var sec = Math.floor(diff / 1000);
    if (sec < 60) return "just now";

    var min = Math.floor(sec / 60);
    if (min < 60) return min + "m ago";

    var hr = Math.floor(min / 60);
    if (hr < 24) return hr + "h ago";

    var day = Math.floor(hr / 24);
    return day + "d ago";
  }

  // -----------------------------------------------------------------------
  // Badge helpers
  // -----------------------------------------------------------------------

  var BADGE_CLASS = {
    queued:      "badge badge-queued",
    downloading: "badge badge-downloading",
    processing:  "badge badge-processing",
    complete:    "badge badge-complete",
    failed:      "badge badge-failed",
  };

  /**
   * Apply the correct badge class and text for a status string.
   * @param {HTMLElement} el
   * @param {string} status
   */
  function setBadge(el, status) {
    el.className = BADGE_CLASS[status] || "badge badge-queued";
    el.textContent = status || "queued";
  }

  // -----------------------------------------------------------------------
  // Render functions
  // -----------------------------------------------------------------------

  /**
   * Render the active-job section.
   * @param {object|null} record  The active JobRecord, or null.
   */
  function renderActive(record) {
    if (!record) {
      activeEmpty.style.display = "";
      activeJob.style.display = "none";
      return;
    }

    activeEmpty.style.display = "none";
    activeJob.style.display = "";

    activeTitle.textContent = record.title || record.url || "(untitled)";
    activeTitle.title = record.title || record.url || "";

    var pct = typeof record.percent === "number" ? record.percent : 0;
    activePercent.textContent = pct + "%";
    activeBar.style.width = pct + "%";

    setBadge(activeBadge, record.status);

    activeDetail.textContent = record.detail || "";
  }

  /**
   * Render the recent-jobs list.
   * @param {Array} items  Up to MAX_RECENT JobRecords (newest first).
   */
  function renderRecent(items) {
    // Clear previous children.
    while (recentList.firstChild) {
      recentList.removeChild(recentList.firstChild);
    }

    if (!items || items.length === 0) {
      var emptyLi = document.createElement("li");
      emptyLi.className = "recent-empty";
      emptyLi.textContent = "No recent downloads";
      recentList.appendChild(emptyLi);
      return;
    }

    for (var i = 0; i < items.length; i++) {
      var rec = items[i];
      var li = document.createElement("li");
      li.className = "recent-item";

      var titleSpan = document.createElement("span");
      titleSpan.className = "recent-title";
      titleSpan.textContent = rec.title || rec.url || "(untitled)";
      titleSpan.title = rec.title || rec.url || "";

      var badgeSpan = document.createElement("span");
      setBadge(badgeSpan, rec.status);

      var timeSpan = document.createElement("span");
      timeSpan.className = "recent-time";
      timeSpan.textContent = relativeTime(rec.finished_at || rec.started_at);

      li.appendChild(titleSpan);
      li.appendChild(badgeSpan);
      li.appendChild(timeSpan);
      recentList.appendChild(li);
    }
  }

  /**
   * Full re-render from a storage snapshot.
   * @param {{ jobs: Array, activeId: string|null }} snapshot
   */
  function render(snapshot) {
    var jobs = snapshot.jobs || [];
    var activeId = snapshot.activeId || null;

    // Find the active record.
    var activeRecord = null;
    if (activeId) {
      for (var i = 0; i < jobs.length; i++) {
        if (jobs[i].job_id === activeId) {
          activeRecord = jobs[i];
          break;
        }
      }
    }

    renderActive(activeRecord);

    // Recent: up to MAX_RECENT records excluding the active one.
    var recent = [];
    for (var j = 0; j < jobs.length; j++) {
      if (activeId && jobs[j].job_id === activeId) continue;
      recent.push(jobs[j]);
      if (recent.length >= MAX_RECENT) break;
    }

    renderRecent(recent);
  }

  // -----------------------------------------------------------------------
  // Open Dashboard
  // -----------------------------------------------------------------------

  openDashboard.addEventListener("click", function () {
    var dashboardUrl = chrome.runtime.getURL(DASHBOARD_PATH);

    chrome.tabs.query({ url: dashboardUrl }, function (tabs) {
      if (tabs && tabs.length > 0) {
        chrome.tabs.update(tabs[0].id, { active: true }, function () {
          if (tabs[0].windowId != null) {
            chrome.windows.update(tabs[0].windowId, { focused: true });
          }
        });
      } else {
        chrome.tabs.create({ url: dashboardUrl });
      }
      // Close the popup after navigation.
      window.close();
    });
  });

  // -----------------------------------------------------------------------
  // Initial load + reactive subscription
  // -----------------------------------------------------------------------

  /**
   * Build a snapshot object from raw reads for the initial render.
   */
  Promise.all([readJobs(), readActiveId()]).then(function (values) {
    render({ jobs: values[0], activeId: values[1] });
  });

  /** Re-render on every relevant storage change. */
  subscribeStorage(function (snapshot) {
    render(snapshot);
  });
})();
