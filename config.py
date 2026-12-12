"""Google Drive Web App Configuration."""

import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Server Configuration
HOST = '127.0.0.1'
PORT = 8765

# OAuth Configuration
SCOPES = [
    'https://www.googleapis.com/auth/drive.readonly',
]

# OAuth client secrets path (never commit this!)
CLIENT_SECRETS_FILE = os.path.join(BASE_DIR, 'credentials.json')

# Token files (auto-generated, never commit)
TOKEN_FILE = os.path.join(BASE_DIR, 'token.json')
TOKENS_DIR = os.path.join(BASE_DIR, 'tokens')
ACCOUNTS_INDEX_FILE = os.path.join(TOKENS_DIR, 'accounts.json')

# Server port for OAuth callback (0 = ephemeral port to avoid conflict with Flask)
OAUTH_PORT = 0

# Base URL for the local web app
BASE_URL = f'http://{HOST}:{PORT}'

# API Configuration
API_VERSION = 'v3'
ENABLE_SHARED_DRIVE_SUPPORT = True
INCLUDE_ITEMS_FROM_ALL_DRIVES = True
SUPPORTS_ALL_DRIVES = True

# Retry / Backoff Configuration
RETRY_MAX_ATTEMPTS = 5
RETRY_BASE_DELAY = 1.0
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}

# Download Configuration
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB chunks for media download
MAX_WORKERS = 4
SKIP_EXISTING_CHECK = True

# Export MIME Mapping (Google native files to standard formats)
EXPORT_MIME_MAP = {
    'application/vnd.google-apps.document':
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.google-apps.spreadsheet':
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.google-apps.presentation':
        'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'application/vnd.google-apps.drawing':
        'application/pdf',
}

EXPORT_EXTENSION_MAP = {
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
    'application/pdf': '.pdf',
}

# Download root directory and manifest
DOWNLOADS_ROOT = os.path.join(BASE_DIR, 'downloads')
MANIFEST_FILE = os.path.join(DOWNLOADS_ROOT, '.gdrive-index.json')
