// The bar above the conversation.
import {h, icon, iconButton} from '../dom.js';
import {t} from '../i18n.js';
import {showMenu} from '../overlays.js';
import {palette} from '../palette.js';
import {deleteChat, renameChat} from './chats.js';
import {modelButton} from './model-menu.js';
import {toggleSidebar} from './sidebar.js';
import {toggleSources} from './source-panel.js';
import {$, app} from './state.js';


// One node for good, so that it keeps the focus when it is pressed.
let themeButton = null;

/** The button shows the theme it switches to. */
export function drawThemeButton() {
    const label = app.isDark() ? t('Day mode') : t('Night mode');
    themeButton ??= iconButton('moon', label, app.toggleTheme);
    themeButton.replaceChildren(icon(app.isDark() ? 'sun' : 'moon'));
    themeButton.title = label;
    themeButton.setAttribute('aria-label', label);
    return themeButton;
}

export function drawTopbar() {
    const {state, chat} = app;
    document.title = `${app.unseen ? `(${app.unseen}) ` : ''}${chat?.title ? `${chat.title} – ` : ''}CrawlLama`;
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
        // The model is in the message box. Without one, and for a new chat, there is room for it here.
        chat?.title ? chatTitle(chat) : state.can_write ? '' : modelButton(),
        h('div', {class: 'spacer'}),
        iconButton('search', `${t('Search actions and chats')} (Ctrl+K)`, () => palette(app)),
        drawThemeButton(),
        iconButton('sources', t('Show or hide sources'), () => toggleSources(), {class: 'show-sources', 'aria-controls': 'sources'}),
        chat?.id ? more : '');
}

const chatTitle = chat => app.state.can_write
    ? h('button', {type: 'button', class: 'chat-title', title: t('Rename chat'), onclick: () => renameChat(chat)}, h('span', {}, chat.title), icon('edit'))
    : h('span', {class: 'chat-title'}, h('span', {}, chat.title));
