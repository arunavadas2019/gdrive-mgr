"""Google Drive service builder and retry/backoff helpers."""

import random
import time
from typing import Any, Callable, Dict, Optional, TypeVar

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import config
from app.auth import get_credentials

T = TypeVar('T')


def build_drive_service(credentials=None):
    """Create a Drive v3 API service instance.

    Building a fresh service per worker thread avoids sharing non-thread-safe
    httplib2.Http transports across concurrent downloads.
    """
    creds = credentials or get_credentials(interactive=False)
    if creds is None:
        raise PermissionError('Not authenticated with Google Drive. Please sign in.')
    return build(
        'drive',
        config.API_VERSION,
        credentials=creds,
        cache_discovery=False,
    )


def execute_with_retry(
    operation: Callable[[], T],
    max_attempts: int = config.RETRY_MAX_ATTEMPTS,
    base_delay: float = config.RETRY_BASE_DELAY,
) -> T:
    """Execute a Google Drive API call with exponential backoff on transient errors.

    Retries on HTTP 429 and 5xx (500, 502, 503, 504) as well as transient
    network/socket errors.
    """
    last_exc: Optional[BaseException] = None

    for attempt in range(max_attempts):
        try:
            return operation()
        except HttpError as exc:
            last_exc = exc
            status = getattr(exc, 'status_code', None)
            if status is None and getattr(exc, 'resp', None) is not None:
                status = getattr(exc.resp, 'status', None)

            if status not in config.RETRY_STATUS_CODES or attempt == max_attempts - 1:
                raise

            retry_after = None
            if getattr(exc, 'resp', None) is not None:
                retry_after = exc.resp.get('retry-after') if hasattr(exc.resp, 'get') else None

            if retry_after is not None:
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = base_delay * (2 ** attempt)
            else:
                delay = base_delay * (2 ** attempt) + random.uniform(0.0, 0.5)

            time.sleep(delay)
        except (OSError, TimeoutError) as exc:
            last_exc = exc
            if attempt == max_attempts - 1:
                raise
            delay = base_delay * (2 ** attempt) + random.uniform(0.0, 0.5)
            time.sleep(delay)

    assert last_exc is not None
    raise last_exc


def drive_execute(request_obj, **retry_kwargs) -> Any:
    """Execute a googleapiclient HttpRequest with retry/backoff."""
    return execute_with_retry(request_obj.execute, **retry_kwargs)


def drive_list_kwargs(shared_drive: bool = True) -> Dict[str, Any]:
    """Return standard Drive files().list() kwargs for shared-drive support."""
    if shared_drive and config.ENABLE_SHARED_DRIVE_SUPPORT:
        return {
            'supportsAllDrives': True,
            'includeItemsFromAllDrives': True,
        }
    return {
        'supportsAllDrives': config.SUPPORTS_ALL_DRIVES,
        'includeItemsFromAllDrives': False,
    }
