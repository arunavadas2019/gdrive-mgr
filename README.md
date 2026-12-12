# Google Drive Manager (Local Web App)

A local-only Flask web application for connecting **multiple Google Drive accounts** (read-only), browsing folders interactively, opening or downloading individual files, searching across My Drive and Shared Drives, downloading recursive folder trees with skip-existing support, exporting Google Docs/Sheets/Slides/Drawings, and delivering job archives as ZIPs to your browser.

![Google Drive Manager UI showing the multi-account left sidebar, search and filter panel, folder breadcrumbs, and files table](screenshot-01.png)

---

## Features

- **Multi-Account Left Panel**: Add multiple Google Drive accounts, view all connected accounts in the left sidebar, click any account to connect and browse its Drive contents immediately, or disconnect/remove accounts.
- **Interactive Folder & File Browser**: Click any folder to open and browse its contents with a clickable breadcrumb trail; click any file to **Download**, **Open in Browser**, or **Open in Drive**.
- **Search & Filtering**: Query by filename, full-text content, MIME type (`PDF`, `Image`, `Google Doc`, `Google Sheet`, `Google Slides`, `DOCX`, `XLSX`, `PPTX`, `Folder`, `Video`, `Audio`, `Archive`), parent folder ID, modified date, starred status, and Shared Drives, with pagination and automatic shortcut dereferencing.
- **Recursive Downloads & Native Exports**:
  - Binary files streamed in 8 MB chunks to `.part` files with atomic rename (`os.replace`).
  - Google Docs → `.docx`, Google Sheets → `.xlsx`, Google Slides → `.pptx`, Google Drawings → `.pdf`.
  - Breadth-first recursive folder tree reconstruction under `downloads/<job_id>/`.
- **Skip-Existing Manifest**: Tracks downloaded files (`file_id → {local_path, size, modifiedTime}`) in `downloads/.gdrive-index.json` to avoid redundant re-downloads.
- **Bulk Query Downloads & ZIP Streaming**: Download selected items or every item matching the active search query, monitor live job progress and logs, and download the job archive from `/api/jobs/<job_id>/zip`.

---

## Quick Start

### 1. Create a Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Set Up OAuth Credentials in Google Cloud Console

Before running the app, create a **Desktop app** OAuth client in [Google Cloud Console](https://console.cloud.google.com/) and save the downloaded file as `credentials.json` in the project root.

#### Step A — Create or Select a Project

1. Open [https://console.cloud.google.com/](https://console.cloud.google.com/) and sign in.
2. Click the project selector dropdown in the top navigation bar and click **New Project** (or select an existing project).
3. Enter a project name (for example, `gdrive-mgr`) and click **Create**.
4. Make sure the newly created project is selected in the top bar.

#### Step B — Enable the Google Drive API

1. In the left navigation menu, go to **APIs & Services → Library** (or search for `Google Drive API` in the top search bar).
2. Search for **Google Drive API**, open it, and click **Enable**.

#### Step C — Configure OAuth Consent Screen & Scopes

> Depending on your Cloud Console view, these settings appear under **Google Auth Platform** (**Overview / Branding / Audience / Data Access / Clients**) or **APIs & Services → OAuth consent screen**.

1. Go to **APIs & Services → OAuth consent screen** (or **Google Auth Platform → Branding / Overview** and click **Get Started**).
2. Fill in the app details:
   - **App name**: `Google Drive Manager` (or `gdrive-web-app`)
   - **User support email**: Select your Google email address.
   - **Audience / User type**: Choose **External** (choose **Internal** only if all accounts belong to the same Google Workspace organization).
   - **Developer contact email**: Enter your email address, then save/continue.
3. Add the Drive read-only scope under **Data Access → Add or remove scopes** (or the **Scopes** step):
   - Add `https://www.googleapis.com/auth/drive.readonly`
   - Save and update.

#### Step D — Add Test Users (Important for Multiple Accounts)

While your OAuth app's publishing status is **Testing**, Google only permits explicitly listed accounts to sign in:

1. Open **Google Auth Platform → Audience** (or **APIs & Services → OAuth consent screen → Test users**).
2. Under **Test users**, click **+ Add users**.
3. Enter **every Google account email address** you plan to connect in this app (e.g., personal Gmail, secondary Drive accounts) and click **Save**.

> If you skip adding a secondary email here, signing into that account will fail with `Error 403: access_denied` ("App has not completed the Google verification process").

#### Step E — Create a Desktop App OAuth Client & Download `credentials.json`

1. Go to **APIs & Services → Credentials** (or **Google Auth Platform → Clients**).
2. Click **+ Create Credentials → OAuth client ID** (or **+ Create client**).
3. For **Application type**, select **Desktop app** (no manual redirect URI setup is needed — Google allows loopback `127.0.0.1` callbacks on any ephemeral port for Desktop apps).
4. Enter a name (for example, `gdrive-mgr-desktop`) and click **Create**.
5. In the confirmation dialog (or from the Clients/Credentials list), click **Download JSON**.
6. Rename the downloaded file to `credentials.json` and place it in the project root:
   ```text
   f:\code\gdrive-mgr\credentials.json
   ```

### 3. Run the Application

```powershell
python run.py
```

Or use Waitress WSGI server:

```powershell
python run.py --waitress
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in your browser.

---

## Using the App

1. **Add Accounts**: Click **+ Add Google Drive Account** in the left **Accounts** panel. Your browser opens Google's account chooser (`select_account consent`) so you can pick and authorize any Google account.
2. **Switch Accounts**: Click any account in the left **Accounts** panel to connect to that account and immediately load its **My Drive** contents.
3. **Browse Folders**: Click any folder name (or its **Open** button) to view that folder's contents and navigate back via the breadcrumb bar.
4. **Open or Download a File**: Click any file name to open the action dialog (**Download File**, **Open in Browser**, or **Open in Drive ↗**), or use the row action buttons directly.
5. **Bulk Download & ZIP**: Check specific files/folders and click **Download Selected**, or click **Download All Matching Query**. Once finished, click **Download ZIP** to stream the archive to your browser (files are also retained on disk under `downloads/<job_id>/`).

---

## How Multiple Accounts & Credential Files Are Managed

The app separates the single **OAuth application secret** from **per-account user tokens**:

1. **Shared OAuth Client Secret (`credentials.json`)**:
   - One Desktop App `credentials.json` file in the project root (`config.CLIENT_SECRETS_FILE`) identifies this local app to Google OAuth and is reused across all accounts you connect.
   - The local OAuth callback server binds to an ephemeral loopback port (`OAUTH_PORT = 0` in `config.py`) so it never collides with Flask running on port `8765`.
   - `add_account()` passes `prompt='select_account consent'` and `access_type='offline'` so adding a new account always prompts Google's account picker and receives a refresh token.

2. **Per-Account Token Files (`tokens/`)**:
   - Every authorized Google account gets its own token file at `tokens/<account_id>.json` (for example, `tokens/bukaidas80_e698d3c5.json`), storing its own access token and refresh token.
   - `account_id` is deterministically derived from the account's email/permission ID (`<sanitized_prefix>_<sha256_prefix>`), so re-authorizing the same account updates its existing token file instead of creating duplicates.
   - `tokens/accounts.json` (`config.ACCOUNTS_INDEX_FILE`) acts as the registry:
     - `active_account_id`: ID of the currently selected account.
     - `accounts`: Map of `account_id` → `{id, display_name, email, photo_link, label, token_file, added_at}`.
   - Whenever an account's access token expires and refreshes, the updated token is saved atomically back to that account's own `tokens/<account_id>.json`.

3. **Switching, Removing & Running Downloads**:
   - **Switching**: `POST /api/accounts/<account_id>/select` validates/refreshes that account's token file and updates `active_account_id` in `tokens/accounts.json`.
   - **Removing**: Clicking `✕` (`DELETE /api/accounts/<account_id>`) or **Disconnect Active** (`/logout`) deletes that account's `tokens/<account_id>.json` file, removes its entry from `tokens/accounts.json`, and switches `active_account_id` to the next available account (if any).
   - **In-flight downloads**: Each background download job captures the `Credentials` object of the account active when the job started, so switching accounts in the left panel does not disrupt an ongoing download.

4. **Legacy `token.json` Migration**:
   - If a root `token.json` exists from a previous single-account setup and `tokens/accounts.json` is empty, the app automatically migrates it into `tokens/<account_id>.json` and registers it in `tokens/accounts.json`.

5. **Security & `.gitignore`**:
   - `credentials.json`, `token.json`, and `tokens/` are all listed in `.gitignore` and must never be committed to version control.

---

## Troubleshooting

- **`credentials.json not found`**: Ensure you downloaded the **Desktop app** OAuth Client JSON from Google Cloud Console and saved it as `credentials.json` in `f:\code\gdrive-mgr\`.
- **`Error 403: access_denied` when adding an account**: Add that Google account's email under **Google Auth Platform → Audience → Test users** in Google Cloud Console while the app is in **Testing** mode.
- **`invalid_grant` / expired or revoked token**: Remove the affected account using the `✕` button in the left panel and re-add it via **+ Add Google Drive Account**.
- **Shared Drive files missing**: Make sure **Shared Drives** is checked in the top bar (the backend passes `supportsAllDrives=True` and `includeItemsFromAllDrives=True`).

---

## Project Layout

```text
gdrive-mgr/
├── config.py                  # App, OAuth, token paths, retry, export MIME, and download settings
├── run.py                     # CLI / Flask / Waitress entrypoint (127.0.0.1:8765)
├── requirements.txt
├── credentials.json           # Google Cloud Desktop App OAuth client secret (user-provided, gitignored)
├── tokens/                    # Auto-managed per-account OAuth tokens (gitignored)
│   ├── accounts.json          # Multi-account registry + active_account_id
│   └── <account_id>.json      # Cached access/refresh token for each connected account
├── downloads/
│   └── .gdrive-index.json     # Skip-existing manifest (file_id -> path, size, modifiedTime)
├── app/
│   ├── __init__.py            # Flask app factory
│   ├── auth.py                # Multi-account OAuth flow, registry, token cache/refresh
│   ├── drive.py               # Drive v3 service builder + exponential backoff retries
│   ├── search.py              # Query builder, pagination, shortcut deref, bulk ID resolver
│   ├── download.py            # ThreadPoolExecutor job runner, BFS recursion, export, streaming, manifest
│   ├── routes.py              # Web UI & JSON/streaming/ZIP API endpoints
│   └── service.py             # Compatibility service wrapper
├── templates/
│   └── index.html             # Multi-account sidebar + search, browse, download & progress UI
├── static/
│   ├── app.css
│   └── browser.js
└── tests/
    └── test_gdrive_app.py     # Unit tests for search, retry, download, streaming, and multi-account auth
```

## API Endpoints

- `GET /` — Main web interface
- `GET /login` — Starts Desktop App OAuth account-chooser flow and redirects to `/`
- `GET /logout` — Disconnects the active account (or `?account_id=...`) and redirects to `/`
- `GET /api/auth/status` — Returns `{authenticated, has_credentials, active_account_id, active_account}`
- `GET /api/accounts` — Lists all saved accounts and the active account
- `POST /api/accounts/add` — Runs OAuth account-chooser flow to add/connect an account
- `POST /api/accounts/<account_id>/select` — Switches the active Google Drive account
- `DELETE /api/accounts/<account_id>` — Removes an account and deletes its token file
- `GET|POST /api/search` — Search Drive files with filters & pagination
- `GET /api/files/<file_id>/download` — Stream or export a single file (`?inline=1` for browser open)
- `POST /api/download` — Start async job from `{file_ids, folder_ids}` or `{query}`
- `GET /api/jobs/<job_id>` — Poll live job progress, counts, errors, and logs
- `GET /api/jobs/<job_id>/zip` — Stream ZIP archive for completed job
