"""Google Drive Media Download, Export, Recursive Traversal, and Job Tracking."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
import threading
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload
from rich.console import Console

import config
from app.auth import get_credentials
from app.drive import build_drive_service, drive_execute, drive_list_kwargs, execute_with_retry

console = Console()

RESERVED_WINDOWS_NAMES = {
    'CON', 'PRN', 'AUX', 'NUL',
    'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
    'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9',
}

_MANIFEST_LOCK = threading.Lock()
_JOBS_LOCK = threading.Lock()
_JOBS: Dict[str, 'DownloadJob'] = {}


@dataclass
class DownloadTask:
    """Single file download unit inside a job."""

    file_id: str
    target_dir: str
    rel_dir: str = ''
    metadata: Optional[Dict[str, Any]] = None


@dataclass
class DownloadJob:
    """Tracks state, progress, logs, and errors for an async download job."""

    job_id: str
    output_dir: str
    skip_existing: bool = True
    export_formats: Dict[str, str] = field(default_factory=dict)
    status: str = 'pending'  # pending | running | completed | failed
    total_items: int = 0
    done: int = 0
    skipped: int = 0
    failed: int = 0
    bytes_downloaded: int = 0
    total_bytes: int = 0
    errors: List[str] = field(default_factory=list)
    logs: List[str] = field(default_factory=list)
    skipped_files: List[Tuple[str, str]] = field(default_factory=list)  # (arcname, local_path)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: Optional[str] = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add_log(self, message: str) -> None:
        timestamp = datetime.now().strftime('%H:%M:%S')
        entry = f'[{timestamp}] {message}'
        with self._lock:
            self.logs.append(entry)
            if len(self.logs) > 200:
                self.logs = self.logs[-200:]

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            if self.total_items > 0:
                percent = round(((self.done + self.failed) / self.total_items) * 100, 1)
            elif self.status == 'completed':
                percent = 100.0
            else:
                percent = 0.0

            return {
                'job_id': self.job_id,
                'status': self.status,
                'total_items': self.total_items,
                'done': self.done,
                'skipped': self.skipped,
                'failed': self.failed,
                'bytes_downloaded': self.bytes_downloaded,
                'total_bytes': self.total_bytes,
                'percent': min(percent, 100.0),
                'errors': list(self.errors),
                'logs': list(self.logs[-50:]),
                'output_dir': self.output_dir,
                'created_at': self.created_at,
                'finished_at': self.finished_at,
            }


def sanitize_filename(filename: str) -> str:
    """Sanitize a Drive filename for safe cross-platform filesystem paths."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', filename or 'untitled')
    cleaned = cleaned.replace(' ', '_')
    cleaned = cleaned.lstrip('.').strip()
    if not cleaned:
        cleaned = 'untitled'

    stem, ext = os.path.splitext(cleaned)
    if stem.upper() in RESERVED_WINDOWS_NAMES:
        cleaned = f'_{cleaned}'

    return cleaned


def safe_join(root_dir: str, *parts: str) -> str:
    """Join path segments under root_dir and reject any path traversal attempt."""
    root_abs = os.path.abspath(root_dir)
    candidate = os.path.abspath(os.path.join(root_abs, *parts))
    if candidate != root_abs and not candidate.startswith(root_abs + os.sep):
        raise ValueError(f'Unsafe path outside root directory: {candidate}')
    return candidate


def resolve_collision(target_path: str) -> str:
    """Return a non-colliding path if target_path already exists on disk."""
    if not os.path.exists(target_path):
        return target_path

    directory = os.path.dirname(target_path)
    filename = os.path.basename(target_path)
    stem, ext = os.path.splitext(filename)

    counter = 2
    while True:
        candidate = os.path.join(directory, f'{stem} ({counter}){ext}')
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def load_manifest(manifest_path: str = config.MANIFEST_FILE) -> Dict[str, Dict[str, Any]]:
    """Load the `.gdrive-index.json` skip-existing manifest safely."""
    with _MANIFEST_LOCK:
        if not os.path.exists(manifest_path):
            return {}
        try:
            with open(manifest_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}


def update_skip_manifest(
    file_id: str,
    local_path: str,
    size: int,
    modified_time: Optional[str],
    manifest_path: str = config.MANIFEST_FILE,
) -> None:
    """Record a downloaded file in `.gdrive-index.json`."""
    os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
    with _MANIFEST_LOCK:
        manifest: Dict[str, Any] = {}
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        manifest = loaded
            except (OSError, json.JSONDecodeError):
                manifest = {}

        manifest[file_id] = {
            'local_path': os.path.abspath(local_path),
            'size': int(size),
            'modifiedTime': modified_time or '',
        }

        tmp_path = manifest_path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2)
        os.replace(tmp_path, manifest_path)


def check_skip_existing(
    file_id: str,
    drive_size: Optional[int],
    drive_modified_time: Optional[str],
    manifest_path: str = config.MANIFEST_FILE,
) -> Optional[str]:
    """Return existing local_path if file_id matches size and modifiedTime on disk."""
    manifest = load_manifest(manifest_path)
    entry = manifest.get(file_id)
    if not isinstance(entry, dict):
        return None

    local_path = entry.get('local_path')
    if not local_path or not os.path.isfile(local_path):
        return None

    recorded_mtime = entry.get('modifiedTime') or ''
    if drive_modified_time and recorded_mtime != drive_modified_time:
        return None

    actual_disk_size = os.path.getsize(local_path)
    if drive_size is not None:
        if int(entry.get('size', -1)) != int(drive_size) or actual_disk_size != int(drive_size):
            return None
    elif actual_disk_size <= 0:
        return None

    return local_path


def _resolve_shortcut_target(file_meta: Dict[str, Any], service) -> Dict[str, Any]:
    """Resolve Drive shortcut metadata to its target file/folder."""
    visited: Set[str] = set()
    current = file_meta

    while current.get('shortcutDetails') and current['shortcutDetails'].get('targetId'):
        target_id = current['shortcutDetails']['targetId']
        if target_id in visited:
            break
        visited.add(target_id)
        current = drive_execute(
            service.files().get(
                fileId=target_id,
                fields='id,name,mimeType,size,modifiedTime,shortcutDetails',
                supportsAllDrives=True,
            )
        )
    return current


def _ensure_export_filename(sanitized_name: str, export_mime: str) -> str:
    ext = config.EXPORT_EXTENSION_MAP.get(export_mime, '')
    if ext and not sanitized_name.lower().endswith(ext):
        return f'{sanitized_name}{ext}'
    return sanitized_name


def download_single_file(
    task: DownloadTask,
    credentials,
    job: DownloadJob,
    chunk_size: int = config.CHUNK_SIZE,
) -> bool:
    """Download or export a single Drive file with skip-existing and atomic rename."""
    service = build_drive_service(credentials)
    file_id = task.file_id

    try:
        meta = task.metadata
        if meta is None:
            meta = drive_execute(
                service.files().get(
                    fileId=file_id,
                    fields='id,name,mimeType,size,modifiedTime,shortcutDetails',
                    supportsAllDrives=True,
                )
            )

        if meta.get('shortcutDetails'):
            meta = _resolve_shortcut_target(meta, service)
            file_id = meta['id']

        mime_type = meta.get('mimeType', '')
        raw_name = meta.get('name', file_id)
        modified_time = meta.get('modifiedTime')
        raw_size = meta.get('size')
        drive_size = int(raw_size) if raw_size is not None and str(raw_size).isdigit() else None

        if mime_type == 'application/vnd.google-apps.folder':
            # Folder accidentally passed as file task; create directory.
            folder_path = safe_join(task.target_dir, sanitize_filename(raw_name))
            os.makedirs(folder_path, exist_ok=True)
            with job._lock:
                job.done += 1
            return True

        is_google_native = mime_type.startswith('application/vnd.google-apps.')
        export_mime = None
        if is_google_native:
            export_mime = job.export_formats.get(mime_type) or config.EXPORT_MIME_MAP.get(mime_type)
            if not export_mime:
                msg = f'Skipped unsupported Google native type ({mime_type}): {raw_name}'
                job.add_log(msg)
                with job._lock:
                    job.skipped += 1
                    job.done += 1
                return True

        safe_name = sanitize_filename(raw_name)
        if export_mime:
            safe_name = _ensure_export_filename(safe_name, export_mime)

        if job.skip_existing:
            existing_path = check_skip_existing(file_id, drive_size, modified_time)
            if existing_path:
                arcname = os.path.join(task.rel_dir, safe_name) if task.rel_dir else safe_name
                with job._lock:
                    job.skipped += 1
                    job.done += 1
                    job.skipped_files.append((arcname, existing_path))
                job.add_log(f'Skipped (unchanged): {raw_name}')
                return True

        os.makedirs(task.target_dir, exist_ok=True)
        target_path = resolve_collision(safe_join(task.target_dir, safe_name))
        part_path = f'{target_path}.part'

        if export_mime:
            request = service.files().export_media(fileId=file_id, mimeType=export_mime)
        else:
            request = service.files().get_media(fileId=file_id, supportsAllDrives=True)

        if drive_size:
            with job._lock:
                job.total_bytes += drive_size

        job.add_log(f'Downloading: {raw_name}')
        prev_downloaded = 0

        try:
            with open(part_path, 'wb') as fh:
                downloader = MediaIoBaseDownload(fh, request, chunksize=chunk_size)
                completed = False
                while not completed:
                    status, completed = execute_with_retry(downloader.next_chunk)
                    if status is not None:
                        current_bytes = int(status.resumable_progress or 0)
                        delta = max(0, current_bytes - prev_downloaded)
                        prev_downloaded = current_bytes
                        if delta:
                            with job._lock:
                                job.bytes_downloaded += delta

            final_size = os.path.getsize(part_path)
            if final_size > prev_downloaded:
                with job._lock:
                    job.bytes_downloaded += (final_size - prev_downloaded)

            os.replace(part_path, target_path)
        except Exception:
            # Keep .part file intact as fallback per design decision, do not rename.
            raise

        update_skip_manifest(
            file_id=file_id,
            local_path=target_path,
            size=final_size,
            modified_time=modified_time,
        )

        with job._lock:
            job.done += 1
        job.add_log(f'Completed: {raw_name} ({final_size} bytes)')
        return True

    except HttpError as exc:
        err_msg = f'HTTP {getattr(exc, "status_code", "?")} downloading {file_id}: {exc}'
        console.print(f'[red]{err_msg}[/red]')
        job.add_log(f'Error: {err_msg}')
        with job._lock:
            job.failed += 1
            job.errors.append(err_msg)
        return False
    except Exception as exc:
        err_msg = f'Failed downloading {file_id}: {exc}'
        console.print(f'[red]{err_msg}[/red]')
        job.add_log(f'Error: {err_msg}')
        with job._lock:
            job.failed += 1
            job.errors.append(err_msg)
        return False


def _collect_folder_tasks_bfs(
    folder_ids: List[str],
    output_dir: str,
    service,
    job: DownloadJob,
) -> List[DownloadTask]:
    """Traverse Drive folders breadth-first and return DownloadTasks for all files."""
    tasks: List[DownloadTask] = []
    visited_folders: Set[str] = set()
    queue: deque = deque()

    list_kwargs = drive_list_kwargs(shared_drive=config.ENABLE_SHARED_DRIVE_SUPPORT)

    for fid in folder_ids:
        try:
            meta = drive_execute(
                service.files().get(
                    fileId=fid,
                    fields='id,name,mimeType,shortcutDetails',
                    supportsAllDrives=True,
                )
            )
            if meta.get('shortcutDetails'):
                meta = _resolve_shortcut_target(meta, service)
            real_id = meta['id']
            folder_name = sanitize_filename(meta.get('name', real_id))
            target_dir = resolve_collision(safe_join(output_dir, folder_name))
            os.makedirs(target_dir, exist_ok=True)
            rel_dir = os.path.relpath(target_dir, output_dir)
            queue.append((real_id, target_dir, rel_dir))
        except Exception as exc:
            err = f'Could not open folder {fid}: {exc}'
            job.add_log(err)
            with job._lock:
                job.errors.append(err)
                job.failed += 1

    while queue:
        current_fid, current_dir, current_rel = queue.popleft()
        if current_fid in visited_folders:
            continue
        visited_folders.add(current_fid)

        page_token: Optional[str] = None
        while True:
            req_kwargs: Dict[str, Any] = {
                'q': f"'{current_fid}' in parents and trashed = false",
                'fields': 'nextPageToken, files(id,name,mimeType,size,modifiedTime,shortcutDetails)',
                'pageSize': 200,
                **list_kwargs,
            }
            if page_token:
                req_kwargs['pageToken'] = page_token

            resp = drive_execute(service.files().list(**req_kwargs))
            children = resp.get('files', [])

            for child in children:
                item = child
                if item.get('shortcutDetails'):
                    try:
                        item = _resolve_shortcut_target(item, service)
                    except Exception as exc:
                        err = f'Shortcut resolution failed for {child.get("name", child.get("id"))}: {exc}'
                        job.add_log(err)
                        with job._lock:
                            job.errors.append(err)
                            job.failed += 1
                        continue

                if item.get('mimeType') == 'application/vnd.google-apps.folder':
                    sub_id = item['id']
                    if sub_id not in visited_folders:
                        sub_name = sanitize_filename(item.get('name', sub_id))
                        sub_dir = resolve_collision(safe_join(current_dir, sub_name))
                        os.makedirs(sub_dir, exist_ok=True)
                        sub_rel = os.path.relpath(sub_dir, output_dir)
                        queue.append((sub_id, sub_dir, sub_rel))
                else:
                    tasks.append(
                        DownloadTask(
                            file_id=item['id'],
                            target_dir=current_dir,
                            rel_dir=current_rel,
                            metadata=item,
                        )
                    )

            page_token = resp.get('nextPageToken')
            if not page_token:
                break

    return tasks


def _persist_job_status(job: DownloadJob) -> None:
    """Save job status JSON inside the job directory for inspection."""
    try:
        os.makedirs(job.output_dir, exist_ok=True)
        status_path = os.path.join(job.output_dir, '.job-status.json')
        with open(status_path, 'w', encoding='utf-8') as f:
            json.dump(job.to_dict(), f, indent=2)
    except OSError:
        pass


def _execute_job(
    job: DownloadJob,
    file_ids: List[str],
    folder_ids: List[str],
    credentials,
    max_workers: int,
) -> None:
    """Worker entrypoint executing folder expansion and parallel file downloads."""
    try:
        with job._lock:
            job.status = 'running'
        job.add_log(f'Job {job.job_id} started')

        service = build_drive_service(credentials)
        tasks: List[DownloadTask] = [
            DownloadTask(file_id=fid, target_dir=job.output_dir, rel_dir='')
            for fid in file_ids
        ]

        if folder_ids:
            job.add_log(f'Scanning {len(folder_ids)} folder(s) recursively...')
            folder_tasks = _collect_folder_tasks_bfs(folder_ids, job.output_dir, service, job)
            tasks.extend(folder_tasks)

        with job._lock:
            job.total_items = len(tasks) + job.failed

        if not tasks:
            with job._lock:
                job.status = 'completed' if job.failed == 0 else 'failed'
                job.finished_at = datetime.now(timezone.utc).isoformat()
            job.add_log('No files to download.')
            _persist_job_status(job)
            return

        job.add_log(f'Queued {len(tasks)} file(s) with {max_workers} worker(s)')

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(download_single_file, task, credentials, job)
                for task in tasks
            ]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as exc:
                    with job._lock:
                        job.failed += 1
                        job.errors.append(str(exc))
                _persist_job_status(job)

        with job._lock:
            if job.failed > 0 and job.done == 0:
                job.status = 'failed'
            else:
                job.status = 'completed'
            job.finished_at = datetime.now(timezone.utc).isoformat()

        job.add_log(
            f'Job finished: {job.done} done ({job.skipped} skipped), {job.failed} failed'
        )
        _persist_job_status(job)

    except Exception as exc:
        with job._lock:
            job.status = 'failed'
            job.errors.append(str(exc))
            job.finished_at = datetime.now(timezone.utc).isoformat()
        job.add_log(f'Job failed: {exc}')
        _persist_job_status(job)


def start_download_job(
    file_ids: Optional[List[str]] = None,
    folder_ids: Optional[List[str]] = None,
    skip_existing: bool = config.SKIP_EXISTING_CHECK,
    export_formats: Optional[Dict[str, str]] = None,
    max_workers: int = config.MAX_WORKERS,
    credentials=None,
) -> DownloadJob:
    """Create and launch an asynchronous download job, returning it immediately."""
    creds = credentials or get_credentials(interactive=False)
    if creds is None:
        raise PermissionError('Not authenticated with Google Drive. Please sign in.')

    clean_files = [str(f).strip() for f in (file_ids or []) if str(f).strip()]
    clean_folders = [str(f).strip() for f in (folder_ids or []) if str(f).strip()]

    job_id = uuid.uuid4().hex
    os.makedirs(config.DOWNLOADS_ROOT, exist_ok=True)
    output_dir = safe_join(config.DOWNLOADS_ROOT, job_id)
    os.makedirs(output_dir, exist_ok=True)

    job = DownloadJob(
        job_id=job_id,
        output_dir=output_dir,
        skip_existing=bool(skip_existing),
        export_formats=export_formats or {},
        total_items=len(clean_files) + len(clean_folders),
    )

    with _JOBS_LOCK:
        _JOBS[job_id] = job

    _persist_job_status(job)

    worker = threading.Thread(
        target=_execute_job,
        args=(job, clean_files, clean_folders, creds, max(1, int(max_workers))),
        daemon=True,
    )
    worker.start()
    return job


def get_job(job_id: str) -> Optional[DownloadJob]:
    """Retrieve a DownloadJob by ID from memory."""
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def get_job_status(job_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve job status from memory or persisted `.job-status.json`."""
    job = get_job(job_id)
    if job is not None:
        return job.to_dict()

    try:
        job_dir = safe_join(config.DOWNLOADS_ROOT, job_id)
    except ValueError:
        return None

    status_path = os.path.join(job_dir, '.job-status.json')
    if os.path.isfile(status_path):
        try:
            with open(status_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None

    return None


def prepare_browser_file_stream(
    file_id: str,
    credentials=None,
    chunk_size: int = config.CHUNK_SIZE,
):
    """Prepare a streaming download (or export) of a single Drive file for the browser.

    Returns:
        Tuple of (chunk_iterator, filename, mimetype, content_length_or_none).

    Raises:
        PermissionError: If not authenticated.
        ValueError: If target is a folder or unsupported Google native type.
    """
    creds = credentials or get_credentials(interactive=False)
    if creds is None:
        raise PermissionError('Not authenticated with Google Drive. Please sign in.')

    service = build_drive_service(creds)
    meta = drive_execute(
        service.files().get(
            fileId=file_id,
            fields='id,name,mimeType,size,modifiedTime,shortcutDetails',
            supportsAllDrives=True,
        )
    )
    if meta.get('shortcutDetails'):
        meta = _resolve_shortcut_target(meta, service)

    target_id = meta['id']
    mime_type = meta.get('mimeType', 'application/octet-stream')
    raw_name = meta.get('name', target_id)

    if mime_type == 'application/vnd.google-apps.folder':
        raise ValueError('Folders cannot be downloaded as a single file.')

    is_google_native = mime_type.startswith('application/vnd.google-apps.')
    export_mime: Optional[str] = None
    if is_google_native:
        export_mime = config.EXPORT_MIME_MAP.get(mime_type)
        if not export_mime:
            raise ValueError(f'Unsupported Google native file type for export: {mime_type}')

    safe_name = sanitize_filename(raw_name)
    if export_mime:
        safe_name = _ensure_export_filename(safe_name, export_mime)
        api_request = service.files().export_media(fileId=target_id, mimeType=export_mime)
        out_mime = export_mime
        content_length = None
    else:
        api_request = service.files().get_media(fileId=target_id, supportsAllDrives=True)
        out_mime = mime_type or 'application/octet-stream'
        raw_size = meta.get('size')
        content_length = int(raw_size) if raw_size is not None and str(raw_size).isdigit() else None

    def chunk_generator():
        buf = BytesIO()
        downloader = MediaIoBaseDownload(buf, api_request, chunksize=chunk_size)
        completed = False
        while not completed:
            _, completed = execute_with_retry(downloader.next_chunk)
            chunk = buf.getvalue()
            if chunk:
                yield chunk
                buf.seek(0)
                buf.truncate(0)

    return chunk_generator(), safe_name, out_mime, content_length
