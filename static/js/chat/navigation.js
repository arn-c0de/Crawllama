// Opening a chat and keeping it up to date.
import {api} from '../api.js';
import {toast} from '../dom.js';
import {t} from '../i18n.js';
import {follow} from './answering.js';
import {leaving} from './chats.js';
import {drawComposer, saveDraft} from './composer.js';
import {keepChat, keptChat} from './kept-chats.js';
import {drawSidebar} from './sidebar.js';
import {closeSources} from './source-panel.js';
import {$, app} from './state.js';
import {drawThread, isAtEnd} from './thread.js';
import {drawTopbar} from './topbar.js';

let opening = 0; // counts up with every chat opened, so that a late reply can be told from the current one
export const openings = () => opening;

function savePosition() {
    const {chat} = app;
    if (!chat?.id) return;
    const thread = $('thread');
    if (isAtEnd(thread)) app.positions.delete(chat.id);
    else app.positions.set(chat.id, {top: thread.scrollTop, updated: chat.updated});
}

export async function openChat(id, {fresh = false} = {}) {
    const ticket = ++opening;
    saveDraft();
    keepChat();
    const kept = fresh ? null : keptChat(id);
    if (!id) {
        savePosition();
        app.chat = null;
        $('thread').classList.remove('opening');
    } else if (kept) {
        savePosition();
        app.chat = kept;
        $('thread').classList.remove('opening');
        syncChats(); // notices a change made elsewhere
    } else {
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
    closeSources();
    app.redraw();
    // Continue where reading stopped, unless something new was written since.
    const position = app.positions.get(id);
    if (position && position.updated === app.chat?.updated) $('thread').scrollTop = position.top;
}

let syncedAt = 0;

/** Chats were read at *time*; with 0 the next chance to read them again is used. */
export const markSynced = (time = Date.now()) => { syncedAt = time; };

/** Another tab or device may have changed the chats meanwhile. */
export async function syncChats() {
    if (!app.state || document.hidden || Date.now() - syncedAt < 5000) return;
    syncedAt = Date.now();
    try {
        const {chats} = await api.get('/chats');
        app.chats = chats.filter(chat => !leaving.has(chat.id));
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
