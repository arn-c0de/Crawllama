// Chats read before, so that returning to one needs neither the server nor a new drawing.
import {app} from './state.js';


const KEPT_CHATS = 10;

/** Keep the chat on screen, so that returning to it needs neither the server nor a new drawing. */
export function keepChat() {
    const {chat} = app;
    if (!chat?.id) return;
    app.opened.delete(chat.id);
    // An answer in progress goes on without this copy.
    if (app.runs.has(chat.id) || chat.messages.some(message => message.pending)) return;
    app.opened.set(chat.id, chat);
    if (app.opened.size > KEPT_CHATS) app.opened.delete(app.opened.keys().next().value);
}

/** The kept copy of a chat, unless the list knows of a newer state. */
export function keptChat(id) {
    const chat = app.opened.get(id);
    const summary = app.chats.find(other => other.id === id);
    if (!chat || !summary || summary.running || app.runs.has(id) || summary.updated !== chat.updated) return null;
    return Object.assign(chat, {title: summary.title, pinned: summary.pinned});
}
