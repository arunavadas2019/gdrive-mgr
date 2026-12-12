(() => {
    'use strict';

    const addAccountBtn = document.getElementById('add-account-btn');
    const bannerAddAccountBtn = document.getElementById('banner-add-account-btn');
    const accountsCount = document.getElementById('accounts-count');
    const accountsList = document.getElementById('accounts-list');
    const accountsError = document.getElementById('accounts-error');
    const headerAuthStatus = document.getElementById('header-auth-status');
    const headerLogoutLink = document.getElementById('header-logout-link');
    const authBanner = document.getElementById('auth-banner');
    const workspacePane = document.getElementById('workspace-pane');

    const searchForm = document.getElementById('search-form');
    const searchInput = document.getElementById('search-input');
    const mimeTypeSelect = document.getElementById('mime-type');
    const folderIdInput = document.getElementById('folder-id');
    const modifiedAfterInput = document.getElementById('modified-after');
    const starredSelect = document.getElementById('starred-filter');
    const fullTextCheckbox = document.getElementById('full-text-search');
    const sharedDriveToggle = document.getElementById('shared-drive-toggle');
    const browseRootBtn = document.getElementById('browse-root-btn');
    const clearFiltersBtn = document.getElementById('clear-filters-btn');
    const searchBtn = document.getElementById('search-btn');

    const resetFolderBtn = document.getElementById('reset-folder-btn');
    const breadcrumbTrail = document.getElementById('breadcrumb-trail');
    const searchError = document.getElementById('search-error');
    const resultsSummary = document.getElementById('results-summary');
    const fileListBody = document.getElementById('file-list');
    const selectAllCheckbox = document.getElementById('select-all');
    const paginationBar = document.getElementById('pagination-bar');
    const loadMoreBtn = document.getElementById('load-more-btn');

    const skipExistingCheckbox = document.getElementById('skip-existing');
    const downloadSelectedBtn = document.getElementById('download-selected-btn');
    const downloadAllBtn = document.getElementById('download-all-btn');
    const selectedCountSpan = document.getElementById('selected-count');

    const progressPanel = document.getElementById('progress-panel');
    const jobIdLabel = document.getElementById('job-id-label');
    const jobOutputDir = document.getElementById('job-output-dir');
    const jobStatusBadge = document.getElementById('job-status-badge');
    const progressFill = document.getElementById('progress-fill');
    const statPercent = document.getElementById('stat-percent');
    const statDone = document.getElementById('stat-done');
    const statTotal = document.getElementById('stat-total');
    const statSkipped = document.getElementById('stat-skipped');
    const statFailed = document.getElementById('stat-failed');
    const statBytes = document.getElementById('stat-bytes');
    const jobErrors = document.getElementById('job-errors');
    const downloadLog = document.getElementById('download-log');
    const zipBtn = document.getElementById('zip-btn');

    const fileModal = document.getElementById('file-action-modal');
    const modalFileIcon = document.getElementById('modal-file-icon');
    const modalFileName = document.getElementById('modal-file-name');
    const modalFileMeta = document.getElementById('modal-file-meta');
    const modalDownloadBtn = document.getElementById('modal-download-btn');
    const modalOpenInlineBtn = document.getElementById('modal-open-inline-btn');
    const modalOpenDriveBtn = document.getElementById('modal-open-drive-btn');
    const modalCloseBtn = document.getElementById('modal-close-btn');

    let currentFiles = [];
    let selectedMap = new Map(); // id -> file object
    let folderTrail = []; // [{ id, name }]
    let nextPageToken = null;
    let lastQueryParams = null;
    let activeJobId = null;
    let pollTimer = null;

    function formatBytes(bytes) {
        if (!bytes || bytes <= 0) return '0 B';
        const units = ['B', 'KB', 'MB', 'GB', 'TB'];
        let idx = 0;
        let val = Number(bytes);
        while (val >= 1024 && idx < units.length - 1) {
            val /= 1024;
            idx += 1;
        }
        return idx === 0 ? `${Math.round(val)} B` : `${val.toFixed(1)} ${units[idx]}`;
    }

    function getFileIcon(file) {
        const mime = file.mimeType || '';
        if (mime === 'application/vnd.google-apps.folder') return '📁';
        if (mime === 'application/vnd.google-apps.document') return '📝';
        if (mime === 'application/vnd.google-apps.spreadsheet') return '📊';
        if (mime === 'application/vnd.google-apps.presentation') return '📽️';
        if (mime === 'application/vnd.google-apps.drawing') return '🎨';
        if (mime === 'application/pdf') return '📕';
        if (mime.startsWith('image/')) return '🖼️';
        if (mime.startsWith('video/')) return '🎬';
        if (mime.startsWith('audio/')) return '🎵';
        if (mime.includes('zip') || mime.includes('tar') || mime.includes('gzip')) return '🗜️';
        return '📄';
    }

    function escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text == null ? '' : String(text);
        return div.innerHTML;
    }

    function fileDownloadUrl(fileId, inline = false) {
        const base = `/api/files/${encodeURIComponent(fileId)}/download`;
        return inline ? `${base}?inline=1` : base;
    }

    function isDirectlyDownloadable(file) {
        return !file.isGoogleNative || Boolean(file.isExportable);
    }

    function setAuthViewState(authenticated, activeAccount) {
        if (authenticated) {
            authBanner.style.display = 'none';
            workspacePane.style.display = 'block';
            headerAuthStatus.className = 'status status-ok';
            const label = activeAccount
                ? (activeAccount.email || activeAccount.display_name || 'Connected')
                : 'Connected';
            headerAuthStatus.textContent = `● ${label}`;
            if (headerLogoutLink) {
                headerLogoutLink.style.display = 'inline-flex';
            }
        } else {
            authBanner.style.display = 'block';
            workspacePane.style.display = 'none';
            headerAuthStatus.className = 'status status-warn';
            headerAuthStatus.textContent = '○ Not connected';
            if (headerLogoutLink) {
                headerLogoutLink.style.display = 'none';
            }
        }
    }

    function renderAccounts(accounts, activeAccountId) {
        if (!accountsList) return;
        const list = Array.isArray(accounts) ? accounts : [];
        if (accountsCount) {
            accountsCount.textContent = String(list.length);
        }

        if (list.length === 0) {
            accountsList.innerHTML =
                '<div class="accounts-empty">No Google Drive accounts added yet.</div>';
            return;
        }

        accountsList.innerHTML = list
            .map((acct) => {
                const isActive = acct.active || acct.id === activeAccountId;
                const displayName = acct.display_name || acct.email || acct.id;
                const email = acct.email || '';
                const initial = (displayName[0] || 'G').toUpperCase();
                const idAttr = escapeHtml(acct.id);

                return `
                    <div class="account-item ${isActive ? 'is-active' : ''}" data-account-id="${idAttr}">
                        <button type="button" class="account-select-btn" data-account-id="${idAttr}">
                            <span class="account-avatar" aria-hidden="true">${escapeHtml(initial)}</span>
                            <span class="account-info">
                                <span class="account-name">${escapeHtml(displayName)}</span>
                                ${email ? `<span class="account-email">${escapeHtml(email)}</span>` : ''}
                            </span>
                            ${isActive ? '<span class="account-active-tag">Active</span>' : ''}
                        </button>
                        <button
                            type="button"
                            class="account-remove-btn"
                            data-account-id="${idAttr}"
                            title="Remove account"
                            aria-label="Remove ${escapeHtml(email || displayName)}"
                        >✕</button>
                    </div>
                `;
            })
            .join('');

        accountsList.querySelectorAll('.account-select-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const id = btn.getAttribute('data-account-id');
                if (id) {
                    selectAccount(id);
                }
            });
        });

        accountsList.querySelectorAll('.account-remove-btn').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const id = btn.getAttribute('data-account-id');
                if (id) {
                    removeAccount(id);
                }
            });
        });
    }

    async function loadAccounts(autoBrowseIfAuthenticated = false) {
        if (accountsError) {
            accountsError.style.display = 'none';
        }
        try {
            const resp = await fetch('/api/accounts');
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.error || 'Failed to load accounts');
            }
            const accounts = data.accounts || [];
            const activeAccount = data.active_account || accounts.find((a) => a.active) || null;
            renderAccounts(accounts, data.active_account_id);
            setAuthViewState(Boolean(data.authenticated), activeAccount);

            if (autoBrowseIfAuthenticated && data.authenticated) {
                folderTrail = [];
                openFolderContents('root', 'My Drive', true);
            }
        } catch (err) {
            if (accountsError) {
                accountsError.textContent = err.message;
                accountsError.style.display = 'block';
            }
        }
    }

    async function addNewAccount() {
        if (accountsError) {
            accountsError.style.display = 'none';
        }
        const origLabel = addAccountBtn ? addAccountBtn.textContent : '';
        if (addAccountBtn) {
            addAccountBtn.disabled = true;
            addAccountBtn.textContent = 'Waiting for Google sign-in...';
        }
        if (bannerAddAccountBtn) {
            bannerAddAccountBtn.disabled = true;
        }

        try {
            const resp = await fetch('/api/accounts/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.error || `Failed to add account (${resp.status})`);
            }

            renderAccounts(data.accounts || [], data.active_account_id);
            setAuthViewState(true, data.account);
            folderTrail = [];
            openFolderContents('root', 'My Drive', true);
        } catch (err) {
            if (accountsError) {
                accountsError.textContent = err.message;
                accountsError.style.display = 'block';
            }
        } finally {
            if (addAccountBtn) {
                addAccountBtn.disabled = false;
                addAccountBtn.textContent = origLabel || '+ Add Google Drive Account';
            }
            if (bannerAddAccountBtn) {
                bannerAddAccountBtn.disabled = false;
            }
        }
    }

    async function selectAccount(accountId) {
        if (accountsError) {
            accountsError.style.display = 'none';
        }
        try {
            const resp = await fetch(`/api/accounts/${encodeURIComponent(accountId)}/select`, {
                method: 'POST',
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.error || `Failed to switch account (${resp.status})`);
            }

            renderAccounts(data.accounts || [], data.active_account_id);
            setAuthViewState(true, data.account);
            folderTrail = [];
            currentFiles = [];
            selectedMap.clear();
            openFolderContents('root', 'My Drive', true);
        } catch (err) {
            if (accountsError) {
                accountsError.textContent = err.message;
                accountsError.style.display = 'block';
            }
        }
    }

    async function removeAccount(accountId) {
        if (accountsError) {
            accountsError.style.display = 'none';
        }
        try {
            const resp = await fetch(`/api/accounts/${encodeURIComponent(accountId)}`, {
                method: 'DELETE',
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.error || `Failed to remove account (${resp.status})`);
            }

            const accounts = data.accounts || [];
            const activeAccount = data.active_account || accounts.find((a) => a.active) || null;
            renderAccounts(accounts, data.active_account_id);
            setAuthViewState(Boolean(data.authenticated), activeAccount);

            currentFiles = [];
            selectedMap.clear();
            folderTrail = [];
            if (data.authenticated) {
                openFolderContents('root', 'My Drive', true);
            } else {
                renderTable();
            }
        } catch (err) {
            if (accountsError) {
                accountsError.textContent = err.message;
                accountsError.style.display = 'block';
            }
        }
    }

    function collectQueryParams() {
        return {
            q: searchInput.value.trim(),
            full_text: fullTextCheckbox.checked,
            mime_type: mimeTypeSelect.value,
            folder_id: folderIdInput.value.trim(),
            modified_after: modifiedAfterInput.value,
            starred: starredSelect.value === '' ? null : starredSelect.value === 'true',
            shared_drive: sharedDriveToggle ? sharedDriveToggle.checked : true,
            page_size: 100,
        };
    }

    function renderBreadcrumb() {
        const fid = folderIdInput.value.trim();
        if (!fid && folderTrail.length === 0) {
            resetFolderBtn.style.display = 'none';
            breadcrumbTrail.innerHTML = '';
            return;
        }

        resetFolderBtn.style.display = 'inline';

        if (folderTrail.length === 0 && fid) {
            breadcrumbTrail.innerHTML = `<span class="breadcrumb-sep">/</span><span class="muted">Folder: ${escapeHtml(fid)}</span>`;
            return;
        }

        const parts = folderTrail.map((crumb, idx) => {
            const isLast = idx === folderTrail.length - 1;
            if (isLast) {
                return `<span class="breadcrumb-sep">/</span><strong>${escapeHtml(crumb.name)}</strong>`;
            }
            return `<span class="breadcrumb-sep">/</span><button type="button" class="btn-link crumb-btn" data-crumb-index="${idx}">${escapeHtml(crumb.name)}</button>`;
        });

        breadcrumbTrail.innerHTML = parts.join('');
        breadcrumbTrail.querySelectorAll('.crumb-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const index = Number(btn.getAttribute('data-crumb-index'));
                const target = folderTrail[index];
                if (!target) return;
                folderTrail = folderTrail.slice(0, index + 1);
                openFolderContents(target.id, target.name, false);
            });
        });
    }

    function clearContentFiltersForFolderBrowse() {
        searchInput.value = '';
        mimeTypeSelect.value = '';
        modifiedAfterInput.value = '';
        starredSelect.value = '';
        fullTextCheckbox.checked = false;
    }

    function openFolderContents(folderId, folderName, pushCrumb = true) {
        clearContentFiltersForFolderBrowse();
        folderIdInput.value = folderId;

        if (pushCrumb) {
            const existingIdx = folderTrail.findIndex((item) => item.id === folderId);
            if (existingIdx >= 0) {
                folderTrail = folderTrail.slice(0, existingIdx + 1);
            } else {
                folderTrail.push({ id: folderId, name: folderName || folderId });
            }
        }

        renderBreadcrumb();
        runSearch(false);
    }

    function openFileModal(file) {
        if (!fileModal || !file) return;

        const icon = getFileIcon(file);
        const name = file.name || file.id;
        const typeLabel = file.typeLabel || file.mimeType || 'File';
        const sizeDisplay = file.sizeDisplay || '—';
        const modifiedDisplay = file.modifiedDisplay || '—';
        const downloadable = isDirectlyDownloadable(file);

        modalFileIcon.textContent = icon;
        modalFileName.textContent = name;
        modalFileMeta.textContent = `${typeLabel} • ${sizeDisplay} • Modified ${modifiedDisplay}`;

        if (downloadable) {
            modalDownloadBtn.href = fileDownloadUrl(file.id, false);
            modalDownloadBtn.style.display = 'inline-flex';
            modalOpenInlineBtn.href = fileDownloadUrl(file.id, true);
            modalOpenInlineBtn.style.display = 'inline-flex';
        } else {
            modalDownloadBtn.style.display = 'none';
            modalOpenInlineBtn.style.display = 'none';
        }

        if (file.webViewLink) {
            modalOpenDriveBtn.href = file.webViewLink;
            modalOpenDriveBtn.style.display = 'inline-flex';
        } else {
            modalOpenDriveBtn.style.display = 'none';
        }

        fileModal.style.display = 'flex';
    }

    function closeFileModal() {
        if (fileModal) {
            fileModal.style.display = 'none';
        }
    }

    function updateSelectionUI() {
        selectedCountSpan.textContent = String(selectedMap.size);
        downloadSelectedBtn.disabled = selectedMap.size === 0;
        downloadAllBtn.disabled = currentFiles.length === 0;

        if (currentFiles.length === 0) {
            selectAllCheckbox.checked = false;
            selectAllCheckbox.indeterminate = false;
            return;
        }
        const selectedOnPage = currentFiles.filter((f) => selectedMap.has(f.id)).length;
        selectAllCheckbox.checked = selectedOnPage === currentFiles.length;
        selectAllCheckbox.indeterminate = selectedOnPage > 0 && selectedOnPage < currentFiles.length;
    }

    function renderTable() {
        if (currentFiles.length === 0) {
            fileListBody.innerHTML =
                '<tr><td colspan="6" class="empty-cell">No files or folders found here.</td></tr>';
            updateSelectionUI();
            return;
        }

        const rows = currentFiles.map((file) => {
            const checked = selectedMap.has(file.id) ? 'checked' : '';
            const icon = getFileIcon(file);
            const rawName = file.name || file.id;
            const name = escapeHtml(rawName);
            const fidAttr = escapeHtml(file.id);
            const typeLabel = escapeHtml(file.typeLabel || file.mimeType || 'File');
            const sizeDisplay = escapeHtml(file.sizeDisplay || '—');
            const modifiedDisplay = escapeHtml(file.modifiedDisplay || '—');
            const shortcutTag = file.isShortcut ? '<span class="shortcut-tag">Shortcut</span>' : '';

            const nameButtonClass = file.isFolder ? 'item-link folder-link' : 'item-link file-link';
            const nameTitle = file.isFolder
                ? 'Click to open folder contents'
                : 'Click to open or download file';

            let actionButtons = '';
            if (file.isFolder) {
                actionButtons += `<button type="button" class="btn btn-secondary btn-small open-folder-btn" data-folder-id="${fidAttr}" data-folder-name="${name}">Open</button>`;
            } else {
                const openHref = file.webViewLink
                    ? escapeHtml(file.webViewLink)
                    : escapeHtml(fileDownloadUrl(file.id, true));
                actionButtons += `<a href="${openHref}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-small">Open</a>`;

                if (isDirectlyDownloadable(file)) {
                    actionButtons += `<a href="${escapeHtml(fileDownloadUrl(file.id, false))}" class="btn btn-success btn-small">Download</a>`;
                }
            }

            if (file.isFolder && file.webViewLink) {
                actionButtons += `<a href="${escapeHtml(file.webViewLink)}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-small">Drive ↗</a>`;
            }

            return `
                <tr>
                    <td class="col-check">
                        <input type="checkbox" class="row-check" data-file-id="${fidAttr}" ${checked}>
                    </td>
                    <td>
                        <div class="file-name-cell">
                            <span class="file-icon">${icon}</span>
                            <button type="button" class="${nameButtonClass}" data-item-id="${fidAttr}" title="${nameTitle}">${name}</button>
                            ${shortcutTag}
                        </div>
                    </td>
                    <td>${typeLabel}</td>
                    <td>${sizeDisplay}</td>
                    <td>${modifiedDisplay}</td>
                    <td>
                        <div class="action-buttons">
                            ${actionButtons}
                        </div>
                    </td>
                </tr>
            `;
        });

        fileListBody.innerHTML = rows.join('');

        fileListBody.querySelectorAll('.row-check').forEach((cb) => {
            cb.addEventListener('change', (e) => {
                const fid = e.target.getAttribute('data-file-id');
                const fileObj = currentFiles.find((f) => f.id === fid);
                if (!fileObj) return;
                if (e.target.checked) {
                    selectedMap.set(fid, fileObj);
                } else {
                    selectedMap.delete(fid);
                }
                updateSelectionUI();
            });
        });

        fileListBody.querySelectorAll('.folder-link').forEach((btn) => {
            btn.addEventListener('click', () => {
                const fid = btn.getAttribute('data-item-id');
                const folderObj = currentFiles.find((f) => f.id === fid);
                if (!folderObj) return;
                openFolderContents(folderObj.id, folderObj.name || folderObj.id, true);
            });
        });

        fileListBody.querySelectorAll('.file-link').forEach((btn) => {
            btn.addEventListener('click', () => {
                const fid = btn.getAttribute('data-item-id');
                const fileObj = currentFiles.find((f) => f.id === fid);
                if (!fileObj) return;
                openFileModal(fileObj);
            });
        });

        fileListBody.querySelectorAll('.open-folder-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const fid = btn.getAttribute('data-folder-id');
                const fname = btn.getAttribute('data-folder-name');
                openFolderContents(fid, fname, true);
            });
        });

        updateSelectionUI();
    }

    async function runSearch(append = false) {
        if (!searchForm) return;
        searchError.style.display = 'none';
        searchBtn.disabled = true;
        loadMoreBtn.disabled = true;

        try {
            const params = append && lastQueryParams ? { ...lastQueryParams } : collectQueryParams();
            if (!append) {
                nextPageToken = null;
                selectedMap.clear();
                lastQueryParams = params;
            } else if (nextPageToken) {
                params.page_token = nextPageToken;
            }

            const resp = await fetch('/api/search', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(params),
            });
            const data = await resp.json();

            if (!resp.ok) {
                throw new Error(data.error || `Search failed (${resp.status})`);
            }

            const incoming = Array.isArray(data.files) ? data.files : [];
            currentFiles = append ? currentFiles.concat(incoming) : incoming;
            nextPageToken = data.nextPageToken || null;

            resultsSummary.textContent = `Showing ${currentFiles.length} item(s)${nextPageToken ? ' (more available)' : ''}`;
            paginationBar.style.display = nextPageToken ? 'flex' : 'none';
            renderTable();
        } catch (err) {
            searchError.textContent = err.message;
            searchError.style.display = 'block';
        } finally {
            searchBtn.disabled = false;
            loadMoreBtn.disabled = false;
        }
    }

    function updateProgressUI(job) {
        progressPanel.style.display = 'block';
        jobIdLabel.textContent = job.job_id || '';
        jobOutputDir.textContent = job.output_dir ? `Saved locally in: ${job.output_dir}` : '';

        const status = job.status || 'pending';
        jobStatusBadge.textContent = status;
        jobStatusBadge.className = `badge badge-${status}`;

        const percent = Number(job.percent || 0);
        progressFill.style.width = `${percent}%`;
        statPercent.textContent = `${percent}%`;
        statDone.textContent = String(job.done ?? 0);
        statTotal.textContent = String(job.total_items ?? 0);
        statSkipped.textContent = String(job.skipped ?? 0);
        statFailed.textContent = String(job.failed ?? 0);
        statBytes.textContent = formatBytes(job.bytes_downloaded || 0);

        if (Array.isArray(job.logs)) {
            downloadLog.textContent = job.logs.join('\n');
            downloadLog.scrollTop = downloadLog.scrollHeight;
        }

        if (Array.isArray(job.errors) && job.errors.length > 0) {
            jobErrors.textContent = job.errors.join(' | ');
            jobErrors.style.display = 'block';
        } else {
            jobErrors.style.display = 'none';
        }

        const isFinished = status === 'completed' || status === 'failed';
        zipBtn.disabled = !(status === 'completed' && (job.done > 0));

        if (isFinished && pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    async function pollJob(jobId) {
        try {
            const resp = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
            if (!resp.ok) return;
            const data = await resp.json();
            updateProgressUI(data);
        } catch (_err) {
            // Keep polling on transient error
        }
    }

    async function startDownload(payload) {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }

        downloadSelectedBtn.disabled = true;
        downloadAllBtn.disabled = true;
        zipBtn.disabled = true;

        try {
            const resp = await fetch('/api/download', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.error || `Failed to start download (${resp.status})`);
            }

            activeJobId = data.job_id;
            updateProgressUI({
                job_id: data.job_id,
                status: data.status || 'pending',
                total_items: data.total_items || 0,
                done: 0,
                skipped: 0,
                failed: 0,
                bytes_downloaded: 0,
                percent: 0,
                logs: [data.message || 'Starting job...'],
                errors: [],
            });

            await pollJob(activeJobId);
            pollTimer = setInterval(() => pollJob(activeJobId), 750);
        } catch (err) {
            searchError.textContent = err.message;
            searchError.style.display = 'block';
        } finally {
            updateSelectionUI();
        }
    }

    if (addAccountBtn) {
        addAccountBtn.addEventListener('click', addNewAccount);
    }
    if (bannerAddAccountBtn) {
        bannerAddAccountBtn.addEventListener('click', addNewAccount);
    }

    if (searchForm) {
        searchForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const manualFid = folderIdInput.value.trim();
            if (!manualFid) {
                folderTrail = [];
            } else if (folderTrail.length === 0 || folderTrail[folderTrail.length - 1].id !== manualFid) {
                folderTrail = [{ id: manualFid, name: manualFid === 'root' ? 'My Drive' : manualFid }];
            }
            renderBreadcrumb();
            runSearch(false);
        });
    }

    if (browseRootBtn) {
        browseRootBtn.addEventListener('click', () => {
            folderTrail = [];
            openFolderContents('root', 'My Drive', true);
        });
    }

    if (clearFiltersBtn) {
        clearFiltersBtn.addEventListener('click', () => {
            clearContentFiltersForFolderBrowse();
            folderIdInput.value = '';
            folderTrail = [];
            renderBreadcrumb();
            runSearch(false);
        });
    }

    if (resetFolderBtn) {
        resetFolderBtn.addEventListener('click', () => {
            folderIdInput.value = '';
            folderTrail = [];
            renderBreadcrumb();
            runSearch(false);
        });
    }

    if (selectAllCheckbox) {
        selectAllCheckbox.addEventListener('change', (e) => {
            currentFiles.forEach((f) => {
                if (e.target.checked) {
                    selectedMap.set(f.id, f);
                } else {
                    selectedMap.delete(f.id);
                }
            });
            renderTable();
        });
    }

    if (loadMoreBtn) {
        loadMoreBtn.addEventListener('click', () => {
            if (nextPageToken) {
                runSearch(true);
            }
        });
    }

    if (downloadSelectedBtn) {
        downloadSelectedBtn.addEventListener('click', () => {
            if (selectedMap.size === 0) return;
            const fileIds = [];
            const folderIds = [];
            selectedMap.forEach((file) => {
                if (file.isFolder) {
                    folderIds.push(file.id);
                } else {
                    fileIds.push(file.id);
                }
            });
            startDownload({
                file_ids: fileIds,
                folder_ids: folderIds,
                options: { skip_existing: skipExistingCheckbox.checked },
            });
        });
    }

    if (downloadAllBtn) {
        downloadAllBtn.addEventListener('click', () => {
            const queryParams = lastQueryParams || collectQueryParams();
            startDownload({
                query: queryParams,
                options: { skip_existing: skipExistingCheckbox.checked },
            });
        });
    }

    if (zipBtn) {
        zipBtn.addEventListener('click', () => {
            if (!activeJobId) return;
            window.location.href = `/api/jobs/${encodeURIComponent(activeJobId)}/zip`;
        });
    }

    if (modalCloseBtn) {
        modalCloseBtn.addEventListener('click', closeFileModal);
    }
    if (fileModal) {
        fileModal.addEventListener('click', (e) => {
            if (e.target === fileModal) {
                closeFileModal();
            }
        });
    }
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeFileModal();
        }
    });

    // Hydrate account list and auto-browse active account's My Drive root on page load.
    loadAccounts(true);
})();
