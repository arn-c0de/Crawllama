// The conversation as a whole: which messages are drawn, and where it is scrolled to.
import {button, h} from '../dom.js';
import {language, t} from '../i18n.js';
import {send} from './answering.js';
import {welcome} from './composer.js';
import {assistantMessage, userMessage} from './messages.js';
import {runView} from './run.js';
import {drawSources} from './source-panel.js';
import {$, app} from './state.js';


// Finished messages keep their nodes: redrawing a long chat is slow, and it
// would close opened source lists and drop a text selection.
export const drawn = new WeakMap(); // message -> {key, node}

function reuse(message, facts, build) {
    const key = JSON.stringify([language(), app.state.can_write, app.state.is_admin, app.state.show_report, ...facts]);
    const known = drawn.get(message);
    if (known?.key === key) return known.node;
    const node = build();
    drawn.set(message, {key, node});
    return node;
}

/** Make *nodes* the children of *parent* without touching those already in place. */
export function arrange(parent, nodes) {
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
export const fromEnd = thread => thread.scrollHeight - thread.scrollTop - thread.clientHeight;
export const isAtEnd = thread => fromEnd(thread) < 80;

/** Run *change* and stay at the end of the conversation, if that is where the reader is. */
export function keepingEnd(change) {
    const thread = $('thread');
    const atEnd = isAtEnd(thread);
    change();
    if (atEnd) thread.scrollTop = thread.scrollHeight;
}

export function drawThread({keepPosition = false} = {}) {
    const thread = $('thread');
    const {chat} = app;
    const atEnd = isAtEnd(thread);
    const position = thread.scrollTop;
    document.body.classList.toggle('is-empty', !app.hasMessages());
    drawSources();
    if (!app.hasMessages()) {
        thread.replaceChildren(welcome.view());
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
            () => assistantMessage(message, asked, {last, basis: basis?.sources, basisOf: basis?.id}));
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
export function showAnswer() {
    const thread = $('thread');
    const following = isAtEnd(thread);
    drawThread({keepPosition: true});
    const question = [...thread.querySelectorAll('.message.user')].at(-1);
    if (following && question) thread.scrollTop += question.getBoundingClientRect().top - thread.getBoundingClientRect().top - 16;
}
