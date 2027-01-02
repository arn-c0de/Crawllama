// The command palette (Ctrl+K): one search over actions, research tools and chats.
import {actions, search} from './actions.js';
import {h, icon} from './dom.js';
import {t} from './i18n.js';
import {openDialog} from './overlays.js';
import {RESEARCH} from './research.js';


/** Everything that matches *text*, in the order it is listed: {actions, tools, chats}. */
export function paletteEntries(app, text) {
    const needle = text.toLowerCase();
    return {
        actions: search(actions(app), text, t).map(action => ({icon: action.icon, label: t(action.label), hint: action.hint && t(action.hint), keys: action.keys, run: () => action.run()})),
        tools: RESEARCH.filter(tool => app.state.can_write && t(tool.label).toLowerCase().includes(needle))
            .map(tool => ({icon: tool.icon, label: t(tool.label), hint: t(tool.hint), run: () => app.useTool(tool)})),
        chats: app.chats.filter(chat => chat.title.toLowerCase().includes(needle)).slice(0, text ? 20 : 5)
            .map(chat => ({icon: 'chat', label: chat.title || t('New chat'), run: () => { location.hash = `#/c/${chat.id}`; }})),
    };
}

export function palette(app) {
    if (document.querySelector('dialog[open]')) return;
    const dialog = openDialog(t('Search actions and chats'), {size: 'palette'});
    const list = h('div', {class: 'palette-list', role: 'listbox'});
    let entries = [];
    let index = 0;
    const draw = () => {
        const {actions: found, tools, chats} = paletteEntries(app, field.value.trim());
        entries = [...found, ...tools, ...chats];
        index = Math.min(index, Math.max(0, entries.length - 1));
        const group = (label, items, offset) => items.length > 0 && [h('div', {class: 'menu-heading'}, label), items.map((entry, position) => h('button', {
            type: 'button', role: 'option', 'aria-selected': String(offset + position === index), onclick: () => pick(entry),
        }, icon(entry.icon), h('span', {}, entry.label, entry.hint && h('small', {}, entry.hint)), entry.keys && h('kbd', {}, entry.keys)))];
        list.replaceChildren(...[group(t('Actions'), found, 0), group(t('Research'), tools, found.length), group(t('Chats'), chats, found.length + tools.length)]
            .flat(2).filter(Boolean));
        if (!entries.length) list.append(h('p', {class: 'muted empty'}, t('Nothing found')));
        list.querySelector('[aria-selected="true"]')?.scrollIntoView({block: 'nearest'});
    };
    const pick = async entry => {
        dialog.close();
        await dialog.closed;
        entry?.run();
    };
    const field = h('input', {type: 'search', class: 'palette-input', placeholder: t('Search actions and chats'), 'aria-label': t('Search actions and chats'),
        oninput: () => { index = 0; draw(); },
        onkeydown: event => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                index = (index + (event.key === 'ArrowDown' ? 1 : -1) + entries.length) % Math.max(1, entries.length);
                draw();
            } else if (event.key === 'Enter') {
                event.preventDefault();
                if (entries[index]) pick(entries[index]);
            } else if (event.key === 'Escape') {
                event.preventDefault(); // a search field would only empty itself
                dialog.close();
            }
        }});
    dialog.body.append(field, list);
    draw();
    field.focus();
}
