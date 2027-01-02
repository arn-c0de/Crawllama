// Changes to a chat in the list: new facts about it, its name and its deletion.
import {api} from '../api.js';
import {attempt, toast} from '../dom.js';
import {t} from '../i18n.js';
import {promptDialog} from '../overlays.js';
import {drawSidebar} from './sidebar.js';
import {app} from './state.js';
import {drawThread} from './thread.js';
import {drawTopbar} from './topbar.js';


export function updateSummary(summary) {
    const existing = app.chats.find(chat => chat.id === summary.id);
    if (existing) Object.assign(existing, summary);
    else app.chats.push(summary);
    app.chats.sort((a, b) => b.updated.localeCompare(a.updated));
    if (app.chat?.id === summary.id) Object.assign(app.chat, {title: summary.title, pinned: summary.pinned, updated: summary.updated});
    drawSidebar();
    drawTopbar();
}

export async function renameChat(chat) {
    const title = await promptDialog(t('Rename chat'), t('Title'), chat.title, t('Save'), {maxlength: 120});
    if (title) await attempt(async () => updateSummary(await api.patch(`/chats/${chat.id}`, {title})));
}

const UNDO_TIME = 8000;

export const leaving = new Map(); // chat id -> {timer, notice}: gone from the page, deleted when the time to undo is over

/** Hide the chat at once and delete it a little later, so that a slip can be undone. */
export function deleteChat({id}) {
    const chat = app.chats.find(other => other.id === id);
    if (!chat || leaving.has(id)) return;
    if (app.runs.has(id) || chat.running) return toast(t('Stop the answer before you delete the chat'), 'error');
    app.chats = app.chats.filter(other => other !== chat);
    if (app.chat?.id === id) app.newChat();
    else {
        drawSidebar();
        if (!app.hasMessages()) drawThread(); // its page may suggest the chat
    }
    const back = () => {
        leaving.delete(id);
        updateSummary(chat);
        if (!app.hasMessages()) drawThread();
    };
    api.prepare().catch(() => {}); // leaving the page is too late to ask for a CSRF token
    const notice = toast(t('Chat deleted: {title}', {title: chat.title || t('New chat')}), '', {duration: UNDO_TIME, action: t('Undo'), run: () => {
        clearTimeout(leaving.get(id)?.timer);
        back();
    }});
    leaving.set(id, {notice, timer: setTimeout(async () => {
        try {
            await api.delete(`/chats/${id}`);
            leaving.delete(id);
            app.drafts.delete(id);
            app.opened.delete(id);
        } catch (error) {
            if (error.status === 404) return leaving.delete(id);
            toast(error.message, 'error');
            back();
        }
    }, UNDO_TIME)});
}

/** Everything was deleted: there is nothing left to undo. */
export function forgetLeaving() {
    for (const {timer, notice} of leaving.values()) {
        clearTimeout(timer);
        notice.remove();
    }
    leaving.clear();
}

/** Delete the hidden chats now, because the page is about to close. */
export const finishLeaving = () => Promise.all([...leaving].map(([id, {timer, notice}]) => {
    clearTimeout(timer);
    notice.remove();
    return api.delete(`/chats/${id}`).catch(() => {});
}));

addEventListener('pagehide', finishLeaving);
