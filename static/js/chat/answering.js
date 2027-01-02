// Sending a question and following its answer.
import {errorText} from '../answers.js';
import {api, stream} from '../api.js';
import {osintTerms} from '../dialogs/osint-terms.js';
import {attempt, toast} from '../dom.js';
import {t} from '../i18n.js';
import {fly, motion, place} from '../motion.js';
import {needsTerms} from '../research.js';
import {updateSummary} from './chats.js';
import {drawComposer, input, resize} from './composer.js';
import {markSynced, openings} from './navigation.js';
import {addFound, drawRun, sayGoodbye, scheduleDraft} from './run.js';
import {drawSidebar, logoReacts} from './sidebar.js';
import {app} from './state.js';
import {drawThread, showAnswer} from './thread.js';
import {drawTopbar} from './topbar.js';


export const preparing = new Set();

/** Follow an answer until it is finished, whichever chat is open meanwhile. */
export async function follow(id, method, url, body, started = Date.now()) {
    const run = {steps: [], started, lost: false, stopping: false, draft: '', writing: false, saved: false,
        mode: body?.mode ?? '', listed: 0, found: {node: null, more: null, count: 0}};
    app.runs.set(id, run);
    app.opened.delete(id);
    let finished = false;
    let failure = null;
    let ending = null; // the error code of an answer that was not created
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
            } else if (event.type === 'sources') {
                addFound(run, event.found);
                if (open) drawRun();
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
                ending = event.message.error;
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
            markSynced(0);
            if (app.chat?.id !== id && chat.messages.at(-1)?.role === 'assistant') toast(t('Answer ready: {title}', {title: chat.title}));
        }
    }
    // A question sent right after "done" already has a run of its own.
    if (app.runs.get(id) === run) app.runs.delete(id);
    const summary = app.chats.find(chat => chat.id === id);
    if (summary) summary.running = false;
    drawSidebar();
    // In the open chat the llama next to the answer reacts, unless it may not move.
    const shown = app.chat?.id === id && !document.hidden;
    if (finished && ending !== 'cancelled' && !(shown && (ending || motion() === 'full'))) logoReacts(ending ? 'error' : 'done');
    else if (failure) logoReacts('error');
    if (finished) {
        if (app.chat?.id === id) {
            const from = place(document.querySelector('#run .llama'));
            const chips = [...document.querySelectorAll('#run .found a')].map(node => [node, place(node)]);
            showAnswer();
            drawComposer();
            if (!ending) sayGoodbye(from, chips);
        }
        return true;
    }
    // The run may have ended before this connection did: show what was saved.
    if (failure && failure.status !== 404) toast(failure.message, 'error');
    if (app.chat?.id === id) {
        const ticket = openings();
        try {
            const chat = await api.get(`/chats/${id}`);
            if (ticket !== openings() || app.chat?.id !== id || app.runs.has(id)) return false;
            app.chat = chat;
            if (chat.running && failure?.status === undefined) {
                setTimeout(() => {
                    if (ticket === openings() && !app.runs.has(id)) follow(id, 'GET', `/chats/${id}/events`);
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
export async function send(text, replaceFrom, mode = app.mode) {
    const origin = app.chat?.id ?? '';
    const ticket = openings();
    const hash = location.hash;
    const stillHere = () => openings() === ticket && location.hash === hash;
    if (app.runs.has(origin) || preparing.has(origin)) return false;
    let chat;
    preparing.add(origin);
    try {
        if (needsTerms(text) && !app.state.osint_accepted && !await osintTerms(app)) return false;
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
        const figure = place(document.querySelector('.welcome .llama'));
        const box = place(input());
        drawThread();
        drawComposer();
        fly(document.querySelector('#run .llama'), figure, {duration: 700});
        if (!replaceFrom) fly([...document.querySelectorAll('#thread .message.user .question')].at(-1), box, {resize: false});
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

export async function stop() {
    const run = app.runs.get(app.chat.id);
    if (!run || run.stopping) return;
    run.stopping = true;
    drawRun();
    drawComposer();
    if (!await attempt(() => api.post(`/chats/${app.chat.id}/stop`))) run.stopping = false;
}
