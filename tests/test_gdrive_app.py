"""Unit tests for Google Drive Manager core logic."""

import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch


def _install_optional_stubs() -> None:
    """Provide lightweight stubs when third-party deps are not installed."""
    if 'flask' not in sys.modules:
        m = types.ModuleType('flask')
        m.Flask = MagicMock
        m.Blueprint = MagicMock
        m.Response = MagicMock
        m.jsonify = MagicMock
        m.redirect = MagicMock
        m.render_template = MagicMock
        m.request = MagicMock
        m.send_file = MagicMock
        m.stream_with_context = MagicMock
        m.url_for = MagicMock
        sys.modules['flask'] = m
    if 'google' not in sys.modules:
        sys.modules['google'] = types.ModuleType('google')
    if 'google.auth' not in sys.modules:
        sys.modules['google.auth'] = types.ModuleType('google.auth')
    if 'google.auth.transport' not in sys.modules:
        sys.modules['google.auth.transport'] = types.ModuleType('google.auth.transport')
    if 'google.auth.transport.requests' not in sys.modules:
        m = types.ModuleType('google.auth.transport.requests')
        m.Request = MagicMock
        sys.modules['google.auth.transport.requests'] = m
    if 'google.oauth2' not in sys.modules:
        sys.modules['google.oauth2'] = types.ModuleType('google.oauth2')
    if 'google.oauth2.credentials' not in sys.modules:
        m = types.ModuleType('google.oauth2.credentials')
        m.Credentials = MagicMock()
        sys.modules['google.oauth2.credentials'] = m
    if 'google_auth_oauthlib' not in sys.modules:
        sys.modules['google_auth_oauthlib'] = types.ModuleType('google_auth_oauthlib')
    if 'google_auth_oauthlib.flow' not in sys.modules:
        m = types.ModuleType('google_auth_oauthlib.flow')
        m.InstalledAppFlow = MagicMock()
        sys.modules['google_auth_oauthlib.flow'] = m
    if 'googleapiclient' not in sys.modules:
        sys.modules['googleapiclient'] = types.ModuleType('googleapiclient')
    if 'googleapiclient.discovery' not in sys.modules:
        m = types.ModuleType('googleapiclient.discovery')
        m.build = MagicMock()
        sys.modules['googleapiclient.discovery'] = m
    if 'googleapiclient.errors' not in sys.modules:
        m = types.ModuleType('googleapiclient.errors')

        class HttpError(Exception):
            def __init__(self, resp=None, content=b''):
                super().__init__('HttpError')
                self.resp = resp
                self.status_code = getattr(resp, 'status', None)

        m.HttpError = HttpError
        sys.modules['googleapiclient.errors'] = m
    if 'googleapiclient.http' not in sys.modules:
        m = types.ModuleType('googleapiclient.http')
        m.MediaIoBaseDownload = MagicMock
        sys.modules['googleapiclient.http'] = m
    if 'rich' not in sys.modules:
        sys.modules['rich'] = types.ModuleType('rich')
    if 'rich.console' not in sys.modules:
        m = types.ModuleType('rich.console')
        m.Console = MagicMock
        sys.modules['rich.console'] = m
    if 'rich.traceback' not in sys.modules:
        m = types.ModuleType('rich.traceback')
        m.install = MagicMock()
        sys.modules['rich.traceback'] = m


_install_optional_stubs()

from googleapiclient.errors import HttpError  # noqa: E402
from app import auth, download, drive, search  # noqa: E402


class TestSearchModule(unittest.TestCase):
    def test_build_search_query_filters(self):
        q = search.build_search_query({
            'q': "O'Reilly invoice",
            'full_text': True,
            'mime_type': 'pdf',
            'folder_id': 'folder_123',
            'modified_after': '2025-01-15',
            'starred': True,
        })
        self.assertIn('trashed = false', q)
        self.assertIn(r"(name contains 'O\'Reilly invoice' or fullText contains 'O\'Reilly invoice')", q)
        self.assertIn("mimeType = 'application/pdf'", q)
        self.assertIn("'folder_123' in parents", q)
        self.assertIn("modifiedTime > '2025-01-15T00:00:00Z'", q)
        self.assertIn('starred = true', q)

    def test_build_search_query_defaults(self):
        self.assertEqual(search.build_search_query({}), 'trashed = false')

    def test_dereference_shortcut_folder(self):
        mock_service = MagicMock()
        mock_service.files.return_value.get.return_value.execute.return_value = {
            'id': 'target_folder_1',
            'name': 'Real Folder',
            'mimeType': 'application/vnd.google-apps.folder',
            'modifiedTime': '2025-02-01T10:00:00Z',
        }
        shortcut_item = {
            'id': 'shortcut_1',
            'name': 'My Link',
            'mimeType': 'application/vnd.google-apps.shortcut',
            'shortcutDetails': {'targetId': 'target_folder_1'},
        }
        resolved = search.dereference_shortcut(shortcut_item, mock_service)
        self.assertEqual(resolved['id'], 'target_folder_1')
        self.assertEqual(resolved['type'], 'shortcut')
        self.assertEqual(resolved['name'], 'My Link (folder)')
        self.assertTrue(resolved['isShortcut'])

    def test_search_files_by_query_uses_shared_drives_and_pagination(self):
        mock_service = MagicMock()
        mock_service.files.return_value.list.return_value.execute.side_effect = [
            {
                'files': [
                    {'id': 'f1', 'name': 'doc1', 'mimeType': 'application/vnd.google-apps.document'},
                ],
                'nextPageToken': 'tok2',
            },
            {
                'files': [
                    {'id': 'fol1', 'name': 'Sub', 'mimeType': 'application/vnd.google-apps.folder'},
                ],
                'nextPageToken': None,
            },
        ]
        files_ids, folder_ids = search.resolve_all_matching_ids({'q': 'doc'}, mock_service)
        self.assertEqual(files_ids, ['f1'])
        self.assertEqual(folder_ids, ['fol1'])

        call_kwargs = mock_service.files.return_value.list.call_args.kwargs
        self.assertTrue(call_kwargs['supportsAllDrives'])
        self.assertTrue(call_kwargs['includeItemsFromAllDrives'])


class TestDriveRetry(unittest.TestCase):
    @patch('app.drive.time.sleep', return_value=None)
    def test_execute_with_retry_recovers_on_429(self, mock_sleep):
        resp = types.SimpleNamespace(status=429, get=lambda k, d=None: None)
        attempts = {'count': 0}

        def op():
            attempts['count'] += 1
            if attempts['count'] < 3:
                raise HttpError(resp=resp)
            return 'ok'

        result = drive.execute_with_retry(op, max_attempts=4, base_delay=0.01)
        self.assertEqual(result, 'ok')
        self.assertEqual(attempts['count'], 3)
        self.assertEqual(mock_sleep.call_count, 2)


class TestDownloadHelpers(unittest.TestCase):
    def test_sanitize_filename_windows_reserved_and_chars(self):
        self.assertEqual(download.sanitize_filename('CON'), '_CON')
        self.assertEqual(download.sanitize_filename('con.txt'), '_con.txt')
        self.assertEqual(download.sanitize_filename('..hidden file:a*b?.pdf'), 'hidden_file_a_b_.pdf')

    def test_safe_join_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_path = download.safe_join(tmp, 'sub', 'file.txt')
            self.assertTrue(ok_path.startswith(os.path.abspath(tmp)))
            with self.assertRaises(ValueError):
                download.safe_join(tmp, '..', 'escape.txt')

    def test_resolve_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, 'report.docx')
            with open(p1, 'w', encoding='utf-8') as f:
                f.write('1')
            p2 = download.resolve_collision(p1)
            self.assertEqual(os.path.basename(p2), 'report (2).docx')

    def test_skip_existing_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = os.path.join(tmp, '.gdrive-index.json')
            local_file = os.path.join(tmp, 'invoice.pdf')
            with open(local_file, 'wb') as f:
                f.write(b'12345')

            download.update_skip_manifest(
                file_id='file_abc',
                local_path=local_file,
                size=5,
                modified_time='2025-03-01T12:00:00Z',
                manifest_path=manifest_path,
            )

            matched = download.check_skip_existing(
                file_id='file_abc',
                drive_size=5,
                drive_modified_time='2025-03-01T12:00:00Z',
                manifest_path=manifest_path,
            )
            self.assertEqual(matched, os.path.abspath(local_file))

            mismatched = download.check_skip_existing(
                file_id='file_abc',
                drive_size=6,
                drive_modified_time='2025-03-01T12:00:00Z',
                manifest_path=manifest_path,
            )
            self.assertIsNone(mismatched)

    def test_bfs_folder_traversal_collects_nested_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_service = MagicMock()
            mock_service.files.return_value.get.return_value.execute.return_value = {
                'id': 'root_f',
                'name': 'Project Root',
                'mimeType': 'application/vnd.google-apps.folder',
            }
            mock_service.files.return_value.list.return_value.execute.side_effect = [
                {
                    'files': [
                        {'id': 'sub_f', 'name': 'Sub Folder', 'mimeType': 'application/vnd.google-apps.folder'},
                        {'id': 'file_1', 'name': 'Spec.docx', 'mimeType': 'application/vnd.google-apps.document'},
                    ],
                    'nextPageToken': None,
                },
                {
                    'files': [
                        {'id': 'file_2', 'name': 'Data.csv', 'mimeType': 'text/csv', 'size': '42'},
                    ],
                    'nextPageToken': None,
                },
            ]
            job = download.DownloadJob(job_id='job1', output_dir=tmp)
            tasks = download._collect_folder_tasks_bfs(['root_f'], tmp, mock_service, job)

            self.assertEqual(len(tasks), 2)
            self.assertEqual(tasks[0].file_id, 'file_1')
            self.assertEqual(tasks[0].rel_dir, 'Project_Root')
            self.assertEqual(tasks[1].file_id, 'file_2')
            self.assertEqual(tasks[1].rel_dir, os.path.join('Project_Root', 'Sub_Folder'))
            self.assertTrue(os.path.isdir(os.path.join(tmp, 'Project_Root', 'Sub_Folder')))

    def test_download_single_file_export_and_atomic_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = os.path.join(tmp, '.gdrive-index.json')
            job = download.DownloadJob(job_id='job2', output_dir=tmp, skip_existing=False)
            mock_service = MagicMock()

            class FakeDownloader:
                def __init__(self, fh, req, chunksize=None):
                    self.fh = fh

                def next_chunk(self):
                    self.fh.write(b'DOCX_BYTES')
                    return types.SimpleNamespace(resumable_progress=10), True

            with patch('app.download.build_drive_service', return_value=mock_service), \
                 patch('app.download.MediaIoBaseDownload', FakeDownloader), \
                 patch('config.MANIFEST_FILE', manifest_path), \
                 patch('app.download.update_skip_manifest') as mock_update:
                task = download.DownloadTask(
                    file_id='doc_1',
                    target_dir=tmp,
                    metadata={
                        'id': 'doc_1',
                        'name': 'Meeting Notes',
                        'mimeType': 'application/vnd.google-apps.document',
                        'modifiedTime': '2025-04-01T00:00:00Z',
                    },
                )
                ok = download.download_single_file(task, credentials=MagicMock(), job=job)

            self.assertTrue(ok)
            expected_file = os.path.join(tmp, 'Meeting_Notes.docx')
            self.assertTrue(os.path.isfile(expected_file))
            self.assertFalse(os.path.exists(expected_file + '.part'))
            with open(expected_file, 'rb') as f:
                self.assertEqual(f.read(), b'DOCX_BYTES')
            mock_update.assert_called_once()

    def test_prepare_browser_file_stream_binary_and_export(self):
        mock_service = MagicMock()
        mock_service.files.return_value.get.return_value.execute.side_effect = [
            {
                'id': 'pdf_1',
                'name': 'Tax Return 2025.pdf',
                'mimeType': 'application/pdf',
                'size': '11',
            },
            {
                'id': 'sheet_1',
                'name': 'Budget',
                'mimeType': 'application/vnd.google-apps.spreadsheet',
            },
            {
                'id': 'folder_1',
                'name': 'My Folder',
                'mimeType': 'application/vnd.google-apps.folder',
            },
        ]

        class MultiChunkDownloader:
            def __init__(self, fh, req, chunksize=None):
                self.fh = fh
                self.step = 0

            def next_chunk(self):
                self.step += 1
                if self.step == 1:
                    self.fh.write(b'HELLO_')
                    return types.SimpleNamespace(resumable_progress=6), False
                self.fh.write(b'WORLD')
                return types.SimpleNamespace(resumable_progress=11), True

        with patch('app.download.build_drive_service', return_value=mock_service), \
             patch('app.download.MediaIoBaseDownload', MultiChunkDownloader):
            chunks, fname, mime, length = download.prepare_browser_file_stream(
                'pdf_1', credentials=MagicMock()
            )
            self.assertEqual(fname, 'Tax_Return_2025.pdf')
            self.assertEqual(mime, 'application/pdf')
            self.assertEqual(length, 11)
            self.assertEqual(b''.join(chunks), b'HELLO_WORLD')

            chunks2, fname2, mime2, length2 = download.prepare_browser_file_stream(
                'sheet_1', credentials=MagicMock()
            )
            self.assertEqual(fname2, 'Budget.xlsx')
            self.assertIn('spreadsheetml.sheet', mime2)
            self.assertIsNone(length2)
            self.assertEqual(b''.join(chunks2), b'HELLO_WORLD')

            with self.assertRaises(ValueError):
                download.prepare_browser_file_stream('folder_1', credentials=MagicMock())


class TestMultiAccountAuth(unittest.TestCase):
    def test_add_switch_and_remove_multiple_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tokens_dir = os.path.join(tmp, 'tokens')
            accounts_file = os.path.join(tokens_dir, 'accounts.json')
            creds_file = os.path.join(tmp, 'credentials.json')
            legacy_token = os.path.join(tmp, 'token.json')
            with open(creds_file, 'w', encoding='utf-8') as f:
                f.write('{}')

            def make_fake_creds(token_label):
                creds = MagicMock()
                creds.valid = True
                creds.expired = False
                creds.to_json.return_value = f'{{"token": "{token_label}"}}'
                return creds

            flow_alice = MagicMock()
            flow_alice.run_local_server.return_value = make_fake_creds('alice_tok')
            flow_bob = MagicMock()
            flow_bob.run_local_server.return_value = make_fake_creds('bob_tok')

            with patch('config.TOKENS_DIR', tokens_dir), \
                 patch('config.ACCOUNTS_INDEX_FILE', accounts_file), \
                 patch('config.CLIENT_SECRETS_FILE', creds_file), \
                 patch('config.TOKEN_FILE', legacy_token), \
                 patch('app.auth.InstalledAppFlow.from_client_secrets_file', side_effect=[flow_alice, flow_bob]), \
                 patch('app.auth._fetch_user_profile', side_effect=[
                     {'display_name': 'Alice', 'email': 'alice@example.com', 'photo_link': '', 'permission_id': 'p1'},
                     {'display_name': 'Bob', 'email': 'bob@example.com', 'photo_link': '', 'permission_id': 'p2'},
                 ]):
                acct1 = auth.add_account()
                acct2 = auth.add_account()

                self.assertEqual(acct1['email'], 'alice@example.com')
                self.assertEqual(acct2['email'], 'bob@example.com')
                self.assertEqual(auth.get_active_account_id(), acct2['id'])

                accounts = auth.list_accounts()
                self.assertEqual(len(accounts), 2)
                self.assertTrue(next(a for a in accounts if a['id'] == acct2['id'])['active'])

                with patch('app.auth.Credentials.from_authorized_user_file', side_effect=lambda p, s: make_fake_creds(p)):
                    switched = auth.set_active_account(acct1['id'])
                    self.assertEqual(switched['id'], acct1['id'])
                    self.assertEqual(auth.get_active_account_id(), acct1['id'])

                    new_active = auth.remove_account(acct1['id'])
                    self.assertEqual(new_active, acct2['id'])
                    self.assertEqual(len(auth.list_accounts()), 1)

    def test_legacy_token_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            tokens_dir = os.path.join(tmp, 'tokens')
            accounts_file = os.path.join(tokens_dir, 'accounts.json')
            legacy_token = os.path.join(tmp, 'token.json')
            with open(legacy_token, 'w', encoding='utf-8') as f:
                f.write('{"token": "legacy"}')

            fake_creds = MagicMock()
            fake_creds.valid = True
            fake_creds.expired = False
            fake_creds.to_json.return_value = '{"token": "legacy"}'

            with patch('config.TOKENS_DIR', tokens_dir), \
                 patch('config.ACCOUNTS_INDEX_FILE', accounts_file), \
                 patch('config.TOKEN_FILE', legacy_token), \
                 patch('app.auth.Credentials.from_authorized_user_file', return_value=fake_creds), \
                 patch('app.auth._fetch_user_profile', return_value={
                     'display_name': 'Legacy User',
                     'email': 'legacy@example.com',
                     'photo_link': '',
                     'permission_id': 'p0',
                 }):
                accounts = auth.list_accounts()
                self.assertEqual(len(accounts), 1)
                self.assertEqual(accounts[0]['email'], 'legacy@example.com')
                self.assertTrue(accounts[0]['active'])


if __name__ == '__main__':
    unittest.main()
