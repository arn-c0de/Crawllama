// Theme Toggle with visual feedback
function toggleTheme() {
    const html = document.documentElement;
    const currentTheme = html.getAttribute('data-theme') || 'dark';
    const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
    html.setAttribute('data-theme', newTheme);
    localStorage.setItem('crawllama_theme', newTheme);
    document.getElementById('theme-text').textContent = newTheme === 'dark' ? 'Light Mode' : 'Dark Mode';

    showNotification(`Theme changed to ${newTheme === 'dark' ? 'Dark' : 'Light'} Mode`);
    localStorage.setItem('crawllama_theme_timestamp', new Date().toISOString());
    updateStorageInfo();
}

// Load saved theme on page load
window.addEventListener('DOMContentLoaded', () => {
    const savedTheme = localStorage.getItem('crawllama_theme') || 'dark';
    document.documentElement.setAttribute('data-theme', savedTheme);
    document.getElementById('theme-text').textContent = savedTheme === 'dark' ? 'Light Mode' : 'Dark Mode';

    for (const key of ['api_key', 'input_query', 'input_osint', 'input_memory']) {
        localStorage.removeItem('crawllama_' + key);
    }
    loadSavedInputs();
    updateStorageInfo();
});

function saveInput(key, value) {
    if (value) {
        localStorage.setItem('crawllama_input_' + key, value);
    }
}

function loadSavedInputs() {
    const lastCategory = localStorage.getItem('crawllama_input_category');
    if (lastCategory) document.getElementById('memory-category').value = lastCategory;

    const useMultihop = localStorage.getItem('crawllama_checkbox_multihop');
    if (useMultihop === 'true') document.getElementById('use-multihop').checked = true;

    const useTools = localStorage.getItem('crawllama_checkbox_tools');
    if (useTools !== null) document.getElementById('use-tools').checked = useTools === 'true';
}

function showNotification(message, failed = false) {
    const notification = document.createElement('div');
    notification.style.cssText = `
        position: fixed;
        top: 80px;
        right: 20px;
        background: ${failed ? 'var(--error, #ef4444)' : 'var(--success)'};
        color: #05120c;
        padding: 12px 18px;
        border-radius: 12px;
        box-shadow: 0 12px 24px var(--shadow);
        z-index: 1001;
        animation: slideIn 0.3s ease-out;
        font-weight: 600;
    `;
    notification.textContent = message;
    document.body.appendChild(notification);

    setTimeout(() => {
        notification.style.animation = 'slideOut 0.3s ease-in';
        setTimeout(() => notification.remove(), 300);
    }, 2000);
}

const style = document.createElement('style');
style.textContent = `
    @keyframes slideIn {
        from { transform: translateX(120px); opacity: 0; }
        to { transform: translateX(0); opacity: 1; }
    }
    @keyframes slideOut {
        from { transform: translateX(0); opacity: 1; }
        to { transform: translateX(120px); opacity: 0; }
    }
`;
document.head.appendChild(style);

let apiKey = '';

function getApiKey() {
    if (!apiKey) {
        apiKey = prompt('Enter API Key (or leave empty for dev mode):') || '';
        updateStorageInfo();
    }
    return apiKey;
}

// A rejected key must be asked for again: keeping a mistyped one would fail
// every later request and count each of them as a failed login.
async function apiFetch(url, options) {
    const response = await fetch(url, options);
    if (response.status === 401) {
        apiKey = '';
    }
    return response;
}

async function memoryWriteHeaders() {
    const headers = {'Content-Type': 'application/json', 'X-API-Key': getApiKey()};
    const response = await apiFetch('/csrf-token', {method: 'POST', headers});
    if (!response.ok) throw new Error('Could not authorize the memory operation');
    const {csrf_token} = await response.json();
    if (typeof csrf_token !== 'string' || !csrf_token.trim()) {
        throw new Error('Could not authorize the memory operation');
    }
    return {...headers, 'X-CSRF-Token': csrf_token};
}

async function requestJson(url, {method = 'GET', body, memoryWrite = false} = {}) {
    const headers = memoryWrite ? await memoryWriteHeaders() : {'X-API-Key': getApiKey()};
    const options = {method, headers};
    if (body !== undefined) {
        headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(body);
    }
    const response = await apiFetch(url, options);
    if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
    const data = await response.json();
    if (memoryWrite && data?.status !== 'success') {
        throw new Error(data?.message || 'Memory operation failed');
    }
    return data;
}

async function showResponse(elementId, url, options, success, failure) {
    const output = document.getElementById(elementId);
    output.style.display = 'block';
    output.textContent = 'Loading...';
    try {
        const data = await requestJson(url, options);
        output.textContent = JSON.stringify(data, null, 2);
        showNotification(typeof success === 'function' ? success(data) : success);
    } catch (error) {
        output.textContent = 'Error: ' + error.message;
        showNotification(failure, true);
    }
}

async function executeQuery() {
    const query = document.getElementById('query').value;
    if (!query.trim()) {
        alert('Please enter a query');
        return;
    }
    const useMultihop = document.getElementById('use-multihop').checked;
    const useTools = document.getElementById('use-tools').checked;
    localStorage.setItem('crawllama_checkbox_multihop', useMultihop);
    localStorage.setItem('crawllama_checkbox_tools', useTools);
    return showResponse('query-response', '/query', {
        method: 'POST', body: {query, use_multihop: useMultihop, use_tools: useTools}
    }, 'Query executed', 'Query failed');
}

async function rememberValue() {
    const category = document.getElementById('memory-category').value;
    const value = document.getElementById('memory-value').value;
    if (!value.trim()) {
        alert('Please enter a value');
        return;
    }
    saveInput('category', category);
    return showResponse('memory-response', '/memory/remember', {
        method: 'POST', memoryWrite: true, body: {category, value}
    }, 'Memory saved', 'Failed to save');
}

async function recallCategory() {
    const category = document.getElementById('memory-category').value;
    saveInput('category', category);
    return showResponse('memory-response', `/memory/recall/${encodeURIComponent(category)}`, {},
        data => `Recalled ${data.count || 0} ${category} entries`, 'Recall failed');
}

async function forgetValue() {
    const category = document.getElementById('memory-category').value;
    const value = document.getElementById('memory-value').value.trim();
    if (!value && !confirm('No value specified. Clear entire category?')) return;
    return showResponse('memory-response', '/memory/forget', {
        method: 'DELETE', memoryWrite: true, body: {category, value: value || null}
    }, 'Memory deleted', 'Delete failed');
}

async function executeOSINT() {
    const query = document.getElementById('osint-query').value;
    if (!query.trim()) {
        alert('Please enter an OSINT query');
        return;
    }
    return showResponse('osint-response', '/osint/query', {
        method: 'POST', body: {query}
    }, 'OSINT query executed', 'OSINT query failed');
}

async function loadStats() {
    const container = document.getElementById('stats-container');
    container.innerHTML = '<div class="loading"></div>';

    try {
        const data = await requestJson('/stats');
        const uptimeMinutes = Number.isFinite(data?.uptime) ? Math.floor(data.uptime / 60) + 'm' : 'N/A';
        const cpuPercent = Number.isFinite(data?.resource_stats?.system?.cpu_percent)
            ? data.resource_stats.system.cpu_percent.toFixed(1) + '%'
            : 'N/A';
        const memoryPercent = Number.isFinite(data?.resource_stats?.system?.memory_percent)
            ? data.resource_stats.system.memory_percent.toFixed(1) + '%'
            : 'N/A';

        container.textContent = '';

        const statsGrid = document.createElement('div');
        statsGrid.className = 'stats-grid';

        function createStatCard(value, label) {
            const card = document.createElement('div');
            card.className = 'stat-card';

            const valueDiv = document.createElement('div');
            valueDiv.className = 'stat-value';
            valueDiv.textContent = value;

            const labelDiv = document.createElement('div');
            labelDiv.className = 'stat-label';
            labelDiv.textContent = label;

            card.appendChild(valueDiv);
            card.appendChild(labelDiv);
            return card;
        }

        statsGrid.appendChild(createStatCard(uptimeMinutes, 'Uptime'));
        statsGrid.appendChild(createStatCard(cpuPercent, 'CPU Usage'));
        statsGrid.appendChild(createStatCard(memoryPercent, 'Memory Usage'));

        const responseBlock = document.createElement('div');
        responseBlock.className = 'response';
        responseBlock.style.marginTop = '12px';
        responseBlock.textContent = JSON.stringify(data, null, 2);

        container.appendChild(statsGrid);
        container.appendChild(responseBlock);
    } catch (error) {
        container.textContent = '';
        const errorDiv = document.createElement('div');
        errorDiv.className = 'response';
        errorDiv.textContent = 'Error: ' + error.message;
        container.appendChild(errorDiv);
    }
}

function updateStorageInfo() {
    const theme = localStorage.getItem('crawllama_theme') || 'dark';
    document.getElementById('storage-theme').textContent = theme === 'dark' ? 'Dark' : 'Light';

    let inputCount = 0;
    const inputKeys = ['category'];
    inputKeys.forEach(key => {
        if (localStorage.getItem('crawllama_input_' + key)) inputCount++;
    });
    document.getElementById('storage-inputs').textContent = inputCount;

    const hasApiKey = apiKey ? 'Set' : 'None';
    document.getElementById('storage-apikey').textContent = hasApiKey;
}

function showStorageDetails() {
    const details = document.getElementById('storage-details');
    const allData = {};

    for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key.startsWith('crawllama_')) {
            if (['crawllama_api_key', 'crawllama_input_query', 'crawllama_input_osint', 'crawllama_input_memory'].includes(key)) continue;
            const value = localStorage.getItem(key);
            allData[key.replace('crawllama_', '')] = value;
        }
    }

    details.style.display = 'block';
    details.textContent = JSON.stringify(allData, null, 2);
    updateStorageInfo();
}

function clearAllStorage() {
    if (!confirm('Clear all saved data from browser? This cannot be undone.')) {
        return;
    }

    apiKey = '';
    const keysToRemove = [];
    for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key.startsWith('crawllama_')) {
            keysToRemove.push(key);
        }
    }

    keysToRemove.forEach(key => localStorage.removeItem(key));

    document.documentElement.setAttribute('data-theme', 'dark');
    document.getElementById('theme-text').textContent = 'Light Mode';

    document.getElementById('query').value = '';
    document.getElementById('osint-query').value = '';
    document.getElementById('memory-value').value = '';
    document.getElementById('use-multihop').checked = false;
    document.getElementById('use-tools').checked = true;

    document.getElementById('storage-details').style.display = 'none';

    updateStorageInfo();
    showNotification('All browser data cleared');
}

document.getElementById('action-toggleTheme').addEventListener('click', toggleTheme);
document.getElementById('action-showStorageDetails').addEventListener('click', showStorageDetails);
document.getElementById('action-clearAllStorage').addEventListener('click', clearAllStorage);
document.getElementById('action-executeQuery').addEventListener('click', executeQuery);
document.getElementById('action-rememberValue').addEventListener('click', rememberValue);
document.getElementById('action-recallCategory').addEventListener('click', recallCategory);
document.getElementById('action-forgetValue').addEventListener('click', forgetValue);
document.getElementById('action-executeOSINT').addEventListener('click', executeOSINT);
document.getElementById('action-loadStats').addEventListener('click', loadStats);
