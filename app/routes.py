"""Flask Routes for Google Drive Web App."""

from io import BytesIO
import os
import re
from urllib.parse import quote
import zipfile
from typing import Any, Dict, List, Set

from flask import Blueprint, Response, jsonify, redirect, render_template, request, send_file, stream_with_context, url_for

import config
from app.auth import (
    add_account,
    get_active_account,
    get_active_account_id,
    get_credentials,
    is_authenticated,
    list_accounts,
    logout as auth_logout,
    remove_account,
    set_active_account,
)
from app.download import (
    get_job,
    get_job_status,
    prepare_browser_file_stream,
    safe_join,
    start_download_job,
)
from app.drive import build_drive_service
from app.search import (
    build_search_query,
    resolve_all_matching_ids,
    search_files_by_id,
    search_files_by_query,
)

bp = Blueprint('main', __name__)

_DRIVE_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')


def _is_valid_drive_id(value: str) -> bool:
    return bool(_DRIVE_ID_RE.match(value))


def _require_drive_service():
    creds = get_credentials(interactive=False)
    if creds is None:
        return None
    return build_drive_service(creds)


# ==================== MAIN & AUTH ROUTES ====================


def _render_index(token_info: Dict[str, str], has_creds: bool, status_code: int = 200):
    accounts = list_accounts()
    active_account = get_active_account()
    return (
        render_template(
            'index.html',
            token_info=token_info,
            auth_enabled=True,
            has_credentials=has_creds,
            accounts=accounts,
            active_account=active_account,
        ),
        status_code,
    )


@bp.route('/')
def index():
    """Render main single-page web UI with OAuth status and accounts sidebar."""
    authenticated = is_authenticated()
    has_creds = os.path.exists(config.CLIENT_SECRETS_FILE)
    active_account = get_active_account()

    if authenticated:
        label = active_account['email'] or active_account['display_name'] if active_account else 'Google Drive'
        token_info = {
            'status': 'authenticated',
            'message': f'Signed in as {label}.',
        }
    elif not has_creds:
        token_info = {
            'status': 'not_authenticated',
            'message': (
                'credentials.json not found in project root. '
                'Download Desktop App OAuth credentials from Google Cloud Console first.'
            ),
        }
    else:
        token_info = {
            'status': 'not_authenticated',
            'message': 'Not authenticated. Add or select a Google Drive account from the left panel.',
        }

    return _render_index(token_info=token_info, has_creds=has_creds)


@bp.route('/login')
def login():
    """Initiate Desktop App OAuth 2.0 flow to add/connect an account and redirect home."""
    try:
        add_account()
        return redirect(url_for('main.index'))
    except FileNotFoundError as exc:
        return _render_index(
            token_info={'status': 'not_authenticated', 'message': str(exc)},
            has_creds=False,
            status_code=400,
        )
    except Exception as exc:
        return _render_index(
            token_info={'status': 'not_authenticated', 'message': f'OAuth login failed: {exc}'},
            has_creds=os.path.exists(config.CLIENT_SECRETS_FILE),
            status_code=500,
        )


@bp.route('/logout')
def logout():
    """Disconnect the specified or active OAuth account and redirect home."""
    account_id = request.args.get('account_id') or None
    auth_logout(account_id=account_id)
    return redirect(url_for('main.index'))


# ==================== API ROUTES ====================


@bp.route('/api/auth/status', methods=['GET'])
def api_auth_status():
    """Return current authentication, active account, and configuration status."""
    return jsonify({
        'authenticated': is_authenticated(),
        'has_credentials': os.path.exists(config.CLIENT_SECRETS_FILE),
        'active_account_id': get_active_account_id(),
        'active_account': get_active_account(),
    })


@bp.route('/api/accounts', methods=['GET'])
def api_list_accounts():
    """Return all saved Google Drive accounts and which one is active."""
    return jsonify({
        'accounts': list_accounts(),
        'active_account_id': get_active_account_id(),
        'active_account': get_active_account(),
        'authenticated': is_authenticated(),
        'has_credentials': os.path.exists(config.CLIENT_SECRETS_FILE),
    })


@bp.route('/api/accounts/add', methods=['POST'])
def api_add_account():
    """Launch OAuth account chooser flow and register a new Google Drive account."""
    data = request.get_json(silent=True) or {}
    label = data.get('label') if isinstance(data, dict) else None
    try:
        account = add_account(label=label)
        return jsonify({
            'account': account,
            'accounts': list_accounts(),
            'active_account_id': get_active_account_id(),
            'authenticated': True,
        }), 201
    except FileNotFoundError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': f'Failed to add Google Drive account: {exc}'}), 500


@bp.route('/api/accounts/<account_id>/select', methods=['POST'])
def api_select_account(account_id: str):
    """Switch the active Google Drive account."""
    if not _is_valid_drive_id(account_id):
        return jsonify({'error': 'Invalid account ID'}), 400
    try:
        account = set_active_account(account_id)
        return jsonify({
            'account': account,
            'accounts': list_accounts(),
            'active_account_id': get_active_account_id(),
            'authenticated': True,
        })
    except KeyError as exc:
        return jsonify({'error': str(exc)}), 404
    except PermissionError as exc:
        return jsonify({'error': str(exc)}), 401
    except Exception as exc:
        return jsonify({'error': str(exc)}), 500


@bp.route('/api/accounts/<account_id>', methods=['DELETE'])
@bp.route('/api/accounts/<account_id>/remove', methods=['POST'])
def api_remove_account(account_id: str):
    """Disconnect and remove a saved Google Drive account."""
    if not _is_valid_drive_id(account_id):
        return jsonify({'error': 'Invalid account ID'}), 400
    try:
        new_active = remove_account(account_id)
        return jsonify({
            'removed_account_id': account_id,
            'active_account_id': new_active,
            'active_account': get_active_account(),
            'accounts': list_accounts(),
            'authenticated': is_authenticated(),
        })
    except KeyError as exc:
        return jsonify({'error': str(exc)}), 404
    except Exception as exc:
        return jsonify({'error': str(exc)}), 500


@bp.route('/api/search', methods=['GET', 'POST'])
def api_search():
    """Search Google Drive files with filters and pagination."""
    service = _require_drive_service()
    if service is None:
        return jsonify({'error': 'Not authenticated. Please sign in first.'}), 401

    try:
        if request.method == 'POST':
            data = request.get_json(silent=True)
            if data is None:
                data = {}
            if not isinstance(data, dict):
                return jsonify({'error': 'Request body must be a JSON object'}), 400
        else:
            data = {
                'q': request.args.get('q', ''),
                'full_text': request.args.get('full_text', 'false'),
                'mime_type': request.args.get('mime_type') or request.args.get('type') or '',
                'folder_id': request.args.get('folder_id', ''),
                'modified_after': request.args.get('modified_after', ''),
                'starred': request.args.get('starred'),
                'shared_drive': request.args.get('shared_drive', 'true'),
                'page_token': request.args.get('page_token'),
                'page_size': request.args.get('page_size', 100),
            }

        file_ids = data.get('file_ids')
        if isinstance(file_ids, list) and file_ids:
            clean_ids = [str(fid).strip() for fid in file_ids if str(fid).strip()]
            if not all(_is_valid_drive_id(fid) for fid in clean_ids):
                return jsonify({'error': 'Invalid file ID format'}), 400
            files = search_files_by_id(clean_ids, service)
            return jsonify({'files': files, 'nextPageToken': None})

        page_token = data.get('page_token') or None
        try:
            page_size = int(data.get('page_size') or 100)
        except (TypeError, ValueError):
            page_size = 100

        files, next_token = search_files_by_query(
            data,
            service,
            page_token=page_token,
            page_size=page_size,
        )
        return jsonify({
            'files': files,
            'nextPageToken': next_token,
            'query': build_search_query(data),
        })

    except Exception as exc:
        return jsonify({'error': str(exc)}), 500


@bp.route('/api/download', methods=['POST'])
def api_download():
    """Start an asynchronous download job for selected items or a bulk query."""
    creds = get_credentials(interactive=False)
    if creds is None:
        return jsonify({'error': 'Not authenticated. Please sign in first.'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Request body must be a JSON object'}), 400

    options = data.get('options') if isinstance(data.get('options'), dict) else {}
    skip_existing = options.get('skip_existing', config.SKIP_EXISTING_CHECK)
    export_formats = options.get('export_formats') if isinstance(options.get('export_formats'), dict) else {}

    file_ids: List[str] = [
        str(fid).strip() for fid in (data.get('file_ids') or []) if str(fid).strip()
    ]
    folder_ids: List[str] = [
        str(fid).strip() for fid in (data.get('folder_ids') or []) if str(fid).strip()
    ]

    # Bulk-by-query support: resolve all matching IDs server-side before starting job
    query_params = data.get('query')
    if isinstance(query_params, dict) and not file_ids and not folder_ids:
        service = build_drive_service(creds)
        resolved_files, resolved_folders = resolve_all_matching_ids(query_params, service)
        file_ids = resolved_files
        folder_ids = resolved_folders

    if not file_ids and not folder_ids:
        return jsonify({'error': 'No files or folders matched or were provided'}), 400

    if not all(_is_valid_drive_id(fid) for fid in file_ids + folder_ids):
        return jsonify({'error': 'Invalid file or folder ID format'}), 400

    job = start_download_job(
        file_ids=file_ids,
        folder_ids=folder_ids,
        skip_existing=bool(skip_existing),
        export_formats=export_formats,
        credentials=creds,
    )

    return jsonify({
        'job_id': job.job_id,
        'status': job.status,
        'total_items': job.total_items,
        'message': f'Download job started ({len(file_ids)} files, {len(folder_ids)} folders)',
    }), 202


@bp.route('/api/jobs/<job_id>', methods=['GET'])
def api_job_status(job_id: str):
    """Get live progress and logs for a download job."""
    if not _is_valid_drive_id(job_id):
        return jsonify({'error': 'Invalid job ID'}), 400

    status = get_job_status(job_id)
    if status is None:
        return jsonify({'error': 'Job not found'}), 404

    return jsonify(status)


@bp.route('/api/jobs/<job_id>/zip', methods=['GET'])
def api_download_zip(job_id: str):
    """Build and stream a ZIP archive of a download job to the browser."""
    if not _is_valid_drive_id(job_id):
        return jsonify({'error': 'Invalid job ID'}), 400

    try:
        job_dir = safe_join(config.DOWNLOADS_ROOT, job_id)
    except ValueError:
        return jsonify({'error': 'Invalid job ID'}), 400

    if not os.path.isdir(job_dir):
        return jsonify({'error': 'Job directory not found'}), 404

    items_to_zip: List[tuple] = []
    seen_arcnames: Set[str] = set()

    for root, _, files in os.walk(job_dir):
        for fname in files:
            if fname.startswith('.') or fname.endswith('.part'):
                continue
            item_path = os.path.join(root, fname)
            rel_path = os.path.relpath(item_path, job_dir).replace('\\', '/')
            seen_arcnames.add(rel_path)
            items_to_zip.append((rel_path, item_path))

    # Include files that were skipped via .gdrive-index.json from prior jobs
    job = get_job(job_id)
    if job is not None:
        with job._lock:
            skipped_entries = list(job.skipped_files)
        for arcname, local_path in skipped_entries:
            norm_arc = arcname.replace('\\', '/')
            if norm_arc not in seen_arcnames and os.path.isfile(local_path):
                seen_arcnames.add(norm_arc)
                items_to_zip.append((norm_arc, local_path))

    if not items_to_zip:
        return jsonify({'error': 'No downloaded files available to zip for this job'}), 404

    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for arcname, item_path in items_to_zip:
            zf.write(item_path, arcname=arcname)

    zip_buffer.seek(0)
    return send_file(
        zip_buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'gdrive-{job_id[:8]}.zip',
    )


@bp.route('/api/files/<file_id>/download', methods=['GET'])
def api_download_single_file(file_id: str):
    """Stream or export a single Drive file directly to the browser."""
    if not _is_valid_drive_id(file_id):
        return jsonify({'error': 'Invalid file ID'}), 400

    creds = get_credentials(interactive=False)
    if creds is None:
        return jsonify({'error': 'Not authenticated. Please sign in first.'}), 401

    inline = request.args.get('inline', '').strip().lower() in ('1', 'true', 'yes')

    try:
        chunks, filename, mimetype, content_length = prepare_browser_file_stream(
            file_id=file_id,
            credentials=creds,
        )
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': str(exc)}), 500

    disposition = 'inline' if inline else 'attachment'
    ascii_name = filename.encode('ascii', 'replace').decode('ascii').replace('?', '_')
    utf8_name = quote(filename)
    headers = {
        'Content-Disposition': f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}',
    }
    if content_length is not None:
        headers['Content-Length'] = str(content_length)

    return Response(
        stream_with_context(chunks),
        mimetype=mimetype,
        headers=headers,
    )
