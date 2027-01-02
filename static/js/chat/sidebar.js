// The sidebar: search, folders and the list of chats.
import {api} from '../api.js';
import {attempt, h, icon, iconButton, toast} from '../dom.js';
import {formatNumber, language, t} from '../i18n.js';
import {llama, setLlama} from '../llama.js';
import {promptDialog, showMenu} from '../overlays.js';
import {storage} from '../storage.js';
import {textButton} from '../widgets.js';
import {deleteChat, renameChat, updateSummary} from './chats.js';
import {$, app, PAGE} from './state.js';

// One node for good: a redrawn sidebar must not cut its reaction short.
const logo = llama({size: 40, state: 'still'});

let logoTimer = 0;

/** Let the logo react for a moment to an answer that ended, whichever chat is open. */
export function logoReacts(state) {
    clearTimeout(logoTimer);
    setLlama(logo, state);
    logoTimer = setTimeout(() => setLlama(logo, 'still'), 1800);
}

export const isNarrow = () => matchMedia('(max-width: 800px)').matches;

export function toggleSidebar(open) {
    if (isNarrow()) document.body.classList.toggle('drawer-open', open);
    else {
        const hidden = document.body.classList.toggle('sidebar-hidden', open === undefined ? undefined : !open);
        storage.set('sidebar', hidden ? 'hidden' : 'open');
    }
}

export function closeDrawer() { document.body.classList.remove('drawer-open'); }

/** Folders by name, pinned chats first in each. */
function folders(chats) {
    const found = new Map();
    for (const chat of chats) if (chat.folder) found.set(chat.folder, [...found.get(chat.folder) ?? [], chat]);
    return [...found].sort(([a], [b]) => a.localeCompare(b, language()))
        .map(([name, items]) => [name, [...items.filter(chat => chat.pinned), ...items.filter(chat => !chat.pinned)]]);
}

const closedFolders = new Set(storage.getJson('closed_folders', []));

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
        {label: t('Move to folder'), icon: 'folder', run: () => folderMenu(anchor, chat)},
        {label: t('Delete'), icon: 'trash', danger: true, run: () => deleteChat(chat)},
    ]);
}

function folderMenu(anchor, chat) {
    const move = folder => attempt(async () => updateSummary(await api.patch(`/chats/${chat.id}`, {folder})));
    showMenu(anchor, [
        {heading: t('Move to folder')},
        ...folders(app.chats).map(([name]) => ({label: name, icon: 'folder', checked: name === chat.folder, run: () => move(name)})),
        {label: t('New folder…'), icon: 'plus', run: async () => {
            const name = await promptDialog(t('New folder'), t('Name'), '', t('Save'), {maxlength: 40});
            if (name) await move(name);
        }},
        chat.folder && {label: t('Remove from folder'), icon: 'close', run: () => move('')},
    ]);
}

function chatList() {
    const needle = app.filter.trim().toLowerCase();
    const visible = app.chats.filter(chat => (chat.title || t('New chat')).toLowerCase().includes(needle) || (needle && app.found.has(chat.id)));
    const loose = visible.filter(chat => !chat.folder);
    const section = (heading, chats, open = true) => h('section', {}, h('h2', {}, heading), open && h('ul', {}, chats.map(chat => {
            const current = app.chat?.id === chat.id;
            const more = iconButton('more', t('Options for {title}', {title: chat.title || t('New chat')}),
                () => chatMenu(more, chat), {'aria-haspopup': 'menu'});
            return h('li', {class: current ? 'current' : ''},
                h('a', {href: `#/c/${chat.id}`, 'aria-current': current ? 'page' : null, title: chat.title, onclick: closeDrawer},
                    h('span', {}, chat.title || t('New chat'),
                        needle && app.found.has(chat.id) && h('small', {}, app.found.get(chat.id))),
                    (app.runs.has(chat.id) || chat.running) && h('span', {class: 'spinner', role: 'img', 'aria-label': t('Answer in progress')})),
                app.state.can_write && more);
    })));
    return h('nav', {class: 'chat-list', 'aria-label': t('Chats')},
        folders(visible).map(([name, chats]) => {
            const open = Boolean(needle) || !closedFolders.has(name);
            return section(h('button', {type: 'button', class: 'folder', 'aria-expanded': String(open), onclick: () => {
                if (!closedFolders.delete(name)) closedFolders.add(name);
                storage.setJson('closed_folders', [...closedFolders]);
                drawChats();
            }}, icon('folder'), h('span', {}, name), h('small', {}, formatNumber(chats.length)), icon('chevron')), chats, open);
        }),
        groups(loose.slice(0, app.shown)).map(([label, chats]) => section(t(label), chats)),
        loose.length > app.shown && textButton(t('Show more ({n})', {n: formatNumber(loose.length - app.shown)}), () => { app.shown += PAGE; drawChats(); }),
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

export function drawSidebar() {
    const scroll = document.querySelector('.chat-list')?.scrollTop ?? 0;
    const searching = document.activeElement?.classList.contains('chat-search');
    const caret = searching ? document.activeElement.selectionStart : 0;
    const field = h('input', {
        type: 'search', class: 'chat-search', placeholder: t('Search chats'), 'aria-label': t('Search chats'), value: app.filter,
        oninput: event => { app.filter = event.target.value; searchMessages(); drawChats(); },
    });
    const link = (name, label, run) => h('button', {type: 'button', onclick: () => { closeDrawer(); run(); }}, icon(name), t(label));
    const entry = (name, label, run) => ({icon: name, label: t(label), run: () => { closeDrawer(); run(); }});
    const more = h('button', {type: 'button', 'aria-haspopup': 'menu', onclick: () => showMenu(more, [
        app.state.is_admin && entry('memory', 'Memory', app.memory), entry('plugin', 'Plugins', app.plugins),
        entry('status', 'Status', app.status), entry('help', 'Help', app.help),
    ], {above: true})}, icon('more'), t('More'));
    const list = chatList();
    $('sidebar').replaceChildren(
        h('div', {class: 'sidebar-head'},
            h('a', {href: '#', class: 'brand', onclick: event => { event.preventDefault(); app.newChat(); }},
                logo, 'CrawlLama'),
            iconButton('sidebar', t('Hide sidebar'), () => toggleSidebar(false))),
        h('button', {type: 'button', class: 'new-chat', onclick: () => { closeDrawer(); app.newChat(); }}, icon('edit'), t('New chat')),
        field, list,
        h('div', {class: 'sidebar-foot'}, app.state.is_admin ? link('file', 'Documents', app.documents) : link('memory', 'Memory', app.memory),
            link('settings', 'Settings', () => app.settings()), more));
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
