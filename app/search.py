"""Google Drive File Search, Query Builder, Pagination, and Shortcut Dereferencing."""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import config
from app.drive import drive_execute, drive_list_kwargs

SEARCH_FIELDS = (
    'nextPageToken, '
    'files(id,name,mimeType,size,modifiedTime,parents,webViewLink,starred,shortcutDetails)'
)
FILE_FIELDS = 'id,name,mimeType,size,modifiedTime,parents,webViewLink,starred,shortcutDetails'

MIME_TYPE_FILTERS: Dict[str, Any] = {
    'pdf': {'op': '=', 'value': 'application/pdf'},
    'image': {'op': 'contains', 'value': 'image/'},
    'doc': {'op': '=', 'value': 'application/vnd.google-apps.document'},
    'docx': {
        'op': '=',
        'value': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    },
    'sheet': {'op': '=', 'value': 'application/vnd.google-apps.spreadsheet'},
    'xlsx': {
        'op': '=',
        'value': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    },
    'slides': {'op': '=', 'value': 'application/vnd.google-apps.presentation'},
    'pptx': {
        'op': '=',
        'value': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    },
    'drawing': {'op': '=', 'value': 'application/vnd.google-apps.drawing'},
    'folder': {'op': '=', 'value': 'application/vnd.google-apps.folder'},
    'video': {'op': 'contains', 'value': 'video/'},
    'audio': {'op': 'contains', 'value': 'audio/'},
    'archive': {
        'op': 'in',
        'values': [
            'application/zip',
            'application/x-zip-compressed',
            'application/x-tar',
            'application/gzip',
            'application/x-7z-compressed',
        ],
    },
}


def _escape_q_literal(value: str) -> str:
    """Escape a string for single-quoted Google Drive query literals."""
    return value.replace('\\', '\\\\').replace("'", "\\'")


def _normalize_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ('true', '1', 'yes'):
            return True
        if lowered in ('false', '0', 'no'):
            return False
    return None


def _build_mime_clause(mime_type: str) -> Optional[str]:
    """Build a Drive query clause for a shorthand label or raw MIME type."""
    if not mime_type:
        return None

    raw = mime_type.strip()
    if not raw or raw.lower() == 'all':
        return None

    spec = MIME_TYPE_FILTERS.get(raw.lower())
    if spec:
        op = spec['op']
        if op == '=':
            return f"mimeType = '{_escape_q_literal(spec['value'])}'"
        if op == 'contains':
            return f"mimeType contains '{_escape_q_literal(spec['value'])}'"
        if op == 'in':
            clauses = [f"mimeType = '{_escape_q_literal(v)}'" for v in spec['values']]
            return '(' + ' or '.join(clauses) + ')'

    if raw.endswith('/*'):
        prefix = raw[:-1]
        return f"mimeType contains '{_escape_q_literal(prefix)}'"

    return f"mimeType = '{_escape_q_literal(raw)}'"


def _format_modified_after(value: str) -> Optional[str]:
    """Parse an ISO date or timestamp into an RFC3339 UTC timestamp string."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        dt = datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
        return dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        return None


def build_search_query(params: Optional[Dict[str, Any]] = None) -> str:
    """Build a Google Drive API v3 `q` query string from search parameters."""
    params = params or {}
    q_parts: List[str] = ['trashed = false']

    q_text = (params.get('q') or '').strip()
    full_text = bool(_normalize_bool(params.get('full_text')))
    exact_name = bool(_normalize_bool(params.get('exact_name')))
    mime_type = (params.get('mime_type') or params.get('type') or '').strip()
    folder_id = (params.get('folder_id') or '').strip()
    modified_after = (params.get('modified_after') or '').strip()
    starred = _normalize_bool(params.get('starred'))
    owned_by_me = _normalize_bool(params.get('owned_by_me'))

    if q_text:
        escaped = _escape_q_literal(q_text)
        if exact_name:
            name_clause = f"name = '{escaped}'"
        else:
            name_clause = f"name contains '{escaped}'"

        if full_text:
            q_parts.append(f"({name_clause} or fullText contains '{escaped}')")
        else:
            q_parts.append(name_clause)

    mime_clause = _build_mime_clause(mime_type)
    if mime_clause:
        q_parts.append(mime_clause)

    if folder_id:
        q_parts.append(f"'{_escape_q_literal(folder_id)}' in parents")

    formatted_time = _format_modified_after(modified_after)
    if formatted_time:
        q_parts.append(f"modifiedTime > '{formatted_time}'")

    if starred is True:
        q_parts.append('starred = true')
    elif starred is False:
        q_parts.append('starred = false')

    if owned_by_me is True:
        q_parts.append("'me' in owners")

    return ' and '.join(q_parts)


def dereference_shortcut(file_obj: Dict[str, Any], service) -> Dict[str, Any]:
    """Resolve a Drive shortcut to its target file metadata when possible."""
    shortcut = file_obj.get('shortcutDetails')
    if not shortcut or not shortcut.get('targetId'):
        return file_obj

    target_id = shortcut['targetId']
    try:
        target = drive_execute(
            service.files().get(
                fileId=target_id,
                fields=FILE_FIELDS,
                supportsAllDrives=True,
            )
        )
        is_folder = target.get('mimeType') == 'application/vnd.google-apps.folder'
        merged = {
            **target,
            'isShortcut': True,
            'shortcutId': file_obj.get('id'),
            'shortcutName': file_obj.get('name'),
            'type': 'shortcut',
            'name': f"{file_obj.get('name', target.get('name', target_id))} (folder)"
            if is_folder
            else file_obj.get('name', target.get('name', target_id)),
        }
        return merged
    except Exception as exc:
        return {
            **file_obj,
            'isShortcut': True,
            'shortcutError': str(exc),
        }


def _enrich_file_item(file_obj: Dict[str, Any]) -> Dict[str, Any]:
    """Attach display-friendly fields to a file metadata dictionary."""
    mime_type = file_obj.get('mimeType', '')
    is_folder = mime_type == 'application/vnd.google-apps.folder'
    is_google_doc = mime_type.startswith('application/vnd.google-apps.') and not is_folder
    raw_size = file_obj.get('size')
    size_bytes = int(raw_size) if raw_size is not None and str(raw_size).isdigit() else None

    return {
        **file_obj,
        'isFolder': is_folder,
        'isExportable': mime_type in config.EXPORT_MIME_MAP,
        'isGoogleNative': is_google_doc,
        'sizeDisplay': get_file_size_display(size_bytes),
        'modifiedDisplay': format_modified_time(file_obj.get('modifiedTime')),
        'typeLabel': get_mime_type_label(mime_type),
    }


def search_files_by_id(file_ids: List[str], service, with_shortcuts: bool = True) -> List[Dict[str, Any]]:
    """Fetch metadata for an explicit list of Drive file IDs."""
    results: List[Dict[str, Any]] = []
    for fid in file_ids:
        item = drive_execute(
            service.files().get(
                fileId=fid,
                fields=FILE_FIELDS,
                supportsAllDrives=True,
            )
        )
        if with_shortcuts and item.get('shortcutDetails'):
            item = dereference_shortcut(item, service)
        results.append(_enrich_file_item(item))
    return results


def search_files_by_query(
    params: Optional[Dict[str, Any]],
    service,
    page_token: Optional[str] = None,
    page_size: int = 100,
    dereference_shortcuts: bool = True,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Execute a paginated Google Drive file search."""
    params = params or {}
    query_string = build_search_query(params)
    shared_drive = _normalize_bool(params.get('shared_drive'))
    if shared_drive is None:
        shared_drive = config.ENABLE_SHARED_DRIVE_SUPPORT

    clamped_size = max(1, min(int(page_size or 100), 1000))
    list_kwargs = drive_list_kwargs(shared_drive=shared_drive)

    request_kwargs: Dict[str, Any] = {
        'q': query_string,
        'fields': SEARCH_FIELDS,
        'pageSize': clamped_size,
        'orderBy': 'folder,modifiedTime desc',
        **list_kwargs,
    }
    if page_token:
        request_kwargs['pageToken'] = page_token

    response = drive_execute(service.files().list(**request_kwargs))
    raw_files = response.get('files', [])
    next_token = response.get('nextPageToken')

    processed: List[Dict[str, Any]] = []
    for item in raw_files:
        if dereference_shortcuts and item.get('shortcutDetails'):
            item = dereference_shortcut(item, service)
        processed.append(_enrich_file_item(item))

    return processed, next_token


def resolve_all_matching_ids(
    params: Optional[Dict[str, Any]],
    service,
    max_items: int = 5000,
) -> Tuple[List[str], List[str]]:
    """Resolve all file IDs and folder IDs matching a search query across pages."""
    file_ids: List[str] = []
    folder_ids: List[str] = []
    seen: set = set()
    page_token: Optional[str] = None

    while len(seen) < max_items:
        items, page_token = search_files_by_query(
            params,
            service,
            page_token=page_token,
            page_size=200,
            dereference_shortcuts=True,
        )
        for item in items:
            fid = item.get('id')
            if not fid or fid in seen:
                continue
            seen.add(fid)
            if item.get('mimeType') == 'application/vnd.google-apps.folder':
                folder_ids.append(fid)
            else:
                file_ids.append(fid)
            if len(seen) >= max_items:
                break

        if not page_token:
            break

    return file_ids, folder_ids


# ==================== UTILITY FUNCTIONS ====================

def get_mime_type_label(mime_type: str) -> str:
    """Return a concise human-readable label for a Drive MIME type."""
    labels = {
        'application/vnd.google-apps.folder': 'Folder',
        'application/vnd.google-apps.document': 'Google Doc',
        'application/vnd.google-apps.spreadsheet': 'Google Sheet',
        'application/vnd.google-apps.presentation': 'Google Slides',
        'application/vnd.google-apps.drawing': 'Google Drawing',
        'application/vnd.google-apps.shortcut': 'Shortcut',
        'application/pdf': 'PDF',
        'application/zip': 'ZIP',
        'application/x-zip-compressed': 'ZIP',
    }
    if mime_type in labels:
        return labels[mime_type]
    if mime_type.startswith('image/'):
        return 'Image'
    if mime_type.startswith('video/'):
        return 'Video'
    if mime_type.startswith('audio/'):
        return 'Audio'
    if mime_type.startswith('text/'):
        return 'Text'
    return mime_type.split('/')[-1] if '/' in mime_type else (mime_type or 'File')


def get_file_size_display(size_bytes: Optional[int]) -> str:
    """Human-readable file size."""
    if size_bytes is None or size_bytes <= 0:
        return '—'

    units = ['B', 'KB', 'MB', 'GB', 'TB']
    unit_index = 0
    size = float(size_bytes)

    while size >= 1024 and unit_index < len(units) - 1:
        size /= 1024
        unit_index += 1

    if unit_index == 0:
        return f'{int(size)} B'
    return f'{size:.1f} {units[unit_index]}'


def format_modified_time(timestamp: Optional[str]) -> str:
    """Format modified timestamp for display."""
    if not timestamp:
        return '—'

    try:
        dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        return dt.strftime('%Y-%m-%d %H:%M')
    except (ValueError, AttributeError):
        return str(timestamp)
