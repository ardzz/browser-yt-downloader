# Browser YT Downloader

A local Chromium extension for saving **YouTube and YouTube Music** videos as **MP3** or **MP4** with a native Python backend, a queue-backed download manager, and a lightweight dashboard.

This project is built for **local desktop use on Windows**, not for Chrome Web Store distribution.

## Why this project exists

The extension keeps the browser experience simple:

- right-click a supported YouTube page or player
- choose **Download as MP3** or **Download as MP4**
- let the native host handle `yt-dlp` + `FFmpeg`
- track progress in the browser
- queue the next song without waiting for the current one to finish

## What you get

- **Context-menu downloads** on YouTube, YouTube Music, Shorts, and `youtu.be`
- **Native host integration** through Chrome/Chromium native messaging
- **MP3 and MP4 output** powered by `yt-dlp` and `FFmpeg`
- **Persistent queue and history** backed by `chrome.storage.local`
- **Toolbar popup** for active status and recent jobs
- **Dashboard page** for history, retry, open-folder, and clear-history actions
- **Automatic folder recovery** when your saved output folder disappears

## Requirements

Before you install anything, make sure your machine has:

- **Windows 10 or Windows 11**
- **Google Chrome or Chromium**
- **Python 3.11+** available as `python` on PATH
- **FFmpeg** available on PATH
- **yt-dlp** installed into the same Python environment the launcher will use

Install `yt-dlp` if needed:

```cmd
python -m pip install yt-dlp
```

Quick checks:

```cmd
python --version
python -m pip show yt-dlp
ffmpeg -version
```

## Installation tutorial

This is the shortest path from clone to first download.

### Step 1: load the unpacked extension

1. Open `chrome://extensions` or `chromium://extensions`.
2. Turn on **Developer mode**.
3. Click **Load unpacked**.
4. Select the `extension` folder from this project.
5. Copy the extension ID shown on the extension card. You will need it for native-host registration.

### Step 2: register the native host

From the project root, run:

```cmd
install.bat <your-extension-id>
```

If you omit the ID, the installer will prompt for it.

What the installer does:

- validates the extension ID
- generates a resolved native-host manifest under `native-host/generated/`
- registers that manifest for both Chrome and Chromium under **HKCU**
- resets first-run folder state so the next download can pick a folder cleanly

### Step 3: pin the extension

Pin the extension to the toolbar if you want quick access to the popup and dashboard.

### Step 4: do the first download

1. Open a supported YouTube or YouTube Music page.
2. Right-click the page or player.
3. Choose **Download as MP3** or **Download as MP4**.
4. On first use, a folder-selection tab opens.
5. Enter an absolute Windows path such as:

```text
C:\Users\YourName\Downloads\Music
```

6. Save the folder.
7. The download starts and progress notifications appear.

## How to use it

### Start a download

- Right-click a supported YouTube page or video
- choose MP3 or MP4
- watch progress through browser notifications

### Queue another song

You do **not** need to wait for the current item to finish.

- trigger another download while one is already active
- the new item is stored as **queued**
- it starts automatically when the active item completes or fails

### Open the popup

The toolbar popup shows:

- current active download
- recent history
- a shortcut to the full dashboard

### Open the dashboard

The dashboard gives you:

- full download history
- queue visibility
- **Retry** for completed or failed jobs
- **Open Folder** for completed jobs with a recorded output path
- **Clear History** for terminal records only

## Supported behavior

### Supported URLs

- `youtube.com`
- `m.youtube.com`
- `music.youtube.com`
- `youtu.be`
- YouTube Shorts URLs

### Supported output modes

- **MP3**: audio extraction through FFmpeg
- **MP4**: merged best video + audio output

### Queue behavior

- one host job runs at a time
- new jobs can be queued while another job is active
- failed items are recorded in history
- the queue continues automatically after a failure

## Current limits

This repository intentionally does **not** do the following yet:

- cancel an active download
- reorder the queue
- pause / resume jobs
- expand playlists into multiple items
- expose a quality picker
- publish to the Chrome Web Store

## Troubleshooting

### “Cannot reach native host”

Usually means one of these:

- `install.bat` was not run
- the wrong extension ID was registered
- the project folder moved after installation
- `python` is not available from PATH

Fix:

```cmd
uninstall.bat
install.bat <your-extension-id>
```

### “yt-dlp is not installed”

Install it into the Python environment used by `python`:

```cmd
python -m pip install yt-dlp
```

### “FFmpeg is not installed”

Install FFmpeg and make sure `ffmpeg` resolves from PATH:

```cmd
ffmpeg -version
```

### The saved folder was deleted

That is expected to trigger recovery.

What happens next:

- the current request pauses at the folder gate
- the extension opens the folder-selection page again
- you save a new valid folder
- the pending download resumes

### The project folder moved

If the repo path changes, the generated native-host manifest path in the registry becomes stale.

Fix it like this:

```cmd
uninstall.bat
install.bat <your-extension-id>
```

## Uninstall

From the project root:

```cmd
uninstall.bat
```

This removes:

- Chrome HKCU native-host registration
- Chromium HKCU native-host registration
- generated native-host manifest under `native-host/generated/`

Then remove the unpacked extension from `chrome://extensions`.

## Project layout

```text
extension/     MV3 extension UI and background worker
host/          Python native host logic
native-host/   manifest template and launcher wrapper
tests/         unit, integration, and browser smoke tests
```

## Notes

- This is a **local desktop tool**, not an official YouTube product.
- Use it responsibly and in line with the rules and laws that apply to your environment.
