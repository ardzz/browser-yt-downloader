/* folder-picker.js — Minimal folder selection page for first-run and recovery flows.
 *
 * Opened by the service worker when the native host reports that no output
 * folder is configured or the configured folder is no longer valid.  Reads
 * query-string parameters set by the opener for context and sends the
 * chosen folder path back via chrome.runtime.sendMessage.
 */

"use strict";

(function () {
  const params = new URLSearchParams(location.search);
  const reason = params.get("reason") || "";
  const detail = params.get("detail") || "";
  const previousFolder = params.get("folder") || "";

  // Pre-fill context when recovering from an invalid folder.
  if (detail) {
    const box = document.getElementById("reasonBox");
    box.textContent = detail;
    box.style.display = "block";
  }
  if (previousFolder) {
    document.getElementById("folderPath").value = previousFolder;
  }
  if (reason === "folder_reselection_required" || reason === "missing_output_folder") {
    document.getElementById("message").textContent =
      "The previously configured folder is no longer available. Please enter a new path.";
  }

  document.getElementById("saveBtn").addEventListener("click", function () {
    var folderPath = document.getElementById("folderPath").value.trim();
    if (!folderPath) {
      document.getElementById("errorMsg").style.display = "block";
      return;
    }
    document.getElementById("errorMsg").style.display = "none";

    chrome.runtime.sendMessage(
      { type: "folder_selected", folder: folderPath },
      function (response) {
        if (chrome.runtime.lastError) {
          document.getElementById("errorMsg").textContent =
            "Could not save folder: " + chrome.runtime.lastError.message;
          document.getElementById("errorMsg").style.display = "block";
          return;
        }
        if (response && response.ok) {
          window.close();
        } else {
          document.getElementById("errorMsg").textContent =
            (response && response.detail) || "The folder could not be saved.";
          document.getElementById("errorMsg").style.display = "block";
        }
      }
    );
  });

  // Allow Enter key to submit.
  document.getElementById("folderPath").addEventListener("keydown", function (e) {
    if (e.key === "Enter") {
      document.getElementById("saveBtn").click();
    }
  });
})();
