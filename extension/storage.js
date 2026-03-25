/* storage.js — Shared chrome.storage.local helpers for dashboard state.
 *
 * Plain-JS global module loaded directly by extension pages/service worker.
 */

(function () {
  "use strict";

  var globalScope = typeof globalThis !== "undefined" ? globalThis : window;

  var StorageKeys = {
    JOBS: "ytc_jobs",
    ACTIVE_ID: "ytc_active_id",
    OUTPUT_FOLDER: "ytc_output_folder",
  };

  var DEFAULT_JOBS = [];
  var DEFAULT_NULL = null;
  var MAX_JOBS = 200;

  function hasChromeStorage() {
    return !!(typeof chrome !== "undefined" && chrome.storage && chrome.storage.local);
  }

  function cloneJobs(value) {
    return Array.isArray(value) ? value.slice() : DEFAULT_JOBS.slice();
  }

  function readValue(key, fallback) {
    if (!hasChromeStorage()) {
      return Promise.resolve(fallback);
    }

    return new Promise(function (resolve) {
      chrome.storage.local.get(key, function (items) {
        if (chrome.runtime && chrome.runtime.lastError) {
          resolve(fallback);
          return;
        }

        var value = items && Object.prototype.hasOwnProperty.call(items, key)
          ? items[key]
          : fallback;

        if (key === StorageKeys.JOBS) {
          resolve(cloneJobs(value));
          return;
        }

        resolve(value == null ? fallback : value);
      });
    });
  }

  function writeValue(key, value) {
    if (!hasChromeStorage()) {
      return Promise.resolve();
    }

    var payload = {};
    payload[key] = value;

    return new Promise(function (resolve) {
      chrome.storage.local.set(payload, function () {
        resolve();
      });
    });
  }

  function readJobs() {
    return readValue(StorageKeys.JOBS, DEFAULT_JOBS);
  }

  function writeJobs(records) {
    var nextJobs = cloneJobs(records).slice(0, MAX_JOBS);
    return writeValue(StorageKeys.JOBS, nextJobs);
  }

  function readActiveId() {
    return readValue(StorageKeys.ACTIVE_ID, DEFAULT_NULL);
  }

  function writeActiveId(id) {
    return writeValue(StorageKeys.ACTIVE_ID, id == null ? null : id);
  }

  function readOutputFolder() {
    return readValue(StorageKeys.OUTPUT_FOLDER, DEFAULT_NULL);
  }

  function writeOutputFolder(path) {
    return writeValue(StorageKeys.OUTPUT_FOLDER, path == null ? null : path);
  }

  function readStorageSnapshot() {
    return Promise.all([readJobs(), readActiveId(), readOutputFolder()]).then(function (values) {
      return {
        jobs: values[0],
        activeId: values[1],
        outputFolder: values[2],
      };
    });
  }

  function subscribeStorage(callback) {
    if (!hasChromeStorage() || typeof callback !== "function") {
      return function () {};
    }

    function onChanged(changes, namespace) {
      if (namespace !== "local") {
        return;
      }

      var jobsChanged = Object.prototype.hasOwnProperty.call(changes, StorageKeys.JOBS);
      var activeChanged = Object.prototype.hasOwnProperty.call(changes, StorageKeys.ACTIVE_ID);
      var outputChanged = Object.prototype.hasOwnProperty.call(changes, StorageKeys.OUTPUT_FOLDER);

      if (!jobsChanged && !activeChanged && !outputChanged) {
        return;
      }

      readStorageSnapshot().then(function (snapshot) {
        callback(snapshot);
      });
    }

    chrome.storage.onChanged.addListener(onChanged);

    return function unsubscribeStorage() {
      chrome.storage.onChanged.removeListener(onChanged);
    };
  }

  globalScope.StorageKeys = StorageKeys;
  globalScope.readJobs = readJobs;
  globalScope.writeJobs = writeJobs;
  globalScope.readActiveId = readActiveId;
  globalScope.writeActiveId = writeActiveId;
  globalScope.readOutputFolder = readOutputFolder;
  globalScope.writeOutputFolder = writeOutputFolder;
  globalScope.subscribeStorage = subscribeStorage;
})();
