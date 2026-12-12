"""OAuth Authentication and Multi-Account Token Management."""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
import threading
from typing import Any, Dict, List, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

import config

_AUTH_LOCK = threading.Lock()


def _ensure_tokens_dir() -> None:
    os.makedirs(config.TOKENS_DIR, exist_ok=True)


def _make_account_id(identity: str) -> str:
    """Create a deterministic, URL- and filename-safe account ID."""
    prefix = re.sub(r'[^A-Za-z0-9_-]+', '_', identity.split('@')[0]).strip('_')[:24] or 'account'
    digest = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:8]
    return f'{prefix}_{digest}'


def _load_registry_unlocked() -> Dict[str, Any]:
    """Load accounts registry from ACCOUNTS_INDEX_FILE (caller holds _AUTH_LOCK)."""
    if not os.path.exists(config.ACCOUNTS_INDEX_FILE):
        return {'active_account_id': None, 'accounts': {}}
    try:
        with open(config.ACCOUNTS_INDEX_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {'active_account_id': None, 'accounts': {}}
        accounts = data.get('accounts') if isinstance(data.get('accounts'), dict) else {}
        return {
            'active_account_id': data.get('active_account_id'),
            'accounts': accounts,
        }
    except (OSError, json.JSONDecodeError):
        return {'active_account_id': None, 'accounts': {}}


def _save_registry_unlocked(registry: Dict[str, Any]) -> None:
    """Atomically persist accounts registry to ACCOUNTS_INDEX_FILE."""
    _ensure_tokens_dir()
    tmp_path = config.ACCOUNTS_INDEX_FILE + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(registry, f, indent=2)
    os.replace(tmp_path, config.ACCOUNTS_INDEX_FILE)


def _save_token_file(token_path: str, creds: Credentials) -> None:
    """Persist authorized OAuth credentials to a specific token file."""
    os.makedirs(os.path.dirname(token_path), exist_ok=True)
    tmp_path = token_path + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        f.write(creds.to_json())
    os.replace(tmp_path, token_path)


def _fetch_user_profile(creds: Credentials) -> Dict[str, str]:
    """Fetch Google Drive user displayName, emailAddress, photoLink, and permissionId."""
    try:
        service = build(
            'drive',
            config.API_VERSION,
            credentials=creds,
            cache_discovery=False,
        )
        about = service.about().get(
            fields='user(displayName,emailAddress,photoLink,permissionId)'
        ).execute()
        user = about.get('user', {}) if isinstance(about, dict) else {}
        return {
            'display_name': user.get('displayName') or user.get('emailAddress') or 'Google Drive Account',
            'email': user.get('emailAddress') or '',
            'photo_link': user.get('photoLink') or '',
            'permission_id': user.get('permissionId') or '',
        }
    except Exception:
        return {
            'display_name': 'Google Drive Account',
            'email': '',
            'photo_link': '',
            'permission_id': '',
        }


def _migrate_legacy_token_unlocked(registry: Dict[str, Any]) -> Dict[str, Any]:
    """Import legacy root `token.json` into multi-account registry if present."""
    if registry['accounts'] or not os.path.exists(config.TOKEN_FILE):
        return registry

    try:
        creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, config.SCOPES)
    except Exception:
        return registry

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            pass

    profile = _fetch_user_profile(creds) if creds and creds.valid else {
        'display_name': 'Primary Account',
        'email': '',
        'photo_link': '',
        'permission_id': '',
    }
    identity = profile['email'] or profile['permission_id'] or 'primary_account'
    account_id = _make_account_id(identity)
    token_path = os.path.join(config.TOKENS_DIR, f'{account_id}.json')
    _save_token_file(token_path, creds)

    registry['accounts'][account_id] = {
        'id': account_id,
        'display_name': profile['display_name'],
        'email': profile['email'],
        'photo_link': profile['photo_link'],
        'token_file': token_path,
        'added_at': datetime.now(timezone.utc).isoformat(),
    }
    registry['active_account_id'] = account_id
    _save_registry_unlocked(registry)
    return registry


def _get_registry() -> Dict[str, Any]:
    with _AUTH_LOCK:
        registry = _load_registry_unlocked()
        return _migrate_legacy_token_unlocked(registry)


def _load_account_credentials(token_path: str) -> Optional[Credentials]:
    """Load and refresh credentials from a token file without prompting."""
    if not token_path or not os.path.exists(token_path):
        return None
    try:
        creds = Credentials.from_authorized_user_file(token_path, config.SCOPES)
    except Exception:
        return None

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token_file(token_path, creds)
            return creds
        except Exception:
            return None

    return None


def list_accounts() -> List[Dict[str, Any]]:
    """Return all registered Google Drive accounts with active/validity status."""
    registry = _get_registry()
    active_id = registry.get('active_account_id')
    accounts_map = registry.get('accounts', {})

    result: List[Dict[str, Any]] = []
    for account_id, meta in accounts_map.items():
        token_file = meta.get('token_file') or os.path.join(config.TOKENS_DIR, f'{account_id}.json')
        has_token = os.path.exists(token_file)
        result.append({
            'id': account_id,
            'display_name': meta.get('display_name') or meta.get('email') or account_id,
            'email': meta.get('email') or '',
            'photo_link': meta.get('photo_link') or '',
            'label': meta.get('label') or '',
            'added_at': meta.get('added_at') or '',
            'active': account_id == active_id,
            'has_token': has_token,
        })

    result.sort(key=lambda item: (item.get('added_at') or '', item.get('email') or item['id']))
    return result


def get_active_account_id() -> Optional[str]:
    """Return the currently active account ID, if any."""
    registry = _get_registry()
    active_id = registry.get('active_account_id')
    if active_id and active_id in registry.get('accounts', {}):
        return active_id
    return None


def get_active_account() -> Optional[Dict[str, Any]]:
    """Return metadata for the currently active account, if any."""
    accounts = list_accounts()
    for acct in accounts:
        if acct['active']:
            return acct
    return None


def set_active_account(account_id: str) -> Dict[str, Any]:
    """Switch the active Google Drive account and verify its credentials."""
    with _AUTH_LOCK:
        registry = _load_registry_unlocked()
        registry = _migrate_legacy_token_unlocked(registry)
        accounts = registry.get('accounts', {})
        if account_id not in accounts:
            raise KeyError(f'Unknown account ID: {account_id}')

        meta = accounts[account_id]
        token_file = meta.get('token_file') or os.path.join(config.TOKENS_DIR, f'{account_id}.json')

    creds = _load_account_credentials(token_file)
    if creds is None:
        raise PermissionError(
            f'Stored credentials for "{meta.get("email") or account_id}" are expired or invalid. '
            'Please re-add the account.'
        )

    with _AUTH_LOCK:
        registry = _load_registry_unlocked()
        if account_id not in registry.get('accounts', {}):
            raise KeyError(f'Unknown account ID: {account_id}')
        registry['active_account_id'] = account_id
        _save_registry_unlocked(registry)

    return {
        'id': account_id,
        'display_name': meta.get('display_name') or meta.get('email') or account_id,
        'email': meta.get('email') or '',
        'photo_link': meta.get('photo_link') or '',
        'label': meta.get('label') or '',
        'active': True,
    }


def add_account(label: Optional[str] = None) -> Dict[str, Any]:
    """Run OAuth 2.0 flow with account chooser to add/refresh a Google Drive account."""
    if not os.path.exists(config.CLIENT_SECRETS_FILE):
        raise FileNotFoundError(
            f'OAuth client secrets file not found at {config.CLIENT_SECRETS_FILE}. '
            'Download your Desktop App credentials.json from Google Cloud Console.'
        )

    flow = InstalledAppFlow.from_client_secrets_file(
        config.CLIENT_SECRETS_FILE,
        config.SCOPES,
    )
    # Prompt account selection + consent so users can connect additional Google accounts.
    creds = flow.run_local_server(
        port=config.OAUTH_PORT,
        prompt='select_account consent',
        access_type='offline',
    )

    profile = _fetch_user_profile(creds)
    identity = profile['email'] or profile['permission_id'] or datetime.now(timezone.utc).isoformat()
    account_id = _make_account_id(identity)
    token_path = os.path.join(config.TOKENS_DIR, f'{account_id}.json')
    _save_token_file(token_path, creds)

    with _AUTH_LOCK:
        registry = _load_registry_unlocked()
        registry = _migrate_legacy_token_unlocked(registry)
        existing = registry['accounts'].get(account_id, {})
        registry['accounts'][account_id] = {
            'id': account_id,
            'display_name': profile['display_name'],
            'email': profile['email'],
            'photo_link': profile['photo_link'],
            'label': (label or existing.get('label') or '').strip(),
            'token_file': token_path,
            'added_at': existing.get('added_at') or datetime.now(timezone.utc).isoformat(),
        }
        registry['active_account_id'] = account_id
        _save_registry_unlocked(registry)

    return {
        'id': account_id,
        'display_name': profile['display_name'],
        'email': profile['email'],
        'photo_link': profile['photo_link'],
        'label': (label or '').strip(),
        'active': True,
    }


def remove_account(account_id: str) -> Optional[str]:
    """Remove an account and its cached token. Returns the new active_account_id."""
    with _AUTH_LOCK:
        registry = _load_registry_unlocked()
        accounts = registry.get('accounts', {})
        if account_id not in accounts:
            raise KeyError(f'Unknown account ID: {account_id}')

        meta = accounts.pop(account_id)
        token_file = meta.get('token_file')
        if token_file and os.path.exists(token_file):
            os.remove(token_file)

        if registry.get('active_account_id') == account_id:
            registry['active_account_id'] = next(iter(accounts), None)

        if not accounts and os.path.exists(config.TOKEN_FILE):
            os.remove(config.TOKEN_FILE)

        _save_registry_unlocked(registry)
        return registry.get('active_account_id')


def get_credentials(
    interactive: bool = False,
    account_id: Optional[str] = None,
) -> Optional[Credentials]:
    """Load, refresh, or optionally initiate OAuth 2.0 credentials for an account."""
    registry = _get_registry()
    target_id = account_id or registry.get('active_account_id')
    accounts = registry.get('accounts', {})

    if target_id and target_id in accounts:
        token_file = accounts[target_id].get('token_file') or os.path.join(
            config.TOKENS_DIR, f'{target_id}.json'
        )
        creds = _load_account_credentials(token_file)
        if creds is not None:
            return creds

    if not interactive:
        return None

    new_acct = add_account()
    return get_credentials(interactive=False, account_id=new_acct['id'])


def is_authenticated(account_id: Optional[str] = None) -> bool:
    """Return True if the active (or specified) account has valid/refreshable credentials."""
    return get_credentials(interactive=False, account_id=account_id) is not None


def get_oauth_service(interactive: bool = False, account_id: Optional[str] = None):
    """Build a Google Drive API service using OAuth credentials."""
    creds = get_credentials(interactive=interactive, account_id=account_id)
    if creds is None:
        raise PermissionError('Not authenticated with Google Drive. Please sign in.')
    return build(
        'drive',
        config.API_VERSION,
        credentials=creds,
        cache_discovery=False,
    )


def get_drive_service(interactive: bool = True, account_id: Optional[str] = None):
    """Backward-compatible helper to obtain an authenticated Drive service."""
    return get_oauth_service(interactive=interactive, account_id=account_id)


def logout(account_id: Optional[str] = None) -> bool:
    """Disconnect the specified or currently active account."""
    target_id = account_id or get_active_account_id()
    if target_id:
        try:
            remove_account(target_id)
            return True
        except KeyError:
            pass

    if os.path.exists(config.TOKEN_FILE):
        os.remove(config.TOKEN_FILE)
        return True
    return False
