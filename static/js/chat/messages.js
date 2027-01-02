// One question or answer of the conversation.
import {answerText, errorText, hosts, limitsText, lookupLimits, passageList, report, stepLabel} from '../answers.js';
import {api} from '../api.js';
import {previewCitations} from '../citations.js';
import {attempt, button, copyText, h, icon, iconButton} from '../dom.js';
import {followUps} from '../followups.js';
import {formatNumber, t} from '../i18n.js';
import {llama, stepSymbol} from '../llama.js';
import {markdown} from '../markdown.js';
import {osintReport} from '../osint-report.js';
import {showMenu} from '../overlays.js';
import {expander, submitButton, textButton} from '../widgets.js';
import {send} from './answering.js';
import {updateSummary} from './chats.js';
import {drawComposer, lookUp} from './composer.js';
import {drawSources, showSource, sourceMessage, sourcesVisible, toggleSources} from './source-panel.js';
import {app, MAX_LENGTH} from './state.js';
import {drawn, drawThread} from './thread.js';

export function userMessage(message, editable) {
    const text = h('div', {class: 'question-text'}, message.content);
    // A short question reads as the heading of its answer, a pasted text does not.
    const long = message.content.length > 160 || message.content.includes('\n');
    const body = h('div', {class: `question ${long ? 'long' : ''}`.trim()}, text);
    if (message.content.length > 900 || message.content.split('\n').length > 12) {
        text.classList.add('clamped');
        body.append(expander(t('Show all'), node => {
            const clamped = text.classList.toggle('clamped');
            node.firstChild.data = clamped ? t('Show all') : t('Show less');
            if (clamped) body.scrollIntoView({block: 'nearest'});
            return !clamped;
        }));
    }
    const node = h('article', {class: 'message user', 'aria-label': t('You')}, body);
    const {index, count} = message.version ?? {};
    if (editable) node.append(h('div', {class: `message-actions ${count > 1 ? 'always' : ''}`.trim()},
        count > 1 && h('span', {class: 'versions', role: 'group', 'aria-label': t('Versions of this question')},
            iconButton('back', t('Earlier version'), () => chooseVersion(message, index - 1), {disabled: index === 0}),
            h('span', {}, `${index + 1}/${count}`),
            iconButton('forward', t('Later version'), () => chooseVersion(message, index + 1), {disabled: index === count - 1})),
        iconButton('copy', t('Copy'), () => copyText(message.content)),
        iconButton('edit', t('Edit'), () => editMessage(node, message), {class: 'edit-message'})));
    return node;
}

/** Show another version of a question, with the answer and everything that followed it. */
async function chooseVersion(message, index) {
    const {id} = app.chat;
    if (app.runs.has(id)) return;
    await attempt(async () => {
        const chat = await api.post(`/chats/${id}/messages/${message.id}/version`, {index});
        app.opened.delete(id);
        if (app.chat?.id === id) {
            app.chat = chat;
            app.sourcesOf = null;
            app.chosen = {of: null, numbers: []};
            drawThread({keepPosition: true});
            drawComposer({focus: false});
        }
        const {title, pinned, updated} = chat;
        updateSummary({id, title, pinned, updated});
    });
}

export function editMessage(node, message) {
    drawn.delete(message); // the form takes the place of its content
    const area = h('textarea', {value: message.content, maxlength: MAX_LENGTH, 'aria-label': t('Edit message')});
    const submit = () => {
        const text = area.value.trim();
        if (text) send(text, message.id);
    };
    node.replaceChildren(h('form', {class: 'edit-form', onsubmit: event => { event.preventDefault(); submit(); }}, area,
        h('div', {class: 'row'}, h('small', {class: 'muted'}, t('The version so far stays available.')),
            button(t('Cancel'), drawThread), submitButton(t('Send')))));
    area.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
        if (event.key === 'Escape') drawThread();
    });
    area.style.height = `${Math.min(area.scrollHeight + 2, 320)}px`;
    area.focus();
}

/** *basis*: the sources an answer about chosen results refers to with its [1]. */
export function assistantMessage(message, question, {last, basis, basisOf}) {
    const sources = message.sources ?? basis;
    const idle = !app.runs.has(app.chat.id);
    const retry = question && idle && app.state.can_write
        && iconButton('retry', t('Answer again'), () => send(question.content, question.id));
    if (message.error) {
        return h('article', {class: 'message assistant'},
            h('div', {class: `notice ${message.error === 'cancelled' ? '' : 'error with-llama'}`}, message.error !== 'cancelled' && llama({size: 56, state: 'error'}), errorText(message.error),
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
        toggles.push(expander(label, node => {
            if (panel) { panel.remove(); panel = null; } else { panel = build(); extras.append(panel); reveal(panel, node); }
            return panel;
        }));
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
    if (message.timeline?.length) addToggle(t('Steps: {n} · {seconds} s', {n: message.timeline.length, seconds: formatNumber(Math.round(message.report?.elapsed ?? 0))}),
        () => h('ol', {class: 'run-steps'}, message.timeline.map(stepItem)));
    if (message.report && app.state.show_report) addToggle(t('Details'), () => report(message.report));
    const unsure = last && retry && app.tips() && message.report?.confidence < .5 && ['auto', 'low', 'mid'].includes(message.report.mode);
    const text = answerText({...message, sources});
    const owner = message.sources ? message.id : basisOf;
    const canWrite = app.state.can_write;
    const prose = h('div', {class: 'prose'},
        (message.report?.complexity === 'osint' && osintReport(text, {sources, pick: canWrite && lookUp})) || markdown(text, {sources}));
    previewCitations(prose, sources, number => showSource(owner, number), () => !(sourcesVisible() && sourceMessage()?.id === owner));
    const next = last && idle && canWrite ? followUps({message, question, answer: text}, {
        again: mode => send(question.content, question.id, mode), ask: (words, mode) => send(words, undefined, mode),
        tool: (id, field, value) => lookUp(id, value, field),
    }).filter(({icon: name}) => !unsure || name !== 'search') : []; // the llama already offers the thorough search
    return h('article', {class: 'message assistant', 'aria-label': 'CrawlLama', 'data-sources': owner},
        // Without this the chosen mode would be replaced unnoticed.
        message.report?.degraded && message.report.mode === 'high' && h('div', {class: 'notice'},
            t('The computer was busy, so this is a quick search instead of a thorough one.'),
            h('div', {class: 'row'}, retry && last && button(t('Search thoroughly again'), () => send(question.content, question.id, 'high'), {iconName: 'retry'}))),
        prose,
        h('div', {class: 'message-actions always'}, iconButton('copy', t('Copy'), () => copyText(message.content)),
            last && retry, menu, toggles),
        unsure && h('div', {class: 'unsure'}, llama({size: 56, state: 'think'}), h('div', {class: 'bubble'}, h('p', {}, t('I am not sure about this. Shall I search more thoroughly?')),
            textButton(t('Search thoroughly'), () => send(question.content, question.id, 'high')))),
        extras,
        next.length > 0 && h('div', {class: 'follow-ups', role: 'group', 'aria-label': t('Continue with')}, next.map(({label, icon: name, run}) => button(label, run, {iconName: name}))));
}

export const stepItem = step => h('li', {}, icon(stepSymbol(step)), h('span', {}, stepLabel(step)), icon('check'));

/** Scroll an opened *panel* into view, but never so far that its *toggle* leaves the screen. */
function reveal(panel, toggle) {
    const thread = panel.closest('#thread');
    if (!thread) return;
    const {top, bottom} = thread.getBoundingClientRect();
    const hidden = panel.getBoundingClientRect().bottom + 24 - bottom;
    const room = toggle.getBoundingClientRect().top - top - 16;
    if (hidden > 0 && room > 0) thread.scrollBy({top: Math.min(hidden, room)});
}
