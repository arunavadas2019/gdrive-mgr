# Google Drive Python Web App Plan
## Local Flask web app with OAuth + Search + Recursive Download + Export + Skip-existing

**Status**: Ready for implementation  
**Date**: Sat Dec 12, 2026  

---

## Overview

A local-only Flask web application that provides:
- **Authentication**: OAuth 2.0 "Desktop app" flow (personal Google account, read-only scope)
- **Search**: Query files by name, content (full-text), MIME type, folder, modified date, starred, shared drives
- **Download**: Recursive folder trees, binary files + Google Docs/Sheets/Ppt export, skip already-downloaded files
- **Bulk operations**: Download all files matching a search query in one job
- **Delivery**: Server-side output in `downloads/` folder with live progress polling + ZIP delivery to browser

**Local port**: `http://127.0.0.1:8765`  
**Output root**: `downloads/`  

---

## Dependencies (`requirements.txt`)
```txt
Flask>=3.0
google-api-python-client>=2.0
google-auth-oauthlib>=1.0
google-auth-httplib2>=0.1
rich>=13.7  # colored CLI logs (optional)
zipfile >=6.0
waitress>=4.0  # optional, more stable local server than Flask dev server
```

---

## Project Structure

```
gdrive-app/
├── requirements.txt
├── .gitignore
├── config.py
├── run.py                    # launches Flask + OAuth local server
├── credentials.json          # OAuth client secret, from Google Cloud (never commit)
├── token.json                # created after login (never commit)
├── downloads/                # server-side output root (create empty folder)
│   └── .gdrive-index.json    # manifest: file_id → path,size,modifiedTime
├── app/
│   ├── __init__.py
│   ├── auth.py               # OAuth flow + token cache/refresh, /login, /logout
│   ├── drive.py              # service builder, retry/backoff on 429/5xx/503
│   ├── search.py             # filter → q string, pagination, shortcut deref
│   ├── download.py           # job runner: recursion, media/export, .part+rename
│   ├── routes.py             # page + API endpoints
│   ├── manifest.json         # skip-existing manifest (synced from drive)
│   └── browser.js            # static JS for UI polling + ZIP streaming
├── templates/
│   └── index.html            # single-page search/browse results + download panel
├── static/
│   ├── app.css
│   └── browser.js
└── README.md
```

---

## 1. Authentication (`app/auth.py`)

### OAuth Flow (Desktop App — no redirect URI setup needed)
- Uses `google.auth.transport.requests.Request` + `InstalledAppFlow.from_client_secrets_file()`
- First run: opens browser → Google consent → returns to local port → token saved to `token.json`
- Subsequent runs: loads cached token, auto-refresh on 401/500/502/503 (handled by auth library)
- Logout: deletes `token.json`, clears OAuth cache

### Code snippet
```python
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

def get_drive_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=8765, auth_req=None)  # port passed by callback
    return build('drive', 'v3', credentials=creds, discoveryService=False)
```

---

## 2. Search (`app/search.py`)

### Query Parameters (passed to `/api/search`)
- `q`: string filter (e.g., "invoice 2025")
- `full_text`: boolean — search file content
- `mime_type`: PDF, image, DOC, XLSX, PPTX, folder, video, audio, archive
- `folder_id`: restrict to a specific folder (or null for root)
- `modified_after`: ISO timestamp string
- `starred`: true/false/null
- `shared_drive`: true/false
- `page_token`, `page_size`: pagination

### q String Builder Rules
1. Name: `name contains '<q>'` or `name = '<q>'` (exact match)
2. Full text: `fullText contains '<q>'`
3. MIME type: `mimeType = '…'` or `mimeType contains 'image/'` or `mimeType contains 'application/vnd.google-apps.folder'`
4. Type shortcut: `kind = 'shortcut#google-drive-app'` and then `name`, `shortName`
5. Owner: `ownedByMe = true` (optional)
6. Shared drive: `shared` for non-personal shared drives
7. Modified time: `modifiedTime > '2025-01-01T00:00:00Z'`
8. Starred: `starred = true`
9. Always: `trashed = false`
10. Folder restriction: `'<folder_id>' in parents`

### Shortcut Dereferencing (after list, before returning)
```python
if file.get('shortcutDetails'):
    target_file = search_files(file['shortcutDetails']['targetId'])
    return {'file': {**target_file, 'type': 'shortcut', 'name': file['name'] + ' (folder)'}}
```

### Pagination
- `files().list(q=..., fields='nextPageToken, files(id,name,mimeType,size,modifiedTime,parents,webViewLink)')`
- Loop while `items.get('nextPageToken')`

---

## 3. Download (`app/download.py`)

### Job Structure
- Each job has a `job_id` and processes work items asynchronously via `ThreadPoolExecutor(max_workers=4)`
- Items: `{file_ids: [...] | folder_ids: [...]}` from search or browse results

### Binary Files (get_media)
- Stream in chunks via `MediaIoBaseDownload(chunk_size=8*1024*1024)` to `.part` file
- On success, atomic rename: move `.part` → `.actual` and delete `.part`
- Track size + modifiedTime for skip-existing check

### Google Native Files (export)
- MIME map for export:
  ```python
  EXPORT_MIME = {
      'application/vnd.google-apps.document': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      'application/vnd.google-apps.spreadsheet': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      'application/vnd.google-apps.presentation': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
      'application/vnd.google-apps.drawing': 'application/pdf',
  }
  ```
- Call `files().export_media(fileId, mimeType=exported_mime)`

### Recursive Folders
- List children with `'<folder_id>' in parents` and breadth-first order
- Recreate directory tree under `downloads/<job-id>/<original-folder-name>/`
- Skip if folder empty or root of another download job (path-safety)

### Skip-existing Mechanism (`.gdrive-index.json`)
```python
MANIFEST = {
    '1BxY3z...': {'local_path': '…', 'size': 123456, 'modifiedTime': '2025-01-01T00:00:00Z'},
}
```
On every file download: check `file_id → {size, modifiedTime}` vs local file; if both match, skip.

### Atomic Rename & Path Safety
- Sanitize filenames: remove `<>:"/\|?*`, replace spaces with `_`
- Reserved names (CON, NUL, PRN, …) → `<filename>` prefix
- Verify final path stays under download root (no `..` escapes)
- Collision-safe: `original.docx (2).docx` if duplicates

### ZIP Delivery (server-side + browser)
- After job completes: build zip of `downloads/<job-id>/` to memory stream
- Stream zip to browser via `/api/jobs/<id>/zip` with Content-Disposition header
- Server keeps `downloads/<job-id>/` as permanent archive for inspection

---

## 4. API Endpoints (`app/routes.py`)

### Base
```python
app.run(host='127.0.0.1', port=8765, threaded=True)
```

### `GET /login`
- Triggers OAuth flow with `run_local_server(port=8765)` (port may differ; callback URL is hardcoded to `http://localhost:8765`)
- Redirects to `/` after auth succeeds

### `GET /logout`
- Delete `token.json`, clear OAuth cache, redirect to `/`

### `GET /`
- Render templates/index.html with OAuth status and filters panel

### `GET /api/search?q=...`
- Returns `{files: [], nextPageToken: null}` + job status for concurrent downloads
- Filters applied to `q` as described in search.py

### `POST /api/download`
- Input: `{file_ids: [...] | folder_ids: [...] | options: {export_format, skip_existing}}`
- Creates `job_id = uuid.uuid4().hex`, stores metadata in database or file, starts worker
- Returns `{job_id}` immediately

### `GET /api/jobs/<job_id>`
- Polls every 750ms: state (running/pending/completed/failed), total items, done, skipped, failed, errors array
- Includes bytes downloaded and current percentage

### `GET /api/jobs/<job_id>/zip`
- Streams zip of `downloads/<job_id>/` to browser with content header

---

## 5. UI (`templates/index.html` + `static/app.js`)

### Page Layout
- Top bar: OAuth status icon, shared-drive toggle, logout button
- Search panel: text input (q), full-text checkbox, MIME type dropdown, folder picker, modified-after date, starred toggle
- Results table: checkboxes, file icon by type, name, type label, size, modified timestamp, link column
- Download panel: bulk "Download all" or "Download selected", ZIP button after job completion
- Progress panel with polling interval and live log stream

### Client JS (`static/app.js`)
```javascript
// Search
fetch('/api/search?q=invoice&type=image&page_size=100')
  .then(r => r.json())
  .then(data => renderTable(data.files));

// Poll progress (every 750ms)
setInterval(() => {
  fetch(`/api/jobs/${jobId}`).then(r => r.json()).then(updateProgress);
}, 750);

// Download ZIP on completion
if (progressState.status === 'completed') {
  fetch(`/api/jobs/${jobId}/zip`).then(r => streamZipToBrowser(r));
}
```

---

## Key Design Decisions & Pitfalls

| Issue | Solution |
|-------|----------|
| Shared drives don't return results | Always use `includeItemsFromAllDrives=True`, `supportsAllDrives=True` everywhere |
| Google Docs/Sheets have no size | Show "—" in size column, export via MIME map |
| Shortcuts can't be downloaded directly | Dereference to target ID then download the real file/folder |
| File system mtimes differ between OSs | Use `.gdrive-index.json` manifest for skip logic, not direct comparison |
| Port conflicts with OAuth + Flask dev server | Pass `port=0` to OAuth callback, use 8765 for Flask |
| Windows reserved filenames | Sanitize and prefix `<filename>` |
| Path traversal attacks | Verify paths stay under download root |
| Large folder trees slow down UI | Stream ZIP via browser, not return full path tree |
| Job failures lose progress | Keep partial `.part` files as fallback, report errors + continue |

---

## Build Order (Implementation Sequence)

1. **Skeleton**: `requirements.txt`, `.gitignore`, empty folder structure, `config.py` constants
2. **Run server**: `run.py` with threaded Flask + OAuth callback handler
3. **Auth module**: token load/refresh + `/login`, `/logout` routes
4. **Drive service**: retry/backoff wrapper on 429/5xx/503/502
5. **Search module**: filter → q string builder, shortcut deref, pagination
6. **Test search**: POST to `/api/search`, verify results in browser UI
7. **Download job**: single-file media download + atomic rename
8. **Recursive folders**: add breadth-first traversal and directory tree reconstruction
9. **Skip-existing**: `.gdrive-index.json` logic, manifest update after each file
10. **Export MIME map**: native docs export via `export_media`
11. **ZIP delivery**: stream zip to browser on job completion
12. **Bulk by query**: server-side resolve search results into IDs before starting job
13. **Polish**: error surfaces, logging (`rich`), progress bar animation, ZIP button UX

---

## Google Cloud Setup (Manual Step)

### Enable API
1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project (e.g., `gdrive-api-python`)
3. Enable **Google Drive API** under "APIs & Services" → "Library"

### OAuth Consent Screen
1. Go to "Authentication" → "Consent screen"
2. Select "External" user type
3. Organization ID: leave blank (external)
4. User support email: your work email
5. App name: `gdrive-web-app`
6. Scopes: **Drive** (add `https://www.googleapis.com/auth/drive.readonly`)
7. Add test users (at least yourself to see results)

### OAuth Client ID
1. Go to "Credentials" → "Create credentials" → "OAuth client ID"
2. Application type: **Desktop app** (no redirect URI needed)
3. Client name: `gdrive-web-app`
4. Download the JSON file as `credentials.json` and place in project root

---

## Future Enhancements (Phase 2+)

- Parallel downloads with progress per job
- Resume from interrupted jobs via `.part` files
- GUI or web-based UI for easier selection
- Command-line interface (`gdrive-cli`) wrapper
- Background service for long-running jobs
- Upload support via `files().upload_media()`
- Permission management (share folder publicly)

---

## Final Checklist Before Coding

- [x] Local port: 8765
- [x] OAuth scope: `drive.readonly`
- [x] Skip-existing: `.gdrive-index.json` manifest
- [x] Export MIME map: doc→docx, sheet→xlsx, ppt→pptx, drawing→pdf
- [x] Path safety: sanitize filenames + root check
- [x] Shared drive support: `supportsAllDrives=True`, `includeItemsFromAllDrives=True`
- [x] Bulk by query: server-side ID resolution before job start
- [x] ZIP delivery: stream to browser on completion

---

**Ready to implement.** Switch to Build agent when ready to scaffold this app.
