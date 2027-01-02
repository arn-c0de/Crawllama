// The chat app: sidebar, conversation and message box.
import {actions, parseCommand, search} from './actions.js';
import {answerText, errorText, hosts, limitsText, lookupLimits, passageList, report, stepLabel} from './answers.js';
import {api, hasApiKey, setApiKey, stream} from './api.js';
import {
    attempt, button, closeMenu, confirmDialog, copyText, download, h, icon, iconButton, promptDialog, showMenu, toast,
} from './dom.js';
import {formatNumber, language, t} from './i18n.js';
import {markdown} from './markdown.js';
import {palette} from './palette.js';
import * as panels from './panels.js';
import {needsTerms, RESEARCH} from './research.js';
import {sourcePanel, sourceQuery} from './sources.js';

const MODES = [
    ['auto', 'Automatic', 'Picks the effort by question'],
    ['low', 'Quick', 'One pass, for simple questions'],
    ['mid', 'Web search', 'One pass with a web search'],
    ['high', 'Thorough', 'Several linked searches'],
    ['offline', 'Without web', 'Only the model and this chat'],
];
const MAX_LENGTH = 5000;
const $ = id => document.getElementById(id);

const storage = {
    get(key) { try { return localStorage.getItem(`crawllama_${key}`); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(`crawllama_${key}`, value); } catch { /* storage blocked */ } },
    remove(key) { try { localStorage.removeItem(`crawllama_${key}`); } catch { /* storage blocked */ } },
};
// Earlier versions stored the key and typed queries permanently.
for (const key of ['api_key', 'input_query', 'input_osint', 'input_memory', 'input_category']) storage.remove(key);

const PAGE = 100;

const app = {
    state: {plugin_commands: []},
    chats: [],
    chat: null,          // the open chat with its messages, null for a new one
    runs: new Map(),     // chat id -> {steps, started, following}
    drafts: new Map(),
    positions: new Map(), // chat id -> {top, updated}, where reading stopped
    mode: MODES.some(([key]) => key === storage.get('mode')) ? storage.get('mode') : 'auto',
    tool: null,
    chosen: {of: null, numbers: []}, // results picked in the source panel, and the answer they belong to
    sourcesOf: null,     // an earlier answer whose sources are shown instead of the latest
    filter: '',
    unseen: 0, // answers finished while the tab was in the background
    shown: PAGE, // chats drawn in the sidebar
    found: new Map(), // chat id -> text around the match of a search

    hasMessages: () => Boolean(app.chat?.messages.length),
    theme: () => document.documentElement.dataset.theme ?? 'system',
    setTheme(theme) {
        if (theme === 'system') {
            delete document.documentElement.dataset.theme;
            storage.remove('theme');
        } else {
            document.documentElement.dataset.theme = theme;
            storage.set('theme', theme);
        }
    },

    refreshState: () => attempt(async () => {
        app.state = await api.get('/webui/state');
        drawTopbar();
        drawSidebar();
    }),
    redraw() {
        drawSidebar();
        drawTopbar();
        drawComposer();
        drawThread();
    },

    settings: start => panels.settings(app, start),
    modelDialog: wanted => panels.modelDialog(app, wanted),
    memory: () => panels.memory(app),
    status: () => panels.status(app),
    plugins: () => panels.plugins(app),
    documents: files => panels.documents(app, Array.isArray(files) ? files : []),
    pluginCommand: (name, args) => panels.pluginCommand(app, name, args),
    help: () => panels.help(app),
    exportMemory: panels.exportMemory,
    clearMemory: panels.clearMemory,

    newChat() { location.hash = ''; openChat(null); },
    useTool(tool, field = '') {
        app.tool = tool;
        app.chosen = {of: null, numbers: []};
        drawComposer();
        drawSources();
        if (!field || !$('tool-field')) return;
        $('tool-field').value = field;
        input().focus();
    },
    toggleSources: () => toggleSources(),

    async exportReport(format, message = app.chat?.messages.findLast(item => item.role === 'assistant' && !item.error)) {
        if (!message) return toast(t('This chat has no answer to export yet'));
        await attempt(async () => {
            const report = await api.get(`/chats/${app.chat.id}/messages/${message.id}/report?format=${format}`);
            download(report.filename, report.content, format === 'md' ? 'text/markdown' : 'text/plain');
        });
    },
    exportChat() {
        const {title, messages} = app.chat;
        const parts = messages.map(message => message.role === 'user'
            ? `## ${t('You')}\n\n${message.content}`
            : `## CrawlLama\n\n${message.content || errorText(message.error)}`);
        const name = title.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'chat';
        download(`${name}.md`, `# ${title}\n\n${parts.join('\n\n')}\n`, 'text/markdown');
    },
    saveChat: () => toast(t('Chats are saved automatically')),
    async reloadChat() { if (app.chat?.id) await openChat(app.chat.id); },
    async clearChat() {
        const {id} = app.chat;
        if (!await confirmDialog(t('Clear this chat?'), t('All messages and the context of this chat are deleted.'), t('Clear chat'))) return;
        await attempt(async () => {
            const result = await api.post(`/chats/${id}/clear`);
            if (app.chat?.id === id) app.chat.messages = [];
            updateSummary(result.chat);
            drawThread();
            toast(result.memory_entries ? t('Chat and memory cleared') : t('Chat cleared'));
        });
    },
    async clearCache() {
        if (!await confirmDialog(t('Clear cache?'), t('Saved search results and answers are deleted. Chats stay.'), t('Clear cache'))) return false;
        return attempt(async () => {
            await api.post('/cache/clear');
            toast(t('Cache cleared'));
        });
    },
    async deleteAllChats() {
        if (!await confirmDialog(t('Delete all chats?'), t('This cannot be undone.'), t('Delete all chats'))) return false;
        return attempt(async () => {
            await api.delete('/chats');
            app.chats = [];
            app.newChat();
            toast(t('All chats deleted'));
        });
    },
    async clearAll() {
        if (!await confirmDialog(t('Delete everything?'), t('All your chats, the cache and your memory are deleted. This cannot be undone.'), t('Delete everything'))) return false;
        return attempt(async () => {
            await api.delete('/chats');
            app.chats = [];
            app.newChat();
            await api.post('/cache/clear');
            await panels.forgetMemory('all');
            toast(t('Everything deleted'));
        });
    },
    async unloadModel() {
        await attempt(async () => {
            await api.post('/webui/model/unload');
            toast(t('Model unloaded. The next question loads it again.'));
        });
    },
    async restart() {
        await attempt(async () => {
            const result = await panels.busy(t('Restarting the agent'), () => api.post('/webui/restart'));
            toast(result.failed_plugins.length
                ? t('Restarted, but these plugins failed: {names}', {names: result.failed_plugins.join(', ')}) : t('Agent restarted'));
        });
        await app.refreshState();
    },
    async signOut() {
        if (!hasApiKey()) return toast(t('You are working without a key. Just close the tab.'));
        setApiKey('');
        location.reload();
    },
};

// ---------- sidebar ----------

/** Another tab or device may have changed the chats meanwhile. */
async function syncChats() {
    if (!app.state || document.hidden || Date.now() - syncedAt < 5000) return;
    syncedAt = Date.now();
    try {
        const {chats} = await api.get('/chats');
        app.chats = chats;
        drawSidebar();
        const {chat} = app;
        if (!chat || app.runs.has(chat.id) || $('thread').querySelector('textarea')) return;
        const summary = chats.find(other => other.id === chat.id);
        if (summary && summary.updated === chat.updated && !summary.running) return;
        const fresh = summary && await api.get(`/chats/${chat.id}`);
        if (app.chat !== chat || app.runs.has(chat.id)) return;
        if (!fresh) {
            toast(t('This chat was deleted elsewhere'));
            return app.newChat();
        }
        app.chat = fresh;
        if (fresh.running) follow(fresh.id, 'GET', `/chats/${fresh.id}/events`);
        drawTopbar();
        drawThread({keepPosition: true});
        saveDraft();
        drawComposer();
    } catch { /* the next request reports a lost connection */ }
}
let syncedAt = 0;

const isNarrow = () => matchMedia('(max-width: 800px)').matches;

function toggleSidebar(open) {
    if (isNarrow()) document.body.classList.toggle('drawer-open', open);
    else {
        const hidden = document.body.classList.toggle('sidebar-hidden', open === undefined ? undefined : !open);
        storage.set('sidebar', hidden ? 'hidden' : 'open');
    }
}

function updateSummary(summary) {
    const existing = app.chats.find(chat => chat.id === summary.id);
    if (existing) Object.assign(existing, summary);
    else app.chats.push(summary);
    app.chats.sort((a, b) => b.updated.localeCompare(a.updated));
    if (app.chat?.id === summary.id) Object.assign(app.chat, {title: summary.title, pinned: summary.pinned, updated: summary.updated});
    drawSidebar();
    drawTopbar();
}

function groups(chats) {
    const midnight = new Date().setHours(0, 0, 0, 0);
    const day = 86_400_000;
    const labels = [
        ['Today', midnight], ['Yesterday', midnight - day], ['Last 7 days', midnight - 7 * day],
        ['Last 30 days', midnight - 30 * day], ['Older', -Infinity],
    ];
    const result = [['Pinned', chats.filter(chat => chat.pinned)], ...labels.map(([label]) => [label, []])];
    for (const chat of chats) {
        if (chat.pinned) continue;
        const index = labels.findIndex(([, start]) => Date.parse(chat.updated) >= start);
        result[index + 1][1].push(chat);
    }
    return result.filter(([, items]) => items.length);
}

function chatMenu(anchor, chat) {
    showMenu(anchor, [
        {label: t('Rename'), icon: 'edit', run: () => renameChat(chat)},
        {label: chat.pinned ? t('Unpin') : t('Pin'), icon: 'pin', run: () => attempt(async () =>
            updateSummary(await api.patch(`/chats/${chat.id}`, {pinned: !chat.pinned})))},
        {label: t('Delete'), icon: 'trash', danger: true, run: () => deleteChat(chat)},
    ]);
}

async function renameChat(chat) {
    const title = await promptDialog(t('Rename chat'), t('Title'), chat.title, t('Save'), {maxlength: 120});
    if (title) await attempt(async () => updateSummary(await api.patch(`/chats/${chat.id}`, {title})));
}

async function deleteChat(chat) {
    if (!await confirmDialog(t('Delete chat?'), chat.title || t('New chat'), t('Delete'))) return;
    await attempt(async () => {
        await api.delete(`/chats/${chat.id}`);
        app.chats = app.chats.filter(other => other.id !== chat.id);
        app.drafts.delete(chat.id);
        if (app.chat?.id === chat.id) app.newChat();
        else drawSidebar();
    });
}

function chatList() {
    const needle = app.filter.trim().toLowerCase();
    const visible = app.chats.filter(chat => (chat.title || t('New chat')).toLowerCase().includes(needle) || (needle && app.found.has(chat.id)));
    return h('nav', {class: 'chat-list', 'aria-label': t('Chats')},
        groups(visible.slice(0, app.shown)).map(([label, chats]) => h('section', {}, h('h2', {}, t(label)), h('ul', {}, chats.map(chat => {
            const current = app.chat?.id === chat.id;
            const more = iconButton('more', t('Options for {title}', {title: chat.title || t('New chat')}),
                () => chatMenu(more, chat), {'aria-haspopup': 'menu'});
            return h('li', {class: current ? 'current' : ''},
                h('a', {href: `#/c/${chat.id}`, 'aria-current': current ? 'page' : null, title: chat.title, onclick: toggleSidebarOnPhone},
                    h('span', {}, chat.title || t('New chat'),
                        needle && app.found.has(chat.id) && h('small', {}, app.found.get(chat.id))),
                    (app.runs.has(chat.id) || chat.running) && h('span', {class: 'spinner', role: 'img', 'aria-label': t('Answer in progress')})),
                app.state.can_write && more);
        })))),
        visible.length > app.shown && h('button', {type: 'button', class: 'text-button', onclick: () => { app.shown += PAGE; drawChats(); }},
            t('Show more ({n})', {n: formatNumber(visible.length - app.shown)})),
        !visible.length && h('p', {class: 'muted empty'}, needle ? t('Nothing found') : t('Your chats appear here.')));
}

/** Only the list: a search must not replace the field that is being typed into. */
function drawChats() {
    const old = document.querySelector('.chat-list');
    if (!old) return drawSidebar();
    const list = chatList();
    const scroll = old.scrollTop;
    old.replaceWith(list);
    list.scrollTop = scroll;
}

function drawSidebar() {
    const scroll = document.querySelector('.chat-list')?.scrollTop ?? 0;
    const searching = document.activeElement?.classList.contains('chat-search');
    const caret = searching ? document.activeElement.selectionStart : 0;
    const field = h('input', {
        type: 'search', class: 'chat-search', placeholder: t('Search chats'), 'aria-label': t('Search chats'), value: app.filter,
        oninput: event => { app.filter = event.target.value; searchMessages(); drawChats(); },
    });
    const link = (name, label, run) => h('button', {type: 'button', onclick: () => { toggleSidebarOnPhone(); run(); }}, icon(name), t(label));
    const list = chatList();
    $('sidebar').replaceChildren(
        h('div', {class: 'sidebar-head'},
            h('a', {href: '#', class: 'brand', onclick: event => { event.preventDefault(); app.newChat(); }},
                h('img', {src: '/static/logo.png', alt: '', width: 28, height: 28}), 'CrawlLama'),
            iconButton('sidebar', t('Hide sidebar'), () => toggleSidebar(false))),
        h('button', {type: 'button', class: 'new-chat', onclick: () => { toggleSidebarOnPhone(); app.newChat(); }}, icon('edit'), t('New chat')),
        field, list,
        h('div', {class: 'sidebar-foot'}, link('memory', 'Memory', app.memory), app.state.is_admin && link('file', 'Documents', app.documents),
            link('plugin', 'Plugins', app.plugins),
            link('status', 'Status', app.status), link('settings', 'Settings', () => app.settings()), link('help', 'Help', app.help)));
    list.scrollTop = scroll;
    if (searching) {
        field.focus();
        field.setSelectionRange(caret, caret);
    }
}

let searchTimer = 0;

/** Titles are filtered here at once, message texts by the server shortly after. */
function searchMessages() {
    clearTimeout(searchTimer);
    app.found = new Map();
    const text = app.filter.trim();
    if (text.length < 2) return;
    searchTimer = setTimeout(async () => {
        try {
            const {results} = await api.get(`/chats/search?q=${encodeURIComponent(text)}`);
            if (app.filter.trim() !== text) return;
            app.found = new Map(results.map(hit => [hit.id, hit.snippet]));
            drawChats();
        } catch (error) { toast(error.message, 'error'); }
    }, 300);
}

function toggleSidebarOnPhone() { document.body.classList.remove('drawer-open'); }

// ---------- top bar ----------

function drawTopbar() {
    const {state, chat} = app;
    document.title = `${app.unseen ? `(${app.unseen}) ` : ''}${chat?.title ? `${chat.title} – ` : ''}CrawlLama`;
    const model = h('button', {
        type: 'button', class: 'model-button', title: t('Switch model'), 'aria-haspopup': 'menu', disabled: !state.is_admin,
        onclick: () => modelMenu(model),
    }, h('span', {}, state.model || t('No model')), state.is_admin && icon('chevron'));
    const more = iconButton('more', t('Chat options'), () => showMenu(more, [
        chat?.id && state.can_write && {label: t('Rename'), icon: 'edit', run: () => renameChat(chat)},
        app.hasMessages() && {label: t('Export whole chat'), icon: 'download', run: app.exportChat},
        app.hasMessages() && {label: t('Export answer as Markdown'), icon: 'download', run: () => app.exportReport('md')},
        app.hasMessages() && {label: t('Export answer as text'), icon: 'download', run: () => app.exportReport('txt')},
        chat?.id && {label: t('Context usage'), icon: 'status', run: app.status},
        app.hasMessages() && state.can_write && {label: t('Clear chat'), icon: 'trash', danger: true, run: app.clearChat},
        chat?.id && state.can_write && {label: t('Delete chat'), icon: 'trash', danger: true, run: () => deleteChat(chat)},
    ]), {'aria-haspopup': 'menu'});
    $('topbar').replaceChildren(
        iconButton('sidebar', t('Show sidebar'), () => toggleSidebar(true), {class: 'show-sidebar'}),
        iconButton('edit', `${t('New chat')} (Ctrl+Shift+O)`, () => app.newChat(), {class: 'show-sidebar'}),
        model,
        h('div', {class: 'spacer'}),
        iconButton('search', `${t('Search actions and chats')} (Ctrl+K)`, () => palette(app)),
        iconButton('sources', t('Show or hide sources'), () => toggleSources(), {class: 'show-sources', 'aria-controls': 'sources'}),
        chat?.id ? more : '');
}

async function modelMenu(anchor) {
    if (anchor.getAttribute('aria-expanded') === 'true') return closeMenu();
    let info;
    try {
        info = await api.get('/webui/models');
    } catch (error) { return toast(error.message, 'error'); }
    const local = info.provider === 'ollama';
    const names = local ? info.installed : info.providers.find(provider => provider.name === info.provider)?.suggestions ?? [];
    showMenu(anchor, [
        {heading: local ? t('Installed in Ollama') : t('Models')},
        ...names.map(name => ({
            label: name, checked: panels.isCurrentModel(name, info),
            run: () => name !== info.model && panels.switchModel(app, name),
        })),
        info.error && local && h('p', {class: 'menu-note'}, t(info.error)),
        h('hr'),
        {label: t('All providers and models'), icon: 'globe', run: () => app.modelDialog()},
        {label: t('Model settings'), icon: 'settings', run: () => app.settings('llm')},
        local && {label: t('Free model memory'), icon: 'server', run: app.unloadModel},
    ]);
}

// ---------- conversation ----------

function userMessage(message, editable) {
    const text = h('div', {class: 'bubble-text'}, message.content);
    const body = h('div', {class: 'bubble'}, text);
    if (message.content.length > 900 || message.content.split('\n').length > 12) {
        text.classList.add('clamped');
        const toggle = h('button', {type: 'button', class: 'text-button', 'aria-expanded': 'false', onclick: () => {
            const clamped = text.classList.toggle('clamped');
            toggle.setAttribute('aria-expanded', String(!clamped));
            toggle.firstChild.data = clamped ? t('Show all') : t('Show less');
            if (clamped) body.scrollIntoView({block: 'nearest'});
        }}, t('Show all'), icon('chevron'));
        body.append(toggle);
    }
    const node = h('article', {class: 'message user', 'aria-label': t('You')}, body);
    if (editable) node.append(h('div', {class: 'message-actions'},
        iconButton('copy', t('Copy'), () => copyText(message.content)),
        iconButton('edit', t('Edit'), () => editMessage(node, message), {class: 'edit-message'})));
    return node;
}

function editMessage(node, message) {
    drawn.delete(message); // the form takes the place of its content
    const area = h('textarea', {value: message.content, maxlength: MAX_LENGTH, 'aria-label': t('Edit message')});
    const submit = () => {
        const text = area.value.trim();
        if (text) send(text, message.id);
    };
    node.replaceChildren(h('form', {class: 'edit-form', onsubmit: event => { event.preventDefault(); submit(); }}, area,
        h('div', {class: 'row'}, h('small', {class: 'muted'}, t('Later messages are replaced.')),
            button(t('Cancel'), drawThread), h('button', {type: 'submit', class: 'button primary'}, t('Send')))));
    area.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
        if (event.key === 'Escape') drawThread();
    });
    area.style.height = `${Math.min(area.scrollHeight + 2, 320)}px`;
    area.focus();
}

/** *basis*: the sources an answer about chosen results refers to with its [1]. */
function assistantMessage(message, question, {last, basis}) {
    const sources = message.sources ?? basis;
    const idle = !app.runs.has(app.chat.id);
    const retry = question && idle && app.state.can_write
        && iconButton('retry', t('Answer again'), () => send(question.content, question.id));
    if (message.error) {
        return h('article', {class: 'message assistant'},
            h('div', {class: `notice ${message.error === 'cancelled' ? '' : 'error'}`}, errorText(message.error),
                h('div', {class: 'row'},
                    retry && last && button(t('Try again'), () => send(question.content, question.id), {iconName: 'retry'}),
                    ['llm_unavailable', 'model_missing'].includes(message.error) && app.state.is_admin && button(t('Choose a model'), () => app.modelDialog()))));
    }
    const menu = iconButton('download', t('Export'), () => showMenu(menu, [
        {label: 'Markdown (.md)', run: () => app.exportReport('md', message)},
        {label: t('Text (.txt)'), run: () => app.exportReport('txt', message)},
    ]), {'aria-haspopup': 'menu'});
    const extras = h('div', {});
    const toggles = [];
    const addToggle = (label, build) => {
        let panel = null;
        const toggle = h('button', {type: 'button', class: 'text-button', 'aria-expanded': 'false', onclick: () => {
            if (panel) { panel.remove(); panel = null; } else { panel = build(); extras.append(panel); reveal(panel, toggle); }
            toggle.setAttribute('aria-expanded', String(Boolean(panel)));
        }}, label, icon('chevron'));
        toggles.push(toggle);
    };
    if (message.sources?.length) toggles.push(h('button', {type: 'button', class: 'text-button', 'aria-controls': 'sources', onclick: () => {
        const shown = sourcesVisible() && sourceMessage() === message;
        app.sourcesOf = message.id;
        drawSources();
        toggleSources(!shown);
    }}, icon('sources'), message.sources.length === 1 ? t('{n} source', {n: 1}) : t('{n} sources', {n: message.sources.length}), h('small', {class: 'hosts'}, hosts(message))));
    if (message.passages?.length) addToggle(t('Passages found: {n}', {n: message.passages.length}), () => passageList(message.passages));
    const limits = limitsText(message.content);
    if (limits) addToggle(t('Lookup limits'), () => lookupLimits(limits));
    if (message.report && app.state.show_report) addToggle(t('Details'), () => report(message.report));
    return h('article', {class: 'message assistant', 'aria-label': 'CrawlLama'},
        // Without this the chosen mode would be replaced unnoticed.
        message.report?.degraded && message.report.mode === 'high' && h('div', {class: 'notice'},
            t('The computer was busy, so this is a quick search instead of a thorough one.'),
            h('div', {class: 'row'}, retry && last && button(t('Search thoroughly again'), () => send(question.content, question.id, 'high'), {iconName: 'retry'}))),
        h('div', {class: 'prose'}, markdown(answerText({...message, sources}), {sources})),
        h('div', {class: 'message-actions always'}, iconButton('copy', t('Copy'), () => copyText(message.content)),
            last && retry, menu, toggles),
        extras);
}

/** Scroll an opened *panel* into view, but never so far that its *toggle* leaves the screen. */
function reveal(panel, toggle) {
    const thread = panel.closest('#thread');
    if (!thread) return;
    const {top, bottom} = thread.getBoundingClientRect();
    const hidden = panel.getBoundingClientRect().bottom + 24 - bottom;
    const room = toggle.getBoundingClientRect().top - top - 16;
    if (hidden > 0 && room > 0) thread.scrollBy({top: Math.min(hidden, room)});
}

// ---------- sources ----------

// Next to the conversation on wide screens, over it on narrow ones.
const sourcesBeside = () => matchMedia('(min-width: 1181px)').matches;
const sourcesVisible = () => document.body.classList.contains('has-sources')
    && (sourcesBeside() ? !document.body.classList.contains('sources-hidden') : document.body.classList.contains('sources-drawer'));
const latestSources = () => app.chat?.messages.findLast(message => message.sources?.length);
const sourceMessage = () => app.chat?.messages.find(message => message.id === app.sourcesOf && message.sources?.length) ?? latestSources();

function toggleSources(open = !sourcesVisible()) {
    if (sourcesBeside()) {
        document.body.classList.toggle('sources-hidden', !open);
        storage.set('sources', open ? 'open' : 'hidden');
    } else document.body.classList.toggle('sources-drawer', open);
}

/** The chosen numbers. They end with a newer search, because the agent then numbers that one. */
function chosenSources() {
    return app.chosen.numbers.length && app.chosen.of === latestSources()?.id ? app.chosen.numbers : [];
}

function chooseSources(numbers, options) {
    app.chosen = {of: latestSources()?.id, numbers: [...numbers].sort((a, b) => a - b)};
    if (numbers.length) app.tool = null;
    drawComposer(options);
    drawSources();
}

let panel = null; // {key, node, update} of the sources on screen

function drawSources() {
    const message = sourceMessage();
    document.body.classList.toggle('has-sources', Boolean(message));
    if (!message) {
        panel = null;
        document.body.classList.remove('sources-drawer');
        $('sources').replaceChildren();
        return;
    }
    const outdated = message !== latestSources();
    const key = JSON.stringify([app.chat.id, message.id, outdated, app.state.can_write, language()]);
    if (panel?.key !== key) {
        const sendChosen = text => {
            document.body.classList.remove('sources-drawer');
            send(text);
        };
        panel = {key, ...sourcePanel({
            sources: message.sources, text: answerText(message), queries: message.report?.search_queries ?? [],
            canAsk: !outdated && app.state.can_write, canSearch: app.state.can_write, outdated,
        }, {
            close: () => toggleSources(false),
            choose: numbers => chooseSources(numbers, {focus: false}),
            summarize: () => sendChosen(sourceQuery(chosenSources())),
            compare: () => {
                const [first, second] = chosenSources();
                sendChosen(t('compare source {first} and {second}', {first, second}));
            },
            ask: () => { document.body.classList.remove('sources-drawer'); input()?.focus(); },
            site: host => {
                document.body.classList.remove('sources-drawer');
                saveDraft();
                app.useTool(RESEARCH.find(tool => tool.id === 'site'), host);
            },
            latest: () => { app.sourcesOf = null; drawSources(); },
        })};
        $('sources').replaceChildren(panel.node);
    }
    panel.update({chosen: outdated ? [] : chosenSources(), busy: app.runs.has(app.chat.id)});
}

function runView(run) {
    const waiting = !run.steps.length;
    const latest = run.steps.at(-1);
    // A model step is reported when it ends, every other step when it begins.
    const between = latest?.step === 'llm';
    const others = [...app.runs.keys()].some(id => id !== app.chat?.id);
    const label = run.lost ? t('Connection lost, reconnecting …') : run.stopping ? t('Stopping after the current step…')
        : waiting ? (others ? t('Waiting for another chat to finish') : t('Waiting for the agent')) : run.writing ? t('Writing the answer') : between ? t('Working on the answer') : stepLabel(latest, run.steps.some(step => step.step === 'llm'));
    // Waiting is part of the model step that is listed when it ends.
    const past = (between || run.writing ? run.steps : run.steps.slice(0, -1)).filter(step => step.step !== 'waiting');
    const seconds = Math.floor((Date.now() - run.started) / 1000);
    return h('article', {id: 'run', class: 'message assistant running'},
        h('div', {class: 'run-now', role: 'status'}, h('span', {class: 'spinner'}), h('span', {}, label),
            h('time', {class: 'muted', 'aria-hidden': 'true'}, `${seconds} s`)),
        past.length > 0 && h('ol', {class: 'run-steps'}, past.slice(-6).map(step => h('li', {}, icon('check'), stepLabel(step)))),
        h('div', {id: 'draft', class: 'prose draft'}, markdown(run.draft)));
}

function emptyThread() {
    const tool = id => RESEARCH.find(item => item.id === id);
    const card = (name, label, hint, run) => h('button', {type: 'button', class: 'suggestion', onclick: run}, icon(name),
        h('span', {}, t(label), h('small', {}, t(hint))));
    return h('div', {class: 'welcome'},
        h('img', {src: '/static/logo.png', alt: '', width: 72, height: 72}),
        h('h1', {}, t('What do you want to find out?')),
        app.state.can_write ? h('div', {class: 'suggestions'},
            card('search', 'Research a topic', 'Several linked searches with sources', () => { setMode('high'); focusInput(); }),
            card('globe', 'Check a domain', 'DNS, owner and technology', () => app.useTool(tool('domain'))),
            card('mail', 'Check an email address', 'Domain, leaks and mentions', () => app.useTool(tool('email'))),
            card('link', 'Search one website', 'Only results from this domain', () => app.useTool(tool('site'))))
            : h('p', {class: 'notice'}, t('Your key may only read. Ask an administrator for the user role to start chats.')));
}

// Finished messages keep their nodes: redrawing a long chat is slow, and it
// would close opened source lists and drop a text selection.
const drawn = new WeakMap(); // message -> {key, node}

function reuse(message, facts, build) {
    const key = JSON.stringify([language(), app.state.can_write, app.state.is_admin, app.state.show_report, ...facts]);
    const known = drawn.get(message);
    if (known?.key === key) return known.node;
    const node = build();
    drawn.set(message, {key, node});
    return node;
}

/** Make *nodes* the children of *parent* without touching those already in place. */
function arrange(parent, nodes) {
    let next = parent.firstChild;
    for (const node of nodes) {
        if (node === next) next = next.nextSibling;
        else parent.insertBefore(node, next);
    }
    while (next) {
        const after = next.nextSibling;
        next.remove();
        next = after;
    }
}

/** How far the end of the conversation is below the visible part, in pixels. */
const fromEnd = thread => thread.scrollHeight - thread.scrollTop - thread.clientHeight;

function drawThread({keepPosition = false} = {}) {
    const thread = $('thread');
    const {chat} = app;
    const atEnd = fromEnd(thread) < 80;
    const position = thread.scrollTop;
    document.body.classList.toggle('is-empty', !app.hasMessages());
    drawSources();
    if (!app.hasMessages()) {
        thread.replaceChildren(emptyThread());
        return;
    }
    const run = app.runs.get(chat.id);
    thread.classList.toggle('busy', Boolean(run));
    let question = null;
    let found = null; // the message with the search results known at this point
    const nodes = chat.messages.map((message, index) => {
        const last = index === chat.messages.length - 1;
        if (message.role === 'user') {
            question = message;
            const node = reuse(message, [], () => userMessage(message, app.state.can_write));
            // The server was stopped before it could answer.
            return last && !run ? [node, h('article', {class: 'message assistant'}, h('div', {class: 'notice'}, t('This question was not answered.'),
                app.state.can_write && h('div', {class: 'row'}, button(t('Try again'), () => send(message.content, message.id), {iconName: 'retry'}))))] : node;
        }
        const asked = question;
        if (message.sources?.length) found = message;
        const basis = message.report?.complexity === 'result_reference' ? found : null;
        return reuse(message, [asked?.id, last, basis?.id, last && !run],
            () => assistantMessage(message, asked, {last, basis: basis?.sources}));
    });
    let column = thread.querySelector(':scope > .column');
    if (!column) {
        column = h('div', {class: 'column'});
        thread.replaceChildren(column);
    }
    arrange(column, [...nodes.flat(), ...(run ? [runView(run)] : [])]);
    thread.scrollTop = keepPosition && !atEnd ? position : thread.scrollHeight;
}

/** Draw a finished answer and start reading at its question, not at its end. */
function showAnswer() {
    const thread = $('thread');
    const following = fromEnd(thread) < 80;
    drawThread({keepPosition: true});
    const question = [...thread.querySelectorAll('.message.user')].at(-1);
    if (following && question) thread.scrollTop += question.getBoundingClientRect().top - thread.getBoundingClientRect().top - 16;
}

function drawRun() {
    const run = app.runs.get(app.chat?.id);
    const node = $('run');
    if (!run || !node) return;
    const thread = $('thread');
    const atEnd = fromEnd(thread) < 80;
    node.replaceWith(runView(run));
    if (atEnd) thread.scrollTop = thread.scrollHeight;
}

let draftTimer = 0;

// Long answers take longer to draw: leave the browser time in between.
const draftDelay = () => 80 + Math.min(900, (app.runs.get(app.chat?.id)?.draft.length ?? 0) / 40);

/** Redraw the growing answer a few times per second, however fast it arrives. */
function scheduleDraft() {
    draftTimer ||= setTimeout(() => {
        draftTimer = 0;
        const run = app.runs.get(app.chat?.id);
        const node = $('draft');
        if (!run || !node) return;
        const thread = $('thread');
        const atEnd = fromEnd(thread) < 80;
        // Only the end grows: blocks that did not change stay as they are.
        const blocks = markdown(run.draft);
        const before = [...node.childNodes];
        let same = 0;
        while (same < blocks.length && before[same]?.isEqualNode(blocks[same])) same += 1;
        for (const old of before.slice(same)) old.remove();
        node.append(...blocks.slice(same));
        if (atEnd) thread.scrollTop = thread.scrollHeight;
    }, draftDelay());
}

// Only the clock: rebuilding the node each second would be announced again.
setInterval(() => {
    const run = app.runs.get(app.chat?.id);
    const clock = document.querySelector('#run time');
    if (run && clock) clock.textContent = `${Math.floor((Date.now() - run.started) / 1000)} s`;
}, 1000);

// ---------- opening and answering ----------

let opening = 0;
const preparing = new Set();

function savePosition() {
    const {chat} = app;
    if (!chat?.id) return;
    const thread = $('thread');
    const atEnd = fromEnd(thread) < 80;
    if (atEnd) app.positions.delete(chat.id);
    else app.positions.set(chat.id, {top: thread.scrollTop, updated: chat.updated});
}

async function openChat(id) {
    const ticket = ++opening;
    saveDraft();
    if (!id) {
        savePosition();
        app.chat = null;
        $('thread').classList.remove('opening');
    }
    else {
        $('thread').classList.add('opening');
        try {
            const chat = await api.get(`/chats/${id}`);
            if (ticket !== opening) return;
            savePosition();
            app.chat = chat;
            if (chat.running && !app.runs.has(id)) follow(id, 'GET', `/chats/${id}/events`);
        } catch (error) {
            if (ticket !== opening) return;
            toast(error.message, 'error');
            if (error.status === 404) app.newChat();
            else {
                // The address names the chat on screen, so that another click tries again.
                history.replaceState(null, '', app.chat ? `#/c/${app.chat.id}` : '#');
                if (!$('composer').hasChildNodes()) app.redraw();
            }
            return;
        } finally {
            if (ticket === opening) $('thread').classList.remove('opening');
        }
    }
    app.tool = null;
    app.sourcesOf = null;
    document.body.classList.remove('sources-drawer');
    app.redraw();
    // Continue where reading stopped, unless something new was written since.
    const position = app.positions.get(id);
    if (position && position.updated === app.chat?.updated) $('thread').scrollTop = position.top;
}

/** Follow an answer until it is finished, whichever chat is open meanwhile. */
async function follow(id, method, url, body, started = Date.now()) {
    const run = {steps: [], started, lost: false, stopping: false, draft: '', writing: false, saved: false};
    app.runs.set(id, run);
    let finished = false;
    let failure = null;
    try {
        await stream(method, url, body, event => {
            const open = app.chat?.id === id;
            if (event.type === 'step') {
                if (event.step === 'started' || run.steps.length) run.steps.push(event);
                run.writing = false;
                if (open) drawRun();
            } else if (event.type === 'draft') {
                run.draft = event.reset ? event.text : run.draft + event.text;
                if (event.text && !run.writing) {
                    run.writing = true;
                    if (open) drawRun();
                } else if (open) scheduleDraft();
            } else if (event.type === 'user') {
                run.saved = true;
                updateSummary(event.chat);
                if (open) {
                    const index = app.chat.messages.findIndex(message => message.pending || message.id === event.message.id);
                    if (index >= 0) app.chat.messages[index] = event.message;
                    else app.chat.messages.push(event.message);
                }
            } else if (event.type === 'done') {
                finished = true;
                app.runs.delete(id);
                updateSummary({...event.chat, running: false});
                if (open && !app.chat.messages.some(message => message.id === event.message.id)) app.chat.messages.push(event.message);
                if (open && event.message.sources?.length) app.sourcesOf = null;
                if (document.hidden) {
                    app.unseen += 1;
                    drawTopbar();
                }
                if (!open) toast(t('Answer ready: {title}', {title: event.chat.title}));
            } else if (event.type === 'error') {
                failure = new Error(errorText(event.error));
            }
        });
    } catch (error) { failure = error; }
    // The server goes on with a question it has saved, so a lost connection does not end the answer.
    if (!finished && failure?.status === 0 && (run.saved || method === 'GET')) {
        const chat = await reconnect(id, run);
        if (chat?.running) return follow(id, 'GET', `/chats/${id}/events`, undefined, started);
        if (chat) {
            failure = null;
            syncedAt = 0;
            if (app.chat?.id !== id && chat.messages.at(-1)?.role === 'assistant') toast(t('Answer ready: {title}', {title: chat.title}));
        }
    }
    // A question sent right after "done" already has a run of its own.
    if (app.runs.get(id) === run) app.runs.delete(id);
    const summary = app.chats.find(chat => chat.id === id);
    if (summary) summary.running = false;
    drawSidebar();
    if (finished) {
        if (app.chat?.id === id) { showAnswer(); drawComposer(); }
        return true;
    }
    // The run may have ended before this connection did: show what was saved.
    if (failure && failure.status !== 404) toast(failure.message, 'error');
    if (app.chat?.id === id) {
        const ticket = opening;
        try {
            const chat = await api.get(`/chats/${id}`);
            if (ticket !== opening || app.chat?.id !== id || app.runs.has(id)) return false;
            app.chat = chat;
            if (chat.running && failure?.status === undefined) {
                setTimeout(() => {
                    if (ticket === opening && !app.runs.has(id)) follow(id, 'GET', `/chats/${id}/events`);
                }, 2000);
            }
        } catch { /* the error was already shown */ }
        drawThread();
        drawComposer();
    }
    return false;
}

/** Wait up to a minute for the server. Returns the chat, or null if it stays away. */
async function reconnect(id, run) {
    run.lost = true;
    for (let attempts = 0; attempts < 30; attempts += 1) {
        if (app.chat?.id === id) drawRun();
        await new Promise(resolve => setTimeout(resolve, 2000));
        if (app.runs.get(id) !== run) return null;
        try {
            return await api.get(`/chats/${id}`);
        } catch (error) {
            if (error.status) return null;
        }
    }
    return null;
}

/** Send a message. With *replaceFrom*, that message and all later ones are replaced. */
async function send(text, replaceFrom, mode = app.mode) {
    const origin = app.chat?.id ?? '';
    const ticket = opening;
    const hash = location.hash;
    const stillHere = () => opening === ticket && location.hash === hash;
    if (app.runs.has(origin) || preparing.has(origin)) return false;
    let chat;
    preparing.add(origin);
    try {
        if (needsTerms(text) && !app.state.osint_accepted && !await panels.osintTerms(app)) return false;
        if (!stillHere() || (app.chat?.id ?? '') !== origin) return false;

        chat = app.chat;
        if (!chat) {
            try {
                chat = await api.post('/chats');
            } catch (error) {
                toast(error.message, 'error');
                return false;
            }
            if (stillHere()) {
                app.drafts.set(chat.id, input()?.value ?? '');
                app.drafts.delete(origin);
                app.chat = chat;
                history.replaceState(null, '', `#/c/${chat.id}`);
            }
            const {id, title, pinned, created, updated} = chat;
            updateSummary({id, title, pinned, created, updated});
        }
    } finally {
        preparing.delete(origin);
    }
    const {id, messages} = chat;
    const previous = messages.slice();
    if (replaceFrom) {
        const index = messages.findIndex(message => message.id === replaceFrom);
        if (index < 0) return false;
        messages.splice(index);
    }
    const pending = {id: 'pending', role: 'user', content: text, pending: true};
    messages.push(pending);
    const done = follow(id, 'POST', `/chats/${id}/messages`, {text, mode, replace_from: replaceFrom ?? null});
    const run = app.runs.get(id);
    if (app.chat?.id === id) {
        drawThread();
        drawComposer();
    }
    if (!await done && !run.saved) {
        // A successful transcript reload replaces the optimistic message already.
        if (app.chat?.id === id) {
            if (app.chat.messages.includes(pending)) {
                app.chat.messages = previous;
                drawThread();
            }
            if (input() && !input().value) {
                input().value = text;
                resize();
            }
        } else if (!app.drafts.get(id)) {
            app.drafts.set(id, text);
        }
    }
    return true;
}

async function stop() {
    const run = app.runs.get(app.chat.id);
    if (!run || run.stopping) return;
    run.stopping = true;
    drawRun();
    drawComposer();
    if (!await attempt(() => api.post(`/chats/${app.chat.id}/stop`))) run.stopping = false;
}

// ---------- message box ----------

const input = () => $('input');
const focusInput = () => ($('tool-field') ?? input())?.focus();

function saveDraft() {
    if (input()) app.drafts.set(app.chat?.id ?? '', input().value);
}

function setMode(mode) {
    app.mode = mode;
    storage.set('mode', mode);
    saveDraft();
    drawComposer();
}

function drawComposer({focus = true} = {}) {
    const {tool} = app;
    const chosen = tool ? [] : chosenSources();
    const running = app.runs.get(app.chat?.id);
    if (!app.state.can_write) {
        $('composer').replaceChildren();
        return;
    }
    // A redraw must not cost what is being typed: text, tool field, caret and focus stay.
    const old = input();
    const oldField = $('tool-field');
    const sameChat = old?.dataset.chat === (app.chat?.id ?? '');
    const current = sameChat ? old.value : app.drafts.get(app.chat?.id ?? '') ?? '';
    const fieldValue = sameChat && oldField?.dataset.tool === tool?.id ? oldField.value : '';
    const active = sameChat && [old, oldField].includes(document.activeElement) ? document.activeElement : null;
    const caret = active && {id: active.id, start: active.selectionStart, end: active.selectionEnd};
    const area = h('textarea', {
        id: 'input', rows: 1, maxlength: MAX_LENGTH, value: current, 'data-chat': app.chat?.id ?? '',
        placeholder: tool ? t(tool.placeholder) : chosen.length ? t('Ask about the chosen sources, or send to summarize') : t('Ask a question'), 'aria-label': t('Message'),
        oninput: () => { resize(); slashMenu(); },
        onkeydown: composerKeys,
    });
    const plus = iconButton('plus', t('Research and tools'), () => showMenu(plus, [
        {heading: t('Research')},
        ...RESEARCH.map(item => ({icon: item.icon, label: t(item.label), hint: t(item.hint), run: () => { saveDraft(); app.useTool(item); }})),
    ], {above: true, wide: true}), {'aria-haspopup': 'menu'});
    const mode = MODES.find(([key]) => key === app.mode);
    const modeButton = h('button', {type: 'button', class: 'mode-button', title: t('Answer mode'), 'aria-label': `${t('Answer mode')}: ${t(mode[1])}`, 'aria-haspopup': 'menu', onclick: () => showMenu(modeButton,
        MODES.map(([key, label, hint]) => ({label: t(label), hint: t(hint), checked: key === app.mode, run: () => setMode(key)})), {above: true})},
    t(mode[1]), icon('chevron'));
    const submit = running
        ? iconButton('stop', t('Stop'), stop, {class: 'send', disabled: running.stopping})
        : h('button', {type: 'submit', class: 'icon-button send', 'aria-label': t('Send'), title: t('Send')}, icon('send'));
    $('composer').replaceChildren(iconButton('down', t('Jump to the end'), () => {
        $('thread').scrollTo({top: $('thread').scrollHeight, behavior: 'smooth'});
    }, {class: 'jump'}), h('form', {class: 'composer', onsubmit: event => { event.preventDefault(); submitInput(); }},
        h('div', {id: 'slash', class: 'slash-menu', role: 'listbox', hidden: true}),
        tool && h('div', {class: 'tool-chip'}, icon(tool.icon), h('span', {}, t(tool.label)),
            tool.field && h('input', {type: 'text', id: 'tool-field', 'data-tool': tool.id, value: fieldValue, placeholder: tool.field, 'aria-label': t(tool.label), spellcheck: 'false', onkeydown: event => {
                if (event.key === 'Enter') { event.preventDefault(); input().focus(); }
            }}),
            iconButton('close', t('Remove'), () => { app.tool = null; drawComposer(); })),
        chosen.length > 0 && h('div', {class: 'tool-chip'}, icon('sources'), h('span', {}, sourceQuery(chosen)),
            iconButton('close', t('Remove'), () => chooseSources([]))),
        area,
        h('div', {class: 'composer-row'}, plus, modeButton, h('div', {class: 'spacer'}), submit)),
    h('p', {class: 'disclaimer'}, t('Answers can be wrong. Check the sources.')));
    resize();
    const again = caret && $(caret.id);
    if (again) {
        again.focus();
        again.setSelectionRange(caret.start, caret.end);
    } else if (focus && (!isNarrow() || tool)) focusInput();
}

function resize() {
    const area = input();
    area.style.height = 'auto';
    area.style.height = `${Math.min(area.scrollHeight, 260)}px`;
}

let slashIndex = 0;

function slashMatches() {
    const text = input()?.value ?? '';
    return !app.tool && /^\/[\w-]*$/.test(text) ? search(actions(app), text.slice(1), t) : [];
}

function slashMenu() {
    const box = $('slash');
    const matches = slashMatches();
    slashIndex = Math.min(slashIndex, Math.max(0, matches.length - 1));
    box.hidden = !matches.length;
    box.replaceChildren(...matches.map((action, index) => h('button', {
        type: 'button', role: 'option', 'aria-selected': String(index === slashIndex), onclick: () => runAction(action),
    }, icon(action.icon), h('span', {}, t(action.label)), h('code', {}, `/${action.slash[0]}`))));
    box.children[slashIndex]?.scrollIntoView({block: 'nearest'});
}

function runAction(action, args) {
    input().value = '';
    resize();
    slashMenu();
    action.run(args);
}

function composerKeys(event) {
    const matches = slashMatches();
    if (matches.length) {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            slashIndex = (slashIndex + (event.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length;
            return slashMenu();
        }
        if (event.key === 'Tab') {
            event.preventDefault();
            input().value = `/${matches[slashIndex].slash[0]}`;
            return slashMenu();
        }
        if (event.key === 'Escape') {
            input().value = '';
            return slashMenu();
        }
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        // A fully typed command wins over the highlighted suggestion.
        const typed = matches.find(action => action.slash.includes(input().value.slice(1).toLowerCase()));
        if (matches.length && (typed || input().value.length > 1)) runAction(typed ?? matches[slashIndex]);
        else submitInput();
    } else if (event.key === 'ArrowUp' && !input().value && !app.tool && !app.runs.has(app.chat?.id)) {
        const last = [...document.querySelectorAll('.message.user')].at(-1);
        const message = app.chat?.messages.findLast(item => item.role === 'user');
        if (last && message) {
            event.preventDefault();
            editMessage(last, message);
        }
    } else if (event.key === 'Backspace' && !input().value) {
        if (app.tool) {
            app.tool = null;
            drawComposer();
        } else if (chosenSources().length) chooseSources([]);
    }
}

async function submitInput() {
    const key = app.chat?.id ?? '';
    if (app.runs.has(key) || preparing.has(key)) return;
    const {tool} = app;
    let text = input().value.trim();
    const typed = text;
    if (tool) {
        const field = $('tool-field')?.value.trim() ?? '';
        if ((!text && !tool.optionalText) || (tool.field && !field)) return focusInput();
        text = tool.build(text, field);
    } else if (text.startsWith('/')) {
        const command = parseCommand(text, actions(app));
        if (command?.action) return runAction(command.action, command.args);
        if (command?.unknown) {
            return toast(command.suggestion ? t('Unknown command /{name}. Did you mean /{suggestion}?', {name: command.unknown, suggestion: command.suggestion})
                : t('Unknown command /{name}. Type / to see all commands.', {name: command.unknown}), 'error');
        }
        text = text.replace(/^\/\s*/, '');
    }
    const chosen = tool ? [] : chosenSources();
    if (chosen.length) text = sourceQuery(chosen, text);
    if (!text) return;
    if (text.length > MAX_LENGTH) return toast(t('The message is too long'), 'error');
    const field = $('tool-field')?.value;
    input().value = '';
    app.drafts.delete(key);
    app.tool = tool?.stays ? tool : null;
    if (!await send(text)) {
        // Nothing was sent: give the text back.
        if ((app.chat?.id ?? '') !== key) {
            if (!app.drafts.get(key)) app.drafts.set(key, tool ? text : typed);
            return;
        }
        if (!input() || input().value) return;
        app.tool = tool;
        app.drafts.set(key, tool ? text : typed);
        input().value = typed;
        drawComposer();
        if (field && $('tool-field')) $('tool-field').value = field;
    }
}

// ---------- start ----------

addEventListener('keydown', event => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'k') { event.preventDefault(); palette(app); }
    else if (document.querySelector('dialog[open]')) return;
    else if (key === ',') { event.preventDefault(); app.settings(); }
    else if (key === 'o' && event.shiftKey) { event.preventDefault(); app.newChat(); }
});

addEventListener('keydown', event => {
    if (event.key !== 'Escape' || document.querySelector('dialog[open], .menu')) return;
    toggleSidebarOnPhone();
    document.body.classList.remove('sources-drawer');
});

// Typing anywhere on the page writes into the message box.
addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || event.key.length !== 1 || event.key === ' ') return;
    // After choosing sources the question can be typed at once.
    const choosing = sourcesBeside() && document.activeElement?.matches('#sources input[type="checkbox"]');
    if ((!choosing && ![document.body, $('thread')].includes(document.activeElement)) || document.querySelector('dialog[open], .menu')) return;
    input()?.focus();
});

// Before the handlers of menus and dialogs, which close themselves with the same key.
addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing || !app.runs.has(app.chat?.id)) return;
    if (!document.querySelector('dialog[open], .menu, #thread textarea, .drawer-open, .sources-drawer') && !input()?.value.startsWith('/')) stop();
}, {capture: true});

// Without these handlers the browser would leave the app and open a dropped file.
const carriesFiles = event => event.dataTransfer?.types.includes('Files');
function takeFiles(files) {
    if (!files.length || !app.state || document.querySelector('dialog[open]')) return;
    if (app.state.is_admin) app.documents(files);
    else toast(t('Only administrators can add documents'), 'error');
}
addEventListener('dragover', event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    document.body.classList.toggle('dropping', Boolean(app.state?.is_admin) && !document.querySelector('dialog[open]'));
});
addEventListener('dragleave', event => { if (!event.relatedTarget) document.body.classList.remove('dropping'); });
addEventListener('drop', event => {
    document.body.classList.remove('dropping');
    if (!carriesFiles(event) || event.defaultPrevented) return;
    event.preventDefault();
    takeFiles([...event.dataTransfer.files]);
});
addEventListener('paste', event => {
    const files = [...event.clipboardData?.files ?? []];
    // Office programs add a picture to copied text: the text is what is wanted.
    if (!files.length || event.clipboardData.types.includes('text/plain')) return;
    event.preventDefault();
    takeFiles(files);
});

addEventListener('focus', syncChats);
document.addEventListener('visibilitychange', () => {
    if (!document.hidden && app.unseen) {
        app.unseen = 0;
        drawTopbar();
    }
    syncChats();
});

const chatFromUrl = () => /^#\/c\/([0-9a-f]{32})$/.exec(location.hash)?.[1] ?? null;
addEventListener('hashchange', () => {
    const id = chatFromUrl();
    if ($('thread').classList.contains('opening') || id !== (app.chat?.id ?? null)) openChat(id);
});
$('scrim').addEventListener('click', () => { toggleSidebarOnPhone(); document.body.classList.remove('sources-drawer'); });

let scrollFrame = 0;
const watchScroll = () => { scrollFrame ||= requestAnimationFrame(updateJump); };
function updateJump() {
    scrollFrame = 0;
    const thread = $('thread');
    document.body.classList.toggle('scrolled-up', app.hasMessages() && fromEnd(thread) > 200);
}
$('thread').addEventListener('scroll', watchScroll, {passive: true});
new MutationObserver(watchScroll).observe($('thread'), {childList: true, subtree: true});

async function start() {
    if (storage.get('sidebar') === 'hidden') document.body.classList.add('sidebar-hidden');
    if (storage.get('sources') === 'hidden') document.body.classList.add('sources-hidden');
    const load = async () => { app.state = await api.get('/webui/state'); };
    try {
        await load();
    } catch (error) {
        if (error.status === 401) await panels.signIn(load);
        else {
            $('thread').replaceChildren(h('div', {class: 'welcome'}, h('h1', {}, t('CrawlLama cannot be loaded')),
                h('p', {class: 'notice error'}, error.message), button(t('Try again'), () => location.reload(), {kind: 'primary'})));
            return;
        }
    }
    await attempt(async () => { app.chats = (await api.get('/chats')).chats; });
    syncedAt = Date.now();
    await openChat(chatFromUrl());
    if (!app.state.agent_ready) toast(t('The agent did not start. Check the model and the server log.'), 'error');
}

start();
