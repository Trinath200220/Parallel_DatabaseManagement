/**
 * High-Availability Parallel Database System - Client Script
 */

// Toast notification helper
function showToast(message, type = 'info', duration = 4000) {
    const container = document.getElementById('toast-container');
    if (!container) return;

    const toast = document.createElement('div');
    toast.className = `toast-item ${type}`;
    
    let icon = 'ℹ️';
    if (type === 'success') icon = '✓';
    if (type === 'error') icon = '✕';
    if (type === 'warning') icon = '⚠️';

    toast.innerHTML = `<span>${icon}</span><span>${message}</span>`;
    container.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(30px)';
        toast.style.transition = 'all 0.3s ease';
        setTimeout(() => toast.remove(), 300);
    }, duration);
}

// Show alert box in auth form
function showAuthAlert(message, type = 'error') {
    const alertBox = document.getElementById('auth-alert');
    if (!alertBox) return;
    alertBox.textContent = message;
    alertBox.className = `alert-box ${type}`;
    alertBox.classList.remove('hidden');
}

function hideAuthAlert() {
    const alertBox = document.getElementById('auth-alert');
    if (alertBox) alertBox.classList.add('hidden');
}

// Switch between Login and Register tabs
function switchAuthTab(tab) {
    hideAuthAlert();
    const loginForm = document.getElementById('login-form');
    const registerForm = document.getElementById('register-form');
    const tabLogin = document.getElementById('tab-login');
    const tabRegister = document.getElementById('tab-register');

    if (tab === 'login') {
        loginForm.classList.remove('hidden');
        registerForm.classList.add('hidden');
        tabLogin.classList.add('active');
        tabRegister.classList.remove('active');
    } else {
        loginForm.classList.add('hidden');
        registerForm.classList.remove('hidden');
        tabLogin.classList.remove('active');
        tabRegister.classList.add('active');
    }
}

// Pre-fill default admin credentials
function fillAdminCredentials() {
    document.getElementById('login-email').value = 'admin@bariflo.com';
    document.getElementById('login-password').value = 'Bariflo@2401';
    showToast('Admin credentials loaded. Click Authenticate to proceed!', 'info', 2500);
}

// Handle Login Form Submit
async function handleLoginSubmit(event) {
    event.preventDefault();
    hideAuthAlert();

    const submitBtn = document.getElementById('btn-login-submit');
    const btnText = submitBtn.querySelector('.btn-text');
    const btnSpinner = submitBtn.querySelector('.btn-spinner');

    const email = document.getElementById('login-email').value;
    const password = document.getElementById('login-password').value;

    submitBtn.disabled = true;
    btnSpinner.classList.remove('hidden');
    btnText.textContent = 'Verifying with Cluster...';

    try {
        const response = await fetch('/api/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email, password })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || 'Authentication failed.');
        }

        const failoverMsg = data.failover_occurred ? ' [Failover to Site B Active]' : '';
        showAuthAlert(`Authenticated via ${data.node_used}!${failoverMsg} Redirecting...`, 'success');

        setTimeout(() => {
            window.location.href = '/dashboard';
        }, 800);
    } catch (err) {
        showAuthAlert(err.message, 'error');
        submitBtn.disabled = false;
        btnSpinner.classList.add('hidden');
        btnText.textContent = 'Authenticate & Access Dashboard';
    }
}

// Handle Register Form Submit
async function handleRegisterSubmit(event) {
    event.preventDefault();
    hideAuthAlert();

    const submitBtn = document.getElementById('btn-register-submit');
    const btnText = submitBtn.querySelector('.btn-text');
    const btnSpinner = submitBtn.querySelector('.btn-spinner');

    const first_name = document.getElementById('reg-first-name').value;
    const last_name = document.getElementById('reg-last-name').value;
    const email = document.getElementById('reg-email').value;
    const password = document.getElementById('reg-password').value;

    submitBtn.disabled = true;
    btnSpinner.classList.remove('hidden');
    btnText.textContent = 'Dual-Writing to Both Databases...';

    try {
        const response = await fetch('/api/auth/register', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ first_name, last_name, email, password, role: 'user' })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || 'Registration failed.');
        }

        showAuthAlert(data.message, 'success');
        document.getElementById('login-email').value = email;
        document.getElementById('login-password').value = password;

        setTimeout(() => {
            switchAuthTab('login');
            showAuthAlert(`Account created in parallel! Log in now.`, 'success');
        }, 1500);
    } catch (err) {
        showAuthAlert(err.message, 'error');
    } finally {
        submitBtn.disabled = false;
        btnSpinner.classList.add('hidden');
        btnText.textContent = 'Create Account (Dual Sync)';
    }
}

// Handle Logout
async function handleLogout(event) {
    if (event) event.preventDefault();
    try {
        await fetch('/api/auth/logout', { method: 'POST' });
    } catch (e) {
        console.error('Logout request error:', e);
    }
    // Delete cookie on client side as well
    document.cookie = 'access_token=; Max-Age=0; path=/;';
    window.location.href = '/login';
}

// --------------------------------------------------------------------------
// Real-time Dashboard Polling & Management
// --------------------------------------------------------------------------

// Fetch and update cluster health status
async function fetchClusterStatus() {
    try {
        const res = await fetch('/api/cluster/status');
        if (!res.ok) return;
        const state = await res.json();

        // Update Serving node pill
        const displayPrimary = (val) => (val || '').replace(/Site A/g, 'Global Database').replace(/Site B/g, 'Main Database');
        const servingEl = document.getElementById('current-serving-node');
        if (servingEl) servingEl.textContent = displayPrimary(state.active_primary);

        const primaryDot = document.getElementById('primary-dot');
        if (primaryDot) {
            if (state.active_primary.includes('Site A')) {
                primaryDot.className = 'pulsing-dot active';
            } else if (state.active_primary.includes('Site B')) {
                primaryDot.className = 'pulsing-dot warning';
            } else {
                primaryDot.className = 'pulsing-dot danger';
            }
        }

        // Mini banner on login page
        const activeNodeDisplay = document.getElementById('active-node-display');
        if (activeNodeDisplay) activeNodeDisplay.textContent = state.active_primary;

        const chipALatency = document.getElementById('chip-a-latency');
        if (chipALatency) chipALatency.textContent = `${state.site_a.latency_ms}ms`;

        const chipBLatency = document.getElementById('chip-b-latency');
        if (chipBLatency) chipBLatency.textContent = `${state.site_b.latency_ms}ms`;

        // Update Failover Banner
        const bannerTitle = document.getElementById('failover-banner-title');
        const bannerDesc = document.getElementById('failover-banner-desc');
        const bannerWrapper = document.getElementById('failover-live-banner');

        if (bannerWrapper && bannerTitle && bannerDesc) {
            if (!state.site_a.is_online) {
                bannerWrapper.className = 'failover-banner warning';
                bannerTitle.textContent = 'FAILOVER ACTIVE: Traffic automatically rerouted to Main Database';
                bannerDesc.textContent = 'Global Database is offline. The application continues running without disruption on Main Database (Local 192.168.1.206).';
            } else if (!state.site_b.is_online) {
                bannerWrapper.className = 'failover-banner warning';
                bannerTitle.textContent = 'SECONDARY OFFLINE: Running on Global Database Primary';
                bannerDesc.textContent = 'Main Database is currently unavailable. Writes are committing to Global Database; changes will sync upon recovery.';
            } else {
                bannerWrapper.className = 'failover-banner info';
                bannerTitle.textContent = 'CLUSTER STATUS: High Availability Active-Active Ready';
                bannerDesc.textContent = 'Both PostgreSQL databases are online and synchronized. Reads query primary; writes commit concurrently to both.';
            }
        }

        // Update Site A Card
        const cardA = document.getElementById('card-site-a');
        const statusBadgeA = document.getElementById('status-badge-a');
        const statusTextA = document.getElementById('status-text-a');
        const valLatencyA = document.getElementById('val-latency-a');
        const valRecordsA = document.getElementById('val-records-a');
        const valQueriesA = document.getElementById('val-queries-a');
        const toggleSimA = document.getElementById('toggle-sim-a');

        if (cardA) {
            if (state.site_a.is_online) {
                cardA.classList.remove('card-offline');
            } else {
                cardA.classList.add('card-offline');
            }
        }

        if (statusBadgeA) {
            statusBadgeA.className = `status-pill ${state.site_a.is_online ? 'online' : 'offline'}`;
            statusTextA.textContent = state.site_a.is_online ? 'ONLINE' : 'STOPPED';
            valLatencyA.textContent = state.site_a.is_online ? `${state.site_a.latency_ms} ms` : 'OFFLINE';
            valRecordsA.textContent = state.site_a.is_online ? state.site_a.user_count : 'OFFLINE';
            valQueriesA.textContent = state.site_a.query_count;
            const valFilesA = document.getElementById('val-files-a');
            if (valFilesA) {
                if (state.site_a.is_online) {
                    valFilesA.textContent = `${state.site_a.file_count ?? 0} Files`;
                    valFilesA.title = 'Files synchronized on Global Database';
                } else {
                    valFilesA.textContent = 'Node Stopped';
                    valFilesA.title = 'Database node is stopped — files are safely preserved on active database';
                }
            }

            if (toggleSimA) {
                if (state.site_a.simulated_offline) {
                    toggleSimA.className = 'btn-toggle active-off';
                    toggleSimA.textContent = 'Restore & Reconnect Global Database';
                } else {
                    toggleSimA.className = 'btn-toggle';
                    toggleSimA.textContent = 'Disconnect Global Database';
                }
            }
        }

        // Update Site B Card
        const cardB = document.getElementById('card-site-b');
        const statusBadgeB = document.getElementById('status-badge-b');
        const statusTextB = document.getElementById('status-text-b');
        const valLatencyB = document.getElementById('val-latency-b');
        const valRecordsB = document.getElementById('val-records-b');
        const valQueriesB = document.getElementById('val-queries-b');
        const toggleSimB = document.getElementById('toggle-sim-b');

        if (cardB) {
            if (state.site_b.is_online) {
                cardB.classList.remove('card-offline');
            } else {
                cardB.classList.add('card-offline');
            }
        }

        if (statusBadgeB) {
            statusBadgeB.className = `status-pill ${state.site_b.is_online ? 'online' : 'offline'}`;
            statusTextB.textContent = state.site_b.is_online ? 'ONLINE' : 'STOPPED';
            valLatencyB.textContent = state.site_b.is_online ? `${state.site_b.latency_ms} ms` : 'OFFLINE';
            valRecordsB.textContent = state.site_b.is_online ? state.site_b.user_count : 'OFFLINE';
            valQueriesB.textContent = state.site_b.query_count;
            const valFilesB = document.getElementById('val-files-b');
            if (valFilesB) {
                if (state.site_b.is_online) {
                    valFilesB.textContent = `${state.site_b.file_count ?? 0} Files`;
                    valFilesB.title = 'Files synchronized on Main Database';
                } else {
                    valFilesB.textContent = 'Node Stopped';
                    valFilesB.title = 'Database node is stopped — files are safely preserved on active database';
                }
            }

            if (toggleSimB) {
                if (state.site_b.simulated_offline) {
                    toggleSimB.className = 'btn-toggle active-off';
                    toggleSimB.textContent = 'Restore & Reconnect Main Database';
                } else {
                    toggleSimB.className = 'btn-toggle';
                    toggleSimB.textContent = 'Disconnect Main Database';
                }
            }
        }

        // Update nodes count tag
        const nodesCountTag = document.getElementById('cluster-nodes-count');
        if (nodesCountTag && state.nodes) {
            nodesCountTag.textContent = `${state.nodes.length} Nodes`;
        }

        // Dynamically render/update cards for addon nodes
        const serverCardsGrid = document.getElementById('server-cards-grid');
        if (serverCardsGrid && state.nodes) {
            state.nodes.forEach(node => {
                if (!node.is_custom) return;

                let card = document.getElementById(`card-${node.id}`);
                if (!card) {
                    card = document.createElement('article');
                    card.id = `card-${node.id}`;
                    serverCardsGrid.appendChild(card);
                }

                const dispNodeName = node.host === '192.168.1.18' ? 'Backup Database' : node.name;
                card.className = `server-card glass-panel ${node.is_online ? '' : 'card-offline'}`;
                card.innerHTML = `
                    <div class="card-top">
                        <div class="node-meta">
                            <span class="node-tag secondary-tag">DYNAMIC ADDON</span>
                            <h3>${dispNodeName}</h3>
                            <code class="node-address">${node.host}:${node.port} &bull; ${node.db}</code>
                        </div>
                        <div class="status-pill ${node.is_online ? 'online' : 'offline'}" id="status-badge-${node.id}">
                            <span class="status-light"></span>
                            <span class="status-text">${node.is_online ? 'ONLINE' : 'STOPPED'}</span>
                        </div>
                    </div>
                    <div class="card-stats">
                        <div class="stat-box">
                            <span class="stat-label">Response Time</span>
                            <span class="stat-value">${node.is_online ? `${node.latency_ms} ms` : 'OFFLINE'}</span>
                        </div>
                        <div class="stat-box">
                            <span class="stat-label">User Records</span>
                            <span class="stat-value">${node.is_online ? node.user_count : 'OFFLINE'}</span>
                        </div>
                        <div class="stat-box">
                            <span class="stat-label">Stored Files</span>
                            <span class="stat-value" title="${node.is_online ? 'Files synchronized on this node' : 'Node stopped - files preserved on active database'}">${node.is_online ? `${node.file_count || 0} Files` : 'Node Stopped'}</span>
                        </div>
                        <div class="stat-box">
                            <span class="stat-label">Queries Handled</span>
                            <span class="stat-value">${node.query_count || 0}</span>
                        </div>
                    </div>
                    <div class="card-actions">
                        <div class="action-desc">
                            <strong>Simulate Disconnect / Stop</strong>
                            <p>Stops ${dispNodeName} traffic to test failover routing.</p>
                        </div>
                        <button class="btn-toggle ${node.simulated_offline ? 'active-off' : ''}" 
                                onclick="toggleSimulatedFailover('${node.id}')">
                            ${node.simulated_offline ? 'Restore ' + dispNodeName : 'Disconnect ' + dispNodeName}
                        </button>
                    </div>
                `;
            });
        }
    } catch (e) {
        console.error('Error fetching cluster status:', e);
    }
}

// Fetch Parallel Data Streams & Render Tables
async function fetchParallelData() {
    try {
        const res = await fetch('/api/database/parallel');
        if (!res.ok) return;
        const data = await res.json();

        // Render Site A Table
        const tbodyA = document.getElementById('tbody-site-a');
        const countA = document.getElementById('table-count-a');
        if (tbodyA) {
            countA.textContent = `${data.site_a.record_count} Records`;
            if (data.site_a.is_online && data.site_a.users.length > 0) {
                tbodyA.innerHTML = data.site_a.users.map(u => `
                    <tr>
                        <td class="font-mono">${u.id}</td>
                        <td><strong>${u.full_name || '-'}</strong></td>
                        <td class="font-mono text-muted">${u.email}</td>
                        <td><span class="user-badge">${u.role}</span></td>
                        <td class="font-mono text-muted">${u.created_at ? u.created_at.slice(0, 19).replace('T', ' ') : '-'}</td>
                        <td class="actions-cell">
                            <button class="btn-action-view" onclick="openUserDetails('${u.email}')" title="View Details">&#128065; Details</button>
                            <button class="btn-action-delete" onclick="confirmDeleteUser('${u.email}', 'site_a')" title="Delete from Database A only">&#128465; Delete from A</button>
                        </td>
                    </tr>
                `).join('');
            } else if (!data.site_a.is_online) {
                tbodyA.innerHTML = `<tr><td colspan="6" class="empty-cell" style="color: var(--rose);">⚠️ Site A Offline (${data.site_a.error || 'Connection Failed'})</td></tr>`;
            } else {
                tbodyA.innerHTML = `<tr><td colspan="6" class="empty-cell">No records found.</td></tr>`;
            }
        }

        // Render Site B Table
        const tbodyB = document.getElementById('tbody-site-b');
        const countB = document.getElementById('table-count-b');
        if (tbodyB) {
            countB.textContent = `${data.site_b.record_count} Records`;
            if (data.site_b.is_online && data.site_b.users.length > 0) {
                tbodyB.innerHTML = data.site_b.users.map(u => `
                    <tr>
                        <td class="font-mono">${u.id}</td>
                        <td><strong>${u.full_name || '-'}</strong></td>
                        <td class="font-mono text-muted">${u.email}</td>
                        <td><span class="user-badge">${u.role}</span></td>
                        <td class="font-mono text-muted">${u.created_at ? u.created_at.slice(0, 19).replace('T', ' ') : '-'}</td>
                        <td class="actions-cell">
                            <button class="btn-action-view" onclick="openUserDetails('${u.email}')" title="View Details">&#128065; Details</button>
                            <button class="btn-action-delete" onclick="confirmDeleteUser('${u.email}', 'site_b')" title="Delete from Database B only">&#128465; Delete from B</button>
                        </td>
                    </tr>
                `).join('');
            } else if (!data.site_b.is_online) {
                tbodyB.innerHTML = `<tr><td colspan="6" class="empty-cell" style="color: var(--rose);">⚠️ Site B Offline (${data.site_b.error || 'Connection Failed'})</td></tr>`;
            } else {
                tbodyB.innerHTML = `<tr><td colspan="6" class="empty-cell">No records found.</td></tr>`;
            }
        }

        // Dynamically render tables for addon nodes
        const tablesGrid = document.getElementById('parallel-tables-grid');
        if (tablesGrid && data.nodes_list) {
            data.nodes_list.forEach(node => {
                if (!node.is_custom) return; // Site A & B are already rendered above

                let tableCard = document.getElementById(`table-card-${node.id}`);
                if (!tableCard) {
                    tableCard = document.createElement('div');
                    tableCard.id = `table-card-${node.id}`;
                    tableCard.className = 'table-card glass-panel';
                    tablesGrid.appendChild(tableCard);
                }

                let rowsHtml = '';
                if (node.is_online && node.users && node.users.length > 0) {
                    rowsHtml = node.users.map(u => `
                        <tr>
                            <td class="font-mono">${u.id}</td>
                            <td><strong>${u.full_name || '-'}</strong></td>
                            <td class="font-mono text-muted">${u.email}</td>
                            <td><span class="user-badge">${u.role}</span></td>
                            <td class="font-mono text-muted">${u.created_at ? u.created_at.slice(0, 19).replace('T', ' ') : '-'}</td>
                            <td class="actions-cell">
                                <button class="btn-action-view" onclick="openUserDetails('${u.email}')" title="View Details">&#128065; Details</button>
                                <button class="btn-action-delete" onclick="confirmDeleteUser('${u.email}', '${node.id}')" title="Delete from this node only">&#128465; Delete</button>
                            </td>
                        </tr>
                    `).join('');
                } else if (!node.is_online) {
                    rowsHtml = `<tr><td colspan="6" class="empty-cell" style="color: var(--rose);">⚠️ ${node.name} Offline (${node.error || 'Connection Failed'})</td></tr>`;
                } else {
                    rowsHtml = `<tr><td colspan="6" class="empty-cell">No records found.</td></tr>`;
                }

                tableCard.innerHTML = `
                    <div class="table-header">
                        <div class="table-title">
                            <span class="status-indicator ${node.is_online ? 'online' : 'offline'}"></span>
                            <strong>${node.name} Records (${node.host})</strong>
                        </div>
                        <span class="count-pill">${node.record_count} Records</span>
                    </div>
                    <div class="table-responsive">
                        <table class="data-table">
                            <thead>
                                <tr>
                                    <th>ID</th>
                                    <th>Name</th>
                                    <th>Email</th>
                                    <th>Role</th>
                                    <th>Created At</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${rowsHtml}
                            </tbody>
                        </table>
                    </div>
                `;
            });
        }

        // Update Sync Status Badge
        const syncBadge = document.getElementById('sync-status-badge');
        const syncText = document.getElementById('sync-status-text');
        if (syncBadge && syncText) {
            if (data.sync_summary.is_in_sync) {
                syncBadge.className = 'sync-badge in-sync';
                syncText.textContent = `✓ Auto-Synced (Consistent across ${data.sync_summary.online_nodes_count || 2} nodes)`;
            } else {
                syncBadge.className = 'sync-badge syncing';
                syncText.textContent = `🔄 Auto-Synchronizing Missing Records...`;
            }
        }
    } catch (e) {
        console.error('Error fetching parallel data:', e);
    }
}

// --------------------------------------------------------------------------
// Record Details & Deletion Handlers
// --------------------------------------------------------------------------
let activeModalUserEmail = null;

async function openUserDetails(email) {
    activeModalUserEmail = email;
    const modal = document.getElementById('details-modal');
    if (!modal) return;

    // Reset fields to loading state
    document.getElementById('modal-user-email').textContent = email;
    document.getElementById('modal-user-sync-badge').textContent = 'Fetching telemetry across both databases...';
    document.getElementById('modal-global-uuid').textContent = 'Loading...';

    ['a', 'b'].forEach(n => {
        document.getElementById(`val-${n}-id`).textContent = '...';
        document.getElementById(`val-${n}-name`).textContent = '...';
        document.getElementById(`val-${n}-role`).textContent = '...';
        document.getElementById(`val-${n}-signins`).textContent = '...';
        document.getElementById(`val-${n}-ip`).textContent = '...';
        document.getElementById(`val-${n}-created`).textContent = '...';
    });

    modal.classList.remove('hidden');

    try {
        const res = await fetch(`/api/database/user/${encodeURIComponent(email)}`);
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Could not fetch user details');
        }
        const data = await res.json();

        // Sync badge
        const syncBadge = document.getElementById('modal-user-sync-badge');
        if (data.is_synced) {
            syncBadge.innerHTML = '<span style="color: var(--emerald); font-weight:600;">✓ Fully Synchronized across Site A & Site B</span>';
        } else {
            syncBadge.innerHTML = '<span style="color: var(--amber); font-weight:600;">⚠️ Discrepancy: Missing or unaligned on one node</span>';
        }

        // Site A details
        const nodeA = data.site_a;
        const dotA = document.getElementById('modal-dot-a');
        if (nodeA.is_online && nodeA.data) {
            dotA.className = 'status-indicator online';
            document.getElementById('val-a-id').textContent = nodeA.data.id;
            document.getElementById('val-a-name').textContent = nodeA.data.full_name || 'N/A';
            document.getElementById('val-a-role').textContent = nodeA.data.role;
            document.getElementById('val-a-signins').textContent = nodeA.data.sign_in_count;
            document.getElementById('val-a-ip').textContent = nodeA.data.current_sign_in_ip || 'N/A';
            document.getElementById('val-a-created').textContent = nodeA.data.created_at ? nodeA.data.created_at.slice(0, 19).replace('T', ' ') : 'N/A';
            document.getElementById('modal-global-uuid').textContent = nodeA.data.uuid || 'N/A';
        } else {
            dotA.className = 'status-indicator offline';
            document.getElementById('val-a-id').textContent = 'Not present / Offline';
        }

        // Site B details
        const nodeB = data.site_b;
        const dotB = document.getElementById('modal-dot-b');
        if (nodeB.is_online && nodeB.data) {
            dotB.className = 'status-indicator online';
            document.getElementById('val-b-id').textContent = nodeB.data.id;
            document.getElementById('val-b-name').textContent = nodeB.data.full_name || 'N/A';
            document.getElementById('val-b-role').textContent = nodeB.data.role;
            document.getElementById('val-b-signins').textContent = nodeB.data.sign_in_count;
            document.getElementById('val-b-ip').textContent = nodeB.data.current_sign_in_ip || 'N/A';
            document.getElementById('val-b-created').textContent = nodeB.data.created_at ? nodeB.data.created_at.slice(0, 19).replace('T', ' ') : 'N/A';
            if (nodeB.data.uuid) {
                document.getElementById('modal-global-uuid').textContent = nodeB.data.uuid;
            }
        } else {
            dotB.className = 'status-indicator offline';
            document.getElementById('val-b-id').textContent = 'Not present / Offline';
        }
    } catch (err) {
        showToast(err.message, 'error');
    }
}

function closeUserDetailsModal() {
    const modal = document.getElementById('details-modal');
    if (modal) modal.classList.add('hidden');
    activeModalUserEmail = null;
}

function handleModalBackdropClick(event) {
    closeUserDetailsModal();
}

async function handleModalDeleteNode(targetNode = 'both') {
    if (!activeModalUserEmail) return;
    const emailToDelete = activeModalUserEmail;
    closeUserDetailsModal();
    await confirmDeleteUser(emailToDelete, targetNode);
}

async function confirmDeleteUser(email, targetNode = 'both') {
    let confirmPrompt = `Are you sure you want to permanently delete user "${email}" from BOTH Site A and Site B databases?`;
    let toastNotice = `Deleting ${email} from cluster...`;

    if (targetNode === 'site_a') {
        confirmPrompt = `Are you sure you want to remove user "${email}" ONLY from Database A (Site A 132.154.154.202)?\n\nDatabase B will NOT be affected and will keep this record.`;
        toastNotice = `Removing ${email} from Database A only...`;
    } else if (targetNode === 'site_b') {
        confirmPrompt = `Are you sure you want to remove user "${email}" ONLY from Database B (Site B 192.168.1.206)?\n\nDatabase A will NOT be affected and will keep this record.`;
        toastNotice = `Removing ${email} from Database B only...`;
    }

    if (!confirm(confirmPrompt)) {
        return;
    }

    try {
        showToast(toastNotice, 'info', 2000);
        const res = await fetch(`/api/database/user/${encodeURIComponent(email)}?node=${encodeURIComponent(targetNode)}`, {
            method: 'DELETE'
        });
        const data = await res.json();

        if (res.ok) {
            showToast(data.message, 'success');
            await fetchParallelData();
            await fetchClusterStatus();
            await fetchRecentLogs();
        } else {
            showToast(data.detail || 'Delete failed', 'error');
        }
    } catch (e) {
        showToast(`Deletion error: ${e.message}`, 'error');
    }
}

// Toggle Simulated Failover
async function toggleSimulatedFailover(nodeKey) {
    try {
        const toggleBtn =
            document.getElementById(`toggle-sim-${nodeKey === 'site_a' ? 'a' : nodeKey === 'site_b' ? 'b' : nodeKey}`) ||
            document.querySelector(`#card-${nodeKey} .btn-toggle`);
        const currentIsOff = toggleBtn ? toggleBtn.classList.contains('active-off') : false;
        const newOfflineState = !currentIsOff;

        const res = await fetch('/api/database/simulate-failover', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ node: nodeKey, offline: newOfflineState })
        });
        const result = await res.json();
        
        showToast(result.message, newOfflineState ? 'warning' : 'success');
        await fetchClusterStatus();
        await fetchParallelData();
        await fetchRecentLogs();
    } catch (err) {
        showToast(`Failed to toggle failover: ${err.message}`, 'error');
    }
}

// Quick Test Write to Both Databases
async function handleQuickTestWrite() {
    const btn = document.getElementById('btn-quick-test-write');
    if (btn) btn.disabled = true;

    try {
        showToast('Initiating concurrent dual-write to both databases...', 'info', 2000);
        const res = await fetch('/api/database/quick-test-user', { method: 'POST' });
        const data = await res.json();

        if (res.ok) {
            showToast(data.message, 'success');
            await fetchParallelData();
            await fetchClusterStatus();
            await fetchRecentLogs();
        } else {
            showToast(data.detail || 'Write failed', 'error');
        }
    } catch (e) {
        showToast(`Test write error: ${e.message}`, 'error');
    } finally {
        if (btn) btn.disabled = false;
    }
}

// Trigger Manual Synchronization
async function handleSyncDatabases() {
    const btn = document.getElementById('btn-sync-databases');
    if (btn) btn.disabled = true;

    try {
        showToast('Synchronizing records between Site A and Site B...', 'info', 2500);
        const res = await fetch('/api/database/sync', { method: 'POST' });
        const data = await res.json();

        if (data.success) {
            showToast(data.message, 'success');
            await fetchParallelData();
            await fetchClusterStatus();
            await fetchRecentLogs();
        } else {
            showToast(data.message || 'Sync failed', 'warning');
        }
    } catch (e) {
        showToast(`Sync error: ${e.message}`, 'error');
    } finally {
        if (btn) btn.disabled = false;
    }
}

// Refresh audit logs
async function fetchRecentLogs() {
    try {
        const res = await fetch('/api/audit-logs');
        if (!res.ok) return;
        const logs = await res.json();
        const tbody = document.getElementById('audit-log-body');
        if (!tbody) return;

        if (logs.length === 0) {
            tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No logs recorded yet.</td></tr>`;
            return;
        }

        tbody.innerHTML = logs.map(l => {
            const actionClass = (l.action || '').toLowerCase().replace(/[^a-z0-9]/g, '_');
            const statusClass = (l.status || '').toLowerCase().replace(/[^a-z0-9]/g, '_');
            return `
            <tr>
                <td class="font-mono text-muted">${l.created_at || '-'}</td>
                <td><span class="action-tag action-${actionClass}">${l.action}</span></td>
                <td><strong>${l.source_node}</strong></td>
                <td><span class="status-tag status-${statusClass}">${l.status}</span></td>
                <td>${l.user_email || 'System'}</td>
                <td class="font-mono text-muted">${l.ip_address || '-'}</td>
                <td class="text-truncate" title="${(l.details || '').replace(/"/g, '&quot;')}">${l.details || '-'}</td>
            </tr>
            `;
        }).join('');
    } catch (e) {
        console.error('Error fetching logs:', e);
    }
}

function triggerManualRefresh() {
    fetchClusterStatus();
    fetchParallelData();
    fetchRecentLogs();
    showToast('Telemetry refreshed.', 'info', 1500);
}

// --------------------------------------------------------------------------
// Initialization & Polling
// --------------------------------------------------------------------------
document.addEventListener('DOMContentLoaded', () => {
    // Check if on dashboard or login page
    const isDashboard = document.querySelector('.dashboard-body');
    const isAuthPage = document.querySelector('.auth-page');

    if (isDashboard) {
        fetchClusterStatus();
        fetchParallelData();
        fetchRecentLogs();
        fetchStoredFiles();
        setupDropZone();

        // Real-time polling
        setInterval(fetchClusterStatus, 3500);
        setInterval(fetchParallelData, 4000);
        setInterval(fetchRecentLogs, 4000);
        setInterval(fetchStoredFiles, 4000);
    } else if (isAuthPage) {
        setInterval(fetchClusterStatus, 5000);
    }
});

// --------------------------------------------------------------------------
// Database Addon & Management Handlers
// --------------------------------------------------------------------------

function togglePasswordVisibility(inputId, btn) {
    const input = document.getElementById(inputId);
    if (!input) return;
    if (input.type === 'password') {
        input.type = 'text';
        btn.innerHTML = '&#128064;';
    } else {
        input.type = 'password';
        btn.innerHTML = '&#128065;';
    }
}

function showAddDbAlert(message, type = 'error') {
    const alertBox = document.getElementById('add-db-alert');
    if (!alertBox) return;
    alertBox.textContent = message;
    alertBox.className = `alert-box ${type}`;
    alertBox.classList.remove('hidden');
}

function hideAddDbAlert() {
    const alertBox = document.getElementById('add-db-alert');
    if (alertBox) alertBox.classList.add('hidden');
}

async function handleTestConnection(event) {
    if (event) event.preventDefault();
    hideAddDbAlert();

    const host = document.getElementById('db-host').value.trim();
    const port = parseInt(document.getElementById('db-port').value || '5432', 10);
    const db = document.getElementById('db-database').value.trim();
    const user = document.getElementById('db-user').value.trim();
    const password = document.getElementById('db-password').value;
    const schema_name = (document.getElementById('db-schema')?.value || 'public').trim();

    if (!host || !db || !user || !password) {
        showAddDbAlert('Please enter host, database name, user, and password to test connection.', 'error');
        return;
    }

    const testBtn = document.getElementById('btn-test-conn');
    const spinner = document.getElementById('spinner-test');
    const textSpan = document.getElementById('text-test');
    const placeholder = document.getElementById('inspector-placeholder');
    const results = document.getElementById('inspector-results');
    const diagStatus = document.getElementById('diag-status');
    const diagLatency = document.getElementById('diag-latency');
    const diagVersion = document.getElementById('diag-version');
    const diagMessage = document.getElementById('diag-message');
    const inspectorDot = document.getElementById('inspector-dot');

    testBtn.disabled = true;
    spinner?.classList.remove('hidden');
    if (textSpan) textSpan.textContent = 'Testing...';

    try {
        const response = await fetch('/api/database/test-connection', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ host, port, db, user, password, schema_name })
        });

        const data = await response.json();

        if (placeholder) placeholder.classList.add('hidden');
        if (results) results.classList.remove('hidden');

        if (response.ok && data.success) {
            if (diagStatus) {
                diagStatus.innerHTML = '<span style="color: var(--emerald);">✓ Online & Responsive</span>';
            }
            if (diagLatency) diagLatency.textContent = `${data.latency_ms} ms`;
            if (diagVersion) diagVersion.textContent = data.version ? data.version.split(' on ')[0] : 'PostgreSQL';
            if (diagMessage) {
                diagMessage.className = 'diag-message-box success';
                diagMessage.textContent = data.message;
            }
            if (inspectorDot) inspectorDot.className = 'pulsing-dot active';
            showToast(`Connection successful! Ping: ${data.latency_ms}ms`, 'success', 3000);
        } else {
            if (diagStatus) {
                diagStatus.innerHTML = '<span style="color: var(--rose);">✕ Connection Failed</span>';
            }
            if (diagLatency) diagLatency.textContent = `${data.latency_ms || 0} ms`;
            if (diagVersion) diagVersion.textContent = 'Unavailable';
            if (diagMessage) {
                diagMessage.className = 'diag-message-box error';
                diagMessage.textContent = data.detail || data.message || 'Failed to connect to database.';
            }
            if (inspectorDot) inspectorDot.className = 'pulsing-dot danger';
            showAddDbAlert(data.detail || data.message || 'Connection failed.', 'error');
            showToast('Database connection failed. Check credentials.', 'error', 4000);
        }
    } catch (e) {
        showAddDbAlert(`Network error: ${e.message}`, 'error');
        showToast(`Test error: ${e.message}`, 'error', 4000);
    } finally {
        testBtn.disabled = false;
        spinner?.classList.add('hidden');
        if (textSpan) textSpan.textContent = 'Test Connection';
    }
}

async function handleAddDatabaseSubmit(event) {
    event.preventDefault();
    hideAddDbAlert();

    const name = document.getElementById('db-name').value.trim();
    const host = document.getElementById('db-host').value.trim();
    const port = parseInt(document.getElementById('db-port').value || '5432', 10);
    const db = document.getElementById('db-database').value.trim();
    const user = document.getElementById('db-user').value.trim();
    const password = document.getElementById('db-password').value;
    const schema_name = (document.getElementById('db-schema')?.value || 'public').trim();
    const auto_create_tables = document.getElementById('chk-auto-create')?.checked ?? true;
    const sync_now = document.getElementById('chk-sync-now')?.checked ?? true;

    if (!host || !db || !user || !password) {
        showAddDbAlert('Please complete all required fields.', 'error');
        return;
    }

    const submitBtn = document.getElementById('btn-submit-add');
    const spinner = document.getElementById('spinner-add');
    const textSpan = document.getElementById('text-add');

    submitBtn.disabled = true;
    spinner?.classList.remove('hidden');
    if (textSpan) textSpan.textContent = 'Connecting & Syncing...';

    try {
        const response = await fetch('/api/database/add', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name,
                host,
                port,
                db,
                user,
                password,
                schema_name,
                auto_create_tables,
                sync_now
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || data.message || 'Failed to add database.');
        }

        showAddDbAlert(data.message, 'success');
        showToast(data.message, 'success', 4000);

        setTimeout(() => {
            window.location.href = '/dashboard';
        }, 1500);

    } catch (e) {
        showAddDbAlert(`Registration failed: ${e.message}`, 'error');
        showToast(`Error: ${e.message}`, 'error', 4000);
        submitBtn.disabled = false;
        spinner?.classList.add('hidden');
        if (textSpan) textSpan.textContent = 'Connect & Add Database';
    }
}

async function handleRemoveDatabase(nodeId, nodeName) {
    if (!confirm(`Are you sure you want to remove database "${nodeName}" from the cluster?`)) {
        return;
    }

    try {
        const response = await fetch(`/api/database/node/${encodeURIComponent(nodeId)}`, {
            method: 'DELETE'
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || data.message || 'Failed to remove database.');
        }

        showToast(data.message, 'success', 3000);
        const row = document.getElementById(`row-node-${nodeId}`);
        if (row) row.remove();

        const card = document.getElementById(`card-${nodeId}`);
        if (card) card.remove();

        const tableCard = document.getElementById(`table-card-${nodeId}`);
        if (tableCard) tableCard.remove();

        triggerManualRefresh();

    } catch (e) {
        showToast(`Remove error: ${e.message}`, 'error', 4000);
    }
}

// --------------------------------------------------------------------------
// Synchronized File & Image Storage Operations
// --------------------------------------------------------------------------

function triggerFileInput() {
    const input = document.getElementById('file-input');
    if (input) input.click();
}

function handleFileSelect(event) {
    const file = event.target.files?.[0];
    if (file) {
        uploadFileToServer(file);
    }
}

function setupDropZone() {
    const dropzone = document.getElementById('file-dropzone');
    if (!dropzone) return;

    ['dragenter', 'dragover'].forEach(eventName => {
        dropzone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.add('dragover');
        }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
        dropzone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.remove('dragover');
        }, false);
    });

    dropzone.addEventListener('drop', (e) => {
        const dt = e.dataTransfer;
        const file = dt?.files?.[0];
        if (file) {
            uploadFileToServer(file);
        }
    }, false);
}

async function uploadFileToServer(file) {
    if (!file) return;

    // Check size limit (50MB)
    if (file.size > 50 * 1024 * 1024) {
        showToast('File exceeds 50MB maximum limit.', 'error', 4000);
        return;
    }

    const progressWrap = document.getElementById('upload-progress-wrap');
    const statusText = document.getElementById('upload-status-text');

    if (progressWrap) progressWrap.classList.remove('hidden');
    if (statusText) statusText.textContent = `Uploading and replicating "${file.name}" to all cluster databases...`;

    const formData = new FormData();
    formData.append('file', file);

    try {
        const response = await fetch('/api/files/upload', {
            method: 'POST',
            body: formData
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || data.message || 'File upload failed.');
        }

        showToast(`"${file.name}" saved at ${data.storage_location} and synchronized across all active databases!`, 'success', 5000);

        // Reset file input
        const fileInput = document.getElementById('file-input');
        if (fileInput) fileInput.value = '';

        // Immediate refresh of files table, logs, and cluster state
        await fetchStoredFiles();
        await fetchRecentLogs();
        await fetchClusterStatus();

    } catch (err) {
        showToast(`Upload failed: ${err.message}`, 'error', 5000);
    } finally {
        if (progressWrap) progressWrap.classList.add('hidden');
    }
}

async function fetchStoredFiles() {
    try {
        const res = await fetch('/api/files');
        if (!res.ok) return;
        const data = await res.json();
        const files = data.files || [];

        // Update metrics
        const totalFilesEl = document.getElementById('metric-total-files');
        const totalImagesEl = document.getElementById('metric-total-images');
        const totalSizeEl = document.getElementById('metric-total-size');
        const repoCountEl = document.getElementById('files-repo-count');

        if (totalFilesEl) totalFilesEl.textContent = files.length;
        if (repoCountEl) repoCountEl.textContent = `${files.length} Items`;

        let imageCount = 0;
        let totalBytes = 0;

        files.forEach(f => {
            if (f.file_category === 'image') imageCount++;
            totalBytes += (f.file_size || 0);
        });

        if (totalImagesEl) totalImagesEl.textContent = imageCount;
        if (totalSizeEl) {
            if (totalBytes < 1024) {
                totalSizeEl.textContent = `${totalBytes} B`;
            } else if (totalBytes < 1024 * 1024) {
                totalSizeEl.textContent = `${(totalBytes / 1024).toFixed(1)} KB`;
            } else {
                totalSizeEl.textContent = `${(totalBytes / (1024 * 1024)).toFixed(2)} MB`;
            }
        }

        const tbody = document.getElementById('tbody-stored-files');
        if (!tbody) return;

        if (files.length === 0) {
            tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">No files stored yet. Drag &amp; drop an image or file above to store and auto-synchronize!</td></tr>`;
            return;
        }

        tbody.innerHTML = files.map(f => {
            const isImage = f.file_category === 'image';
            const escapedName = (f.original_name || 'file').replace(/'/g, "\\'");
            const thumbHtml = isImage
                ? `<div class="thumb-wrap" onclick="openImageLightbox('${f.storage_location}', '${escapedName}', '${f.storage_location}')">
                     <img src="${f.storage_location}" alt="${f.original_name}" class="file-thumb-img" onerror="this.onerror=null;this.src='/static/file-placeholder.png';">
                   </div>`
                : `<div class="file-icon-placeholder">
                     <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2">
                         <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                         <polyline points="14 2 14 8 20 8"></polyline>
                     </svg>
                   </div>`;

            return `
            <tr>
                <td class="file-thumb-cell">${thumbHtml}</td>
                <td>
                    <strong class="file-orig-name" title="${f.filename}">${f.original_name}</strong>
                    <div class="file-stored-name font-mono text-muted">${f.filename}</div>
                </td>
                <td>
                    <span class="file-category-badge cat-${f.file_category}">${(f.file_category || 'FILE').toUpperCase()}</span>
                </td>
                <td class="font-mono text-muted">${f.file_size_human || f.file_size + ' B'}</td>
                <td class="location-col">
                    <div class="location-display-box">
                        <div class="location-main">
                            <span class="loc-label">DB Location:</span>
                            <code class="loc-code" id="loc-code-${f.id}" title="${f.storage_location}">${f.storage_location}</code>
                            <button class="btn-copy-loc" onclick="copyLocationToClipboard('${f.storage_location}', this)" title="Copy storage location to clipboard">
                                <span>📋</span> Copy
                            </button>
                        </div>
                        <div class="location-sub font-mono text-muted" title="${f.absolute_path}">
                            Physical: ${f.absolute_path}
                        </div>
                    </div>
                </td>
                <td>
                    <span class="cluster-synced-pill" title="Synchronized across Site A, Site B, and dynamic cluster nodes">
                        <span class="sync-dot"></span> All Databases (Site A &bull; Site B)
                    </span>
                </td>
                <td class="font-mono text-muted">${f.created_at || '-'}</td>
                <td class="actions-cell">
                    <a href="${f.storage_location}" target="_blank" class="btn-action-view" title="Open in browser">&#128065; View</a>
                    <a href="/api/files/${f.id}/download" class="btn-action-view" title="Download file">&#11015; Get</a>
                    <button class="btn-action-delete" onclick="confirmDeleteFile(${f.id}, '${escapedName}')" title="Delete from all databases">&#128465; Delete</button>
                </td>
            </tr>
            `;
        }).join('');
    } catch (e) {
        console.error('Error fetching stored files:', e);
    }
}

function copyLocationToClipboard(locationText, btnElement) {
    if (!navigator.clipboard) {
        // Fallback
        const textarea = document.createElement('textarea');
        textarea.value = locationText;
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand('copy');
        document.body.removeChild(textarea);
    } else {
        navigator.clipboard.writeText(locationText).catch(err => console.error(err));
    }

    if (btnElement) {
        const originalContent = btnElement.innerHTML;
        btnElement.innerHTML = '<span>✓</span> Copied!';
        btnElement.classList.add('copied');
        setTimeout(() => {
            btnElement.innerHTML = originalContent;
            btnElement.classList.remove('copied');
        }, 1800);
    }

    showToast(`Location copied: ${locationText}`, 'info', 2000);
}

async function confirmDeleteFile(fileId, filename) {
    if (!confirm(`Are you sure you want to delete file "${filename}" from all cluster databases?`)) {
        return;
    }

    try {
        const response = await fetch(`/api/files/${fileId}`, {
            method: 'DELETE'
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || data.message || 'Failed to delete file.');
        }

        showToast(data.message, 'success', 3000);
        await fetchStoredFiles();
        await fetchRecentLogs();
        await fetchClusterStatus();

    } catch (err) {
        showToast(`Delete error: ${err.message}`, 'error', 4000);
    }
}

function openImageLightbox(imageUrl, imageName, locationPath) {
    const modal = document.getElementById('image-lightbox-modal');
    const img = document.getElementById('lightbox-img');
    const title = document.getElementById('lightbox-title');
    const locInput = document.getElementById('lightbox-location-input');

    if (!modal) return;

    if (img) img.src = imageUrl;
    if (title) title.textContent = imageName;
    if (locInput) locInput.value = locationPath;

    modal.classList.remove('hidden');
}

function closeImageLightbox() {
    const modal = document.getElementById('image-lightbox-modal');
    if (modal) modal.classList.add('hidden');
}

function copyLightboxLocation(btn) {
    const input = document.getElementById('lightbox-location-input');
    if (input) {
        copyLocationToClipboard(input.value, btn);
    }
}


