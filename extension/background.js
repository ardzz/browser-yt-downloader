/* background.js — MV3 service worker for the Native YouTube Downloader.
 *
 * Responsibilities:
 *  1. Register context-menu items on install.
 *  2. Maintain a persistent native port to `com.ytconverter.host`.
 *  3. Route menu clicks to download requests through the port.
 *  4. Handle folder-selection / folder-reselection gating responses.
 *  5. Map host progress, completion, and error messages to notifications.
 *  6. Keep the service worker alive while a download is in progress.
 *  7. Persist job records and FIFO queue state via chrome.storage.local.
 *  8. Open/focus dashboard on notification click.
 *  9. Handle retry_job and open_folder runtime messages.
 */

"use strict";

/* global StorageKeys, readJobs, writeJobs, readActiveId, writeActiveId,
          readOutputFolder, writeOutputFolder */
importScripts("storage.js");

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const NATIVE_HOST_NAME = "com.ytconverter.host";

const SUPPORTED_DOCUMENT_URL_PATTERNS = [
  "https://www.youtube.com/watch*",
  "https://youtube.com/watch*",
  "https://m.youtube.com/watch*",
  "https://www.youtube.com/shorts/*",
  "https://youtube.com/shorts/*",
  "https://youtu.be/*",
  "https://music.youtube.com/*",
];

const CONTEXT_MENU_ITEMS = [
  { id: "download-as-mp3", title: "Download as MP3" },
  { id: "download-as-mp4", title: "Download as MP4" },
];

/** Maps context-menu IDs to host download modes. */
const MENU_ID_TO_MODE = {
  "download-as-mp3": "mp3",
  "download-as-mp4": "mp4",
};

/** User-friendly labels for known host error reason codes. */
const ERROR_REASON_LABELS = {
  disk_full: "Not enough disk space",
  live_stream_unsupported: "Live streams cannot be downloaded",
  ffmpeg_missing: "FFmpeg is not installed",
  ffmpeg_not_found: "FFmpeg could not be found",
  download_failed: "Download failed",
  download_in_progress: "A download is already running",
  invalid_url: "Invalid YouTube URL",
  invalid_mode: "Invalid download mode",
  internal_error: "Internal host error",
  unknown_failure: "Unexpected error",
  unknown_message_type: "Protocol error",
  invalid_json: "Protocol error",
  invalid_message: "Protocol error",
  invalid_folder: "Invalid folder path",
  folder_not_found: "Folder does not exist",
  ytdlp_not_found: "yt-dlp is not installed",
  python_version_unsupported: "Python version too old",
};

const PROGRESS_NOTIFICATION_ID = "ytconverter-progress";

/** Minimal 1x1 PNG data URI — used as notification icon when no real
 *  icon is bundled with the extension. */
const FALLBACK_ICON_URL =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVQI12NgAAIABQABNjN9GQAAAAlwSFlzAAAWJQAAFiUBSVIk8AAAAA0lEQVQI12P4z8BQDwAEgAF/QualzQAAAABJRU5ErkJggg==";

const DASHBOARD_PATH = "dashboard.html";

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

/** @type {chrome.runtime.Port | null} */
let nativePort = null;

/**
 * In-memory mirror of ytc_active_id.  Kept in sync with storage but
 * also available synchronously for fast guard checks.
 * @type {string | null}
 */
let activeJobId = null;

/** The keepalive interval ID. */
let keepAliveInterval = null;

/**
 * Pending download request to retry after folder selection completes.
 * @type {{ url: string, mode: string, jobId: string } | null}
 */
let pendingDownloadRequest = null;

/**
 * Folder-picker tab ID so we can close it after selection.
 * @type {number | null}
 */
let folderPickerTabId = null;

/**
 * Callback for the folder-picker page to receive the set_folder result.
 * Set by the onMessage listener for "folder_selected" messages.
 * @type {((response: object) => void) | null}
 */
let folderResponseCallback = null;

// ---------------------------------------------------------------------------
// JobRecord helpers
// ---------------------------------------------------------------------------

/**
 * Create a new JobRecord with status "queued".
 *
 * @param {string} url
 * @param {string} mode  "mp3" or "mp4"
 * @returns {{ job_id: string, url: string, mode: string, status: string,
 *             percent: number, title: string, detail: string, reason: string,
 *             output_path: string, started_at: number, finished_at: number }}
 */
function createJobRecord(url, mode) {
  return {
    job_id: crypto.randomUUID(),
    url: url,
    mode: mode,
    status: "queued",
    percent: 0,
    title: "",
    detail: "",
    reason: "",
    output_path: "",
    started_at: 0,
    finished_at: 0,
  };
}

/**
 * Find a job record by ID in the jobs array.
 *
 * @param {Array} jobs
 * @param {string} jobId
 * @returns {object | undefined}
 */
function findJob(jobs, jobId) {
  for (var i = 0; i < jobs.length; i++) {
    if (jobs[i].job_id === jobId) return jobs[i];
  }
  return undefined;
}

/**
 * Update fields on the active job record in the jobs array and persist.
 * Returns a Promise that resolves when storage is written.
 *
 * @param {object} updates  Partial fields to merge onto the active record.
 * @returns {Promise<void>}
 */
function updateActiveJob(updates) {
  if (!activeJobId) return Promise.resolve();

  return readJobs().then(function (jobs) {
    var record = findJob(jobs, activeJobId);
    if (!record) return;

    var keys = Object.keys(updates);
    for (var i = 0; i < keys.length; i++) {
      record[keys[i]] = updates[keys[i]];
    }
    return writeJobs(jobs);
  });
}

// ---------------------------------------------------------------------------
// Context-menu registration
// ---------------------------------------------------------------------------

function registerContextMenus() {
  chrome.contextMenus.removeAll(function () {
    for (var i = 0; i < CONTEXT_MENU_ITEMS.length; i++) {
      chrome.contextMenus.create({
        id: CONTEXT_MENU_ITEMS[i].id,
        title: CONTEXT_MENU_ITEMS[i].title,
        contexts: ["page", "video"],
        documentUrlPatterns: SUPPORTED_DOCUMENT_URL_PATTERNS,
      });
    }
  });
}

chrome.runtime.onInstalled.addListener(function () {
  registerContextMenus();
});

// ---------------------------------------------------------------------------
// Restore in-memory state from storage on SW startup
// ---------------------------------------------------------------------------

readActiveId().then(function (id) {
  activeJobId = id || null;
  if (activeJobId) {
    // SW restarted while a job was active — the native host is gone.
    // Mark the job as failed and advance the queue.
    readJobs().then(function (jobs) {
      var record = findJob(jobs, activeJobId);
      if (record && (record.status === "downloading" || record.status === "processing")) {
        record.status = "failed";
        record.reason = "sw_restart";
        record.detail = "Service worker restarted — download interrupted.";
        record.finished_at = Date.now();
        writeJobs(jobs).then(function () {
          activeJobId = null;
          writeActiveId(null).then(function () {
            dequeueNext();
          });
        });
      } else {
        // Active ID stale — clear it.
        activeJobId = null;
        writeActiveId(null).then(function () {
          dequeueNext();
        });
      }
    });
  } else {
    // No active job — try advancing the queue in case queued items exist.
    dequeueNext();
  }
});

// ---------------------------------------------------------------------------
// Native port management
// ---------------------------------------------------------------------------

/**
 * Return an active native port, creating one if needed.
 * The port is reused across actions and only recreated after disconnect.
 *
 * @returns {chrome.runtime.Port}
 */
function ensurePort() {
  if (nativePort) {
    return nativePort;
  }

  nativePort = chrome.runtime.connectNative(NATIVE_HOST_NAME);
  nativePort.onMessage.addListener(handleHostMessage);
  nativePort.onDisconnect.addListener(onPortDisconnect);

  return nativePort;
}

/** Called when the native port disconnects (host exit or crash). */
function onPortDisconnect() {
  var err = chrome.runtime.lastError;
  nativePort = null;
  stopKeepAlive();

  if (activeJobId) {
    var failedId = activeJobId;
    activeJobId = null;
    pendingDownloadRequest = null;

    showNotification(
      "ytconverter-disconnect",
      "Download interrupted",
      err
        ? "Native host disconnected: " + friendlyError(err.message)
        : "Native host disconnected unexpectedly."
    );

    // Mark the active job as failed in storage and advance the queue.
    readJobs().then(function (jobs) {
      var record = findJob(jobs, failedId);
      if (record && record.status !== "complete" && record.status !== "failed") {
        record.status = "failed";
        record.reason = "host_disconnect";
        record.detail = err ? friendlyError(err.message) : "Native host disconnected.";
        record.finished_at = Date.now();
      }
      return writeJobs(jobs);
    }).then(function () {
      return writeActiveId(null);
    }).then(function () {
      dequeueNext();
    });
  }
}

/**
 * Safely post a message to the native host.
 *
 * @param {object} msg
 * @returns {boolean} true if the message was sent successfully.
 */
function sendToHost(msg) {
  try {
    var port = ensurePort();
    port.postMessage(msg);
    return true;
  } catch (e) {
    nativePort = null;
    stopKeepAlive();

    if (activeJobId) {
      var failedId = activeJobId;
      activeJobId = null;
      pendingDownloadRequest = null;

      readJobs().then(function (jobs) {
        var record = findJob(jobs, failedId);
        if (record && record.status !== "complete" && record.status !== "failed") {
          record.status = "failed";
          record.reason = "host_unreachable";
          record.detail = friendlyError(e.message);
          record.finished_at = Date.now();
        }
        return writeJobs(jobs);
      }).then(function () {
        return writeActiveId(null);
      }).then(function () {
        dequeueNext();
      });
    }

    showNotification(
      "ytconverter-send-error",
      "Cannot reach native host",
      "Is the native host installed? " + friendlyError(e.message)
    );
    return false;
  }
}

// ---------------------------------------------------------------------------
// Service-worker keepalive
// ---------------------------------------------------------------------------

/**
 * Keep the MV3 service worker alive by sending pings at an interval
 * shorter than Chrome's ~30-second idle timeout.
 */
function startKeepAlive() {
  if (keepAliveInterval !== null) return;
  keepAliveInterval = setInterval(function () {
    if (nativePort) {
      try {
        nativePort.postMessage({ type: "ping" });
      } catch (_e) {
        stopKeepAlive();
      }
    } else {
      stopKeepAlive();
    }
  }, 25000);
}

function stopKeepAlive() {
  if (keepAliveInterval !== null) {
    clearInterval(keepAliveInterval);
    keepAliveInterval = null;
  }
}

// ---------------------------------------------------------------------------
// Context-menu click handler
// ---------------------------------------------------------------------------

chrome.contextMenus.onClicked.addListener(function (info, _tab) {
  var mode = MENU_ID_TO_MODE[info.menuItemId];
  if (!mode) return;

  // Prefer the link URL (right-click on a video link) over the page URL.
  var url = info.linkUrl || info.pageUrl;
  if (!url) {
    showNotification(
      "ytconverter-no-url",
      "No URL found",
      "Could not determine the video URL from this context."
    );
    return;
  }

  requestDownload(url, mode);
});

// ---------------------------------------------------------------------------
// FIFO queue: request + dequeue
// ---------------------------------------------------------------------------

/**
 * Enqueue a download request.  Creates a queued JobRecord, persists it,
 * then calls dequeueNext() to start it if nothing is active.
 *
 * @param {string} url
 * @param {string} mode  "mp3" or "mp4"
 */
function requestDownload(url, mode) {
  var record = createJobRecord(url, mode);

  readJobs().then(function (jobs) {
    // Newest first — prepend.
    jobs.unshift(record);
    return writeJobs(jobs);
  }).then(function () {
    dequeueNext();
  });
}

/**
 * Start the next queued job if no download is currently active.
 * Reads ytc_active_id (via in-memory mirror) and the jobs list from
 * storage.  Picks the oldest record with status "queued", transitions
 * it to "downloading", sets ytc_active_id, and sends the download
 * command to the native host.
 */
function dequeueNext() {
  if (activeJobId) return; // Something is already running.

  readJobs().then(function (jobs) {
    // Find the oldest queued job (jobs are newest-first, so scan from end).
    var candidate = null;
    for (var i = jobs.length - 1; i >= 0; i--) {
      if (jobs[i].status === "queued") {
        candidate = jobs[i];
        break;
      }
    }

    if (!candidate) return; // Nothing queued.

    // Transition to downloading.
    candidate.status = "downloading";
    candidate.started_at = Date.now();

    activeJobId = candidate.job_id;
    pendingDownloadRequest = {
      url: candidate.url,
      mode: candidate.mode,
      jobId: candidate.job_id,
    };

    return writeJobs(jobs).then(function () {
      return writeActiveId(candidate.job_id);
    }).then(function () {
      startKeepAlive();
      showNotification(
        PROGRESS_NOTIFICATION_ID,
        candidate.mode === "mp3" ? "Starting MP3 download\u2026" : "Starting MP4 download\u2026",
        "Connecting to native host\u2026"
      );
      sendToHost({ type: "download", url: candidate.url, mode: candidate.mode });
    });
  });
}

// ---------------------------------------------------------------------------
// Host message dispatcher
// ---------------------------------------------------------------------------

/**
 * Central handler for every message received from the native host.
 *
 * @param {object} msg
 */
function handleHostMessage(msg) {
  if (!msg || typeof msg !== "object") return;

  switch (msg.type) {
    case "pong":
      // Keepalive ack — nothing to surface.
      break;

    case "progress":
      handleProgress(msg);
      break;

    case "complete":
      handleComplete(msg);
      break;

    case "error":
      handleError(msg);
      break;

    case "folder_selection_required":
    case "folder_reselection_required":
      handleFolderGate(msg);
      break;

    case "folder_saved":
      handleFolderSaved(msg);
      break;

    case "health":
      handleHealth(msg);
      break;

    default:
      console.warn("[ytconverter] Unknown host message type:", msg.type);
      break;
  }
}

// ---------------------------------------------------------------------------
// Progress / completion / error handlers
// ---------------------------------------------------------------------------

/** @param {{ status: string, detail?: string, percent?: number | null, title?: string }} msg */
function handleProgress(msg) {
  var notifTitle = msg.status === "downloading" ? "Downloading\u2026" : "Processing\u2026";
  var body = msg.detail || "Working\u2026";
  if (msg.percent != null) {
    body = Math.round(msg.percent) + "% \u2014 " + body;
  }
  showNotification(PROGRESS_NOTIFICATION_ID, notifTitle, body);

  // Persist progress to the active job record.
  var updates = {
    percent: msg.percent != null ? Math.round(msg.percent) : 0,
    detail: msg.detail || "",
  };
  if (msg.status) updates.status = msg.status;
  if (msg.title) updates.title = msg.title;
  updateActiveJob(updates);
}

/** @param {{ detail?: string, title?: string, output_path?: string }} msg */
function handleComplete(msg) {
  var completedId = activeJobId;
  activeJobId = null;
  pendingDownloadRequest = null;
  stopKeepAlive();

  showNotification(
    "ytconverter-complete",
    "Download complete",
    msg.detail || "Your file has been saved."
  );
  clearNotification(PROGRESS_NOTIFICATION_ID);

  // Persist completion to the job record, clear active ID, advance queue.
  if (completedId) {
    readJobs().then(function (jobs) {
      var record = findJob(jobs, completedId);
      if (record) {
        record.status = "complete";
        record.percent = 100;
        record.detail = msg.detail || "";
        record.finished_at = Date.now();
        if (msg.title) record.title = msg.title;
        if (msg.output_path) record.output_path = msg.output_path;
      }
      return writeJobs(jobs);
    }).then(function () {
      return writeActiveId(null);
    }).then(function () {
      dequeueNext();
    });
  } else {
    writeActiveId(null).then(function () {
      dequeueNext();
    });
  }
}

/** @param {{ reason?: string, detail?: string }} msg */
function handleError(msg) {
  // If there is a pending folder-response callback (set_folder failed),
  // relay the error to the picker page instead of treating it as a
  // download error.
  if (folderResponseCallback) {
    var cb = folderResponseCallback;
    folderResponseCallback = null;
    cb({
      ok: false,
      detail: msg.detail || "The host rejected the folder.",
    });
    return;
  }

  var failedId = activeJobId;
  activeJobId = null;
  pendingDownloadRequest = null;
  stopKeepAlive();

  var title = ERROR_REASON_LABELS[msg.reason] || "Download error";
  var body = msg.detail || "An unexpected error occurred.";

  showNotification("ytconverter-error", title, body);
  clearNotification(PROGRESS_NOTIFICATION_ID);

  // Persist failure to the job record, clear active ID, advance queue.
  if (failedId) {
    readJobs().then(function (jobs) {
      var record = findJob(jobs, failedId);
      if (record && record.status !== "complete" && record.status !== "failed") {
        record.status = "failed";
        record.reason = msg.reason || "";
        record.detail = msg.detail || "";
        record.finished_at = Date.now();
      }
      return writeJobs(jobs);
    }).then(function () {
      return writeActiveId(null);
    }).then(function () {
      dequeueNext();
    });
  } else {
    writeActiveId(null).then(function () {
      dequeueNext();
    });
  }
}

// ---------------------------------------------------------------------------
// Health handler
// ---------------------------------------------------------------------------

/** @param {{ ok: boolean, reason?: string, detail?: string }} msg */
function handleHealth(msg) {
  if (!msg.ok) {
    showNotification(
      "ytconverter-health",
      "Host setup incomplete",
      msg.detail || "One or more dependencies are missing."
    );
  }
}

// ---------------------------------------------------------------------------
// Folder-selection flow
// ---------------------------------------------------------------------------

/**
 * The host returned folder_selection_required or
 * folder_reselection_required instead of starting a download.  Open a
 * minimal helper page where the user can enter a folder path.  The
 * pending download request is retried after the folder is persisted.
 *
 * @param {{ type: string, reason?: string, detail?: string, output_folder?: string | null }} msg
 */
function handleFolderGate(msg) {
  // activeJobId stays set — we are waiting for user action.
  showNotification(
    PROGRESS_NOTIFICATION_ID,
    "Folder selection required",
    msg.detail || "Please choose a download folder."
  );
  openFolderPicker(msg);
}

/**
 * Open the folder-picker helper page in a new tab.
 *
 * @param {{ reason?: string, detail?: string, output_folder?: string | null }} ctx
 */
function openFolderPicker(ctx) {
  var params = new URLSearchParams();
  if (ctx.reason) params.set("reason", ctx.reason);
  if (ctx.detail) params.set("detail", ctx.detail);
  if (ctx.output_folder) params.set("folder", String(ctx.output_folder));

  var pickerUrl =
    chrome.runtime.getURL("folder-picker.html") + "?" + params.toString();

  chrome.tabs.create({ url: pickerUrl, active: true }, function (tab) {
    if (tab) {
      folderPickerTabId = tab.id;
    }
  });
}

/**
 * Handle the folder_saved response from the host.  If there is a
 * pending folder-response callback (from the picker page), relay the
 * result.  If a download request was stashed, retry it.
 *
 * @param {{ status: string, output_folder?: string }} msg
 */
function handleFolderSaved(msg) {
  // Relay to the picker page if it is waiting.
  if (folderResponseCallback) {
    var cb = folderResponseCallback;
    folderResponseCallback = null;
    if (msg.status === "ready") {
      cb({ ok: true, detail: "Folder saved." });
    } else {
      cb({ ok: false, detail: "The host could not save the folder." });
      return; // Don't retry — folder is still invalid.
    }
  }

  if (msg.status !== "ready") {
    showNotification(
      "ytconverter-folder-error",
      "Folder not accepted",
      "The chosen folder could not be saved. Please try a different path."
    );
    return;
  }

  closeFolderPickerTab();

  // Persist the output folder to storage.
  if (msg.output_folder) {
    writeOutputFolder(msg.output_folder);
  }

  // Retry the stashed download request.
  if (pendingDownloadRequest) {
    var req = pendingDownloadRequest;
    // Keep pendingDownloadRequest set — the retry may hit another gate.
    // It is cleared on complete or error.

    showNotification(
      PROGRESS_NOTIFICATION_ID,
      req.mode === "mp3"
        ? "Starting MP3 download\u2026"
        : "Starting MP4 download\u2026",
      "Folder configured \u2014 downloading\u2026"
    );

    sendToHost({ type: "download", url: req.url, mode: req.mode });
  } else {
    // No pending request — clear active state.
    activeJobId = null;
    stopKeepAlive();
    writeActiveId(null).then(function () {
      dequeueNext();
    });
    showNotification(
      "ytconverter-folder-ok",
      "Folder saved",
      "Download folder set to: " + (msg.output_folder || "(configured)")
    );
  }
}

/** Close the folder-picker tab if it is still open. */
function closeFolderPickerTab() {
  if (folderPickerTabId !== null) {
    chrome.tabs.remove(folderPickerTabId, function () {
      void chrome.runtime.lastError; // Ignore if already closed.
    });
    folderPickerTabId = null;
  }
}

// ---------------------------------------------------------------------------
// Message listener — folder-picker, retry_job, open_folder
// ---------------------------------------------------------------------------

chrome.runtime.onMessage.addListener(function (message, _sender, sendResponse) {
  if (!message || typeof message.type !== "string") {
    return false;
  }

  switch (message.type) {
    case "folder_selected":
      return handleFolderSelectedMessage(message, sendResponse);

    case "retry_job":
      handleRetryJobMessage(message, sendResponse);
      return true; // async sendResponse

    case "open_folder":
      handleOpenFolderMessage(message, sendResponse);
      return true; // async sendResponse

    default:
      return false;
  }
});

/**
 * Handle folder_selected messages from the folder-picker page.
 * Preserved from v1.
 */
function handleFolderSelectedMessage(message, sendResponse) {
  if (!message.folder) {
    return false;
  }

  var folder = String(message.folder).trim();
  if (!folder) {
    sendResponse({ ok: false, detail: "Folder path is empty." });
    return false;
  }

  // Stash the sendResponse so handleFolderSaved / handleError can relay
  // the host's answer back to the picker page.
  folderResponseCallback = sendResponse;

  // Forward the set_folder request to the native host.
  if (!sendToHost({ type: "set_folder", folder: folder })) {
    folderResponseCallback = null;
    sendResponse({ ok: false, detail: "Native host is not connected." });
    return false;
  }

  // Return true to keep sendResponse valid for the async callback.
  return true;
}

/**
 * Handle retry_job: find the source record, create a new queued job
 * copying its url and mode, persist, then dequeue.
 */
function handleRetryJobMessage(message, sendResponse) {
  var sourceId = message.job_id;
  if (!sourceId) {
    sendResponse({ ok: false, detail: "Missing job_id." });
    return;
  }

  readJobs().then(function (jobs) {
    var source = findJob(jobs, sourceId);
    if (!source) {
      sendResponse({ ok: false, detail: "Job not found." });
      return;
    }

    var newRecord = createJobRecord(source.url, source.mode);
    jobs.unshift(newRecord);
    return writeJobs(jobs).then(function () {
      sendResponse({ ok: true, job_id: newRecord.job_id });
      dequeueNext();
    });
  });
}

/**
 * Handle open_folder: find the record's output_path and send an
 * open_folder command to the native host.
 */
function handleOpenFolderMessage(message, sendResponse) {
  var jobId = message.job_id;
  if (!jobId) {
    sendResponse({ ok: false, detail: "Missing job_id." });
    return;
  }

  readJobs().then(function (jobs) {
    var record = findJob(jobs, jobId);
    if (!record || !record.output_path) {
      sendResponse({ ok: false, detail: "No output path available." });
      return;
    }

    var sent = sendToHost({ type: "open_folder", path: record.output_path });
    sendResponse({ ok: sent });
  });
}

// ---------------------------------------------------------------------------
// Notification helpers
// ---------------------------------------------------------------------------

/**
 * Show or update a Chrome notification.
 *
 * @param {string} id      Stable notification ID.
 * @param {string} title
 * @param {string} message
 */
function showNotification(id, title, message) {
  chrome.notifications.create(
    id,
    {
      type: "basic",
      iconUrl: FALLBACK_ICON_URL,
      title: title,
      message: message,
      silent: true,
      priority: 0,
    },
    function () {
      // Ignore errors — create doubles as update in Chromium.
      void chrome.runtime.lastError;
    }
  );
}

/**
 * Clear a notification by ID (best-effort).
 *
 * @param {string} id
 */
function clearNotification(id) {
  chrome.notifications.clear(id, function () {
    void chrome.runtime.lastError;
  });
}

/**
 * Return a user-safe version of an error message string.
 *
 * @param {string} raw
 * @returns {string}
 */
function friendlyError(raw) {
  if (!raw) return "Unknown error";
  return raw;
}

// ---------------------------------------------------------------------------
// Notification click → open / focus dashboard
// ---------------------------------------------------------------------------

chrome.notifications.onClicked.addListener(function (_notificationId) {
  openOrFocusDashboard();
});

/**
 * Open the dashboard page in a new tab, or focus an existing one.
 */
function openOrFocusDashboard() {
  var dashboardUrl = chrome.runtime.getURL(DASHBOARD_PATH);

  chrome.tabs.query({ url: dashboardUrl }, function (tabs) {
    if (tabs && tabs.length > 0) {
      // Focus the first matching tab.
      chrome.tabs.update(tabs[0].id, { active: true }, function () {
        if (tabs[0].windowId != null) {
          chrome.windows.update(tabs[0].windowId, { focused: true });
        }
      });
    } else {
      chrome.tabs.create({ url: dashboardUrl });
    }
  });
}
