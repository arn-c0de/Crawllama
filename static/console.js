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

function showNotification(message) {
    const notification = document.createElement('div');
    notification.style.cssText = `
        position: fixed;
        top: 80px;
        right: 20px;
        background: var(--success);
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
    return {...headers, 'X-CSRF-Token': csrf_token};
}

async function executeQuery() {
    const query = document.getElementById('query').value;
    const useMultihop = document.getElementById('use-multihop').checked;
    const useTools = document.getElementById('use-tools').checked;
    const responseDiv = document.getElementById('query-response');

    if (!query.trim()) {
        alert('Please enter a query');
        return;
    }

    localStorage.setItem('crawllama_checkbox_multihop', useMultihop);
    localStorage.setItem('crawllama_checkbox_tools', useTools);

    responseDiv.style.display = 'block';
    responseDiv.textContent = 'Loading...';

    try {
        const response = await apiFetch('/query', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-API-Key': getApiKey() || ''
            },
            body: JSON.stringify({
                query: query,
                use_multihop: useMultihop,
                use_tools: useTools
            })
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
        responseDiv.textContent = JSON.stringify(data, null, 2);
        showNotification('Query executed');
    } catch (error) {
        responseDiv.textContent = 'Error: ' + error.message;
        showNotification('Query failed');
    }
}

async function rememberValue() {
    const category = document.getElementById('memory-category').value;
    const value = document.getElementById('memory-value').value;
    const responseDiv = document.getElementById('memory-response');

    if (!value.trim()) {
        alert('Please enter a value');
        return;
    }

    saveInput('category', category);

    responseDiv.style.display = 'block';
    responseDiv.textContent = 'Loading...';

    try {
        const response = await apiFetch('/memory/remember', {
            method: 'POST',
            headers: await memoryWriteHeaders(),
            body: JSON.stringify({
                category: category,
                value: value
            })
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
        responseDiv.textContent = JSON.stringify(data, null, 2);
        showNotification('Memory saved');
    } catch (error) {
        responseDiv.textContent = 'Error: ' + error.message;
        showNotification('Failed to save');
    }
}

async function recallCategory() {
    const category = document.getElementById('memory-category').value;
    const responseDiv = document.getElementById('memory-response');

    saveInput('category', category);

    responseDiv.style.display = 'block';
    responseDiv.textContent = 'Loading...';

    try {
        const response = await apiFetch(`/memory/recall/${category}`, {
            headers: {
                'X-API-Key': getApiKey() || ''
            }
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
        responseDiv.textContent = JSON.stringify(data, null, 2);
        showNotification(`Recalled ${data.count || 0} ${category} entries`);
    } catch (error) {
        responseDiv.textContent = 'Error: ' + error.message;
        showNotification('Recall failed');
    }
}

async function forgetValue() {
    const category = document.getElementById('memory-category').value;
    // Whitespace-only input means "no value" (clear the category); the API
    // rejects a blank value with HTTP 422, so it must be sent as null.
    const value = document.getElementById('memory-value').value.trim();
    const responseDiv = document.getElementById('memory-response');

    if (!value) {
        if (!confirm('No value specified. Clear entire category?')) return;
    }

    responseDiv.style.display = 'block';
    responseDiv.textContent = 'Loading...';

    try {
        const response = await apiFetch('/memory/forget', {
            method: 'DELETE',
            headers: await memoryWriteHeaders(),
            body: JSON.stringify({
                category: category,
                value: value || null
            })
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
        responseDiv.textContent = JSON.stringify(data, null, 2);
        showNotification('Memory deleted');
    } catch (error) {
        responseDiv.textContent = 'Error: ' + error.message;
        showNotification('Delete failed');
    }
}

async function executeOSINT() {
    const query = document.getElementById('osint-query').value;
    const responseDiv = document.getElementById('osint-response');

    if (!query.trim()) {
        alert('Please enter an OSINT query');
        return;
    }


    responseDiv.style.display = 'block';
    responseDiv.textContent = 'Loading...';

    try {
        const response = await apiFetch('/osint/query', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-API-Key': getApiKey() || ''
            },
            body: JSON.stringify({
                query: query
            })
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
        responseDiv.textContent = JSON.stringify(data, null, 2);
        showNotification('OSINT query executed');
    } catch (error) {
        responseDiv.textContent = 'Error: ' + error.message;
        showNotification('OSINT query failed');
    }
}

async function loadStats() {
    const container = document.getElementById('stats-container');
    container.innerHTML = '<div class="loading"></div>';

    try {
        const response = await apiFetch('/stats', {
            headers: {
                'X-API-Key': getApiKey() || ''
            }
        });

        if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
        const data = await response.json();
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
