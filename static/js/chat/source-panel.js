// The panel with the sources of an answer, and its links to the citations.
import {answerText} from '../answers.js';
import {language, t} from '../i18n.js';
import {motion} from '../motion.js';
import {researchTool} from '../research.js';
import {sourcePanel, sourceQuery} from '../sources.js';
import {storage} from '../storage.js';
import {send} from './answering.js';
import {drawComposer, input, saveDraft} from './composer.js';
import {$, app} from './state.js';

// Next to the conversation on wide screens, over it on narrow ones.
export const sourcesBeside = () => matchMedia('(min-width: 1181px)').matches;

export const sourcesVisible = () => document.body.classList.contains('has-sources')
    && (sourcesBeside() ? !document.body.classList.contains('sources-hidden') : document.body.classList.contains('sources-drawer'));

const latestSources = () => app.chat?.messages.findLast(message => message.sources?.length);

export const sourceMessage = () => app.chat?.messages.find(message => message.id === app.sourcesOf && message.sources?.length) ?? latestSources();

export function toggleSources(open = !sourcesVisible()) {
    if (sourcesBeside()) {
        document.body.classList.toggle('sources-hidden', !open);
        storage.set('sources', open ? 'open' : 'hidden');
    } else document.body.classList.toggle('sources-drawer', open);
}

/** Close the panel where it lies over the conversation. */
export const closeSources = () => document.body.classList.remove('sources-drawer');

/** The chosen numbers. They end with a newer search, because the agent then numbers that one. */
export function chosenSources() {
    return app.chosen.numbers.length && app.chosen.of === latestSources()?.id ? app.chosen.numbers : [];
}

export function chooseSources(numbers, options) {
    app.chosen = {of: latestSources()?.id, numbers: [...numbers].sort((a, b) => a - b)};
    if (numbers.length) app.tool = null;
    drawComposer(options);
    drawSources();
}

/** Open the sources of the answer *of* at the one with this *number*. */
export function showSource(of, number) {
    app.sourcesOf = of;
    drawSources();
    toggleSources(true);
    const list = $('sources');
    const find = () => list.querySelector(`.source-card[data-source="${number}"]`);
    const filter = list.querySelector('input[type="search"]');
    if (!find() && filter) {
        filter.value = '';
        filter.dispatchEvent(new Event('input'));
    }
    const card = find();
    if (!card) return;
    card.scrollIntoView({block: 'center'});
    card.classList.add('found');
    setTimeout(() => card.classList.remove('found'), 1600);
}

let panel = null; // {key, node, update} of the sources on screen

export function drawSources() {
    const message = sourceMessage();
    document.body.classList.toggle('has-sources', Boolean(message));
    if (!message) {
        panel = null;
        closeSources();
        $('sources').replaceChildren();
        return;
    }
    const outdated = message !== latestSources();
    const key = JSON.stringify([app.chat.id, message.id, outdated, app.state.can_write, language()]);
    if (panel?.key !== key) {
        const sendChosen = text => {
            closeSources();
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
            ask: () => { closeSources(); input()?.focus(); },
            site: host => {
                closeSources();
                saveDraft();
                app.useTool(researchTool('site'), host);
            },
            latest: () => { app.sourcesOf = null; drawSources(); },
        })};
        $('sources').replaceChildren(panel.node);
    }
    panel.update({chosen: outdated ? [] : chosenSources(), busy: app.runs.has(app.chat.id)});
}

/** Mark the source of a citation under the pointer, or the citations of a source. */
function linkSources(event) {
    for (const node of document.querySelectorAll('.linked')) node.classList.remove('linked');
    const mark = event.type === 'pointerover' || event.type === 'focusin' ? event.target.closest?.('.citation, .source-card') : null;
    const of = mark && sourceMessage()?.id;
    if (!of) return;
    const number = mark.dataset.source ?? mark.textContent;
    if (mark.matches('.citation')) {
        if (mark.closest('.message')?.dataset.sources !== of) return;
        const card = document.querySelector(`#sources .source-card[data-source="${number}"]`);
        card?.classList.add('linked');
        if (sourcesVisible()) card?.scrollIntoView({block: 'nearest', behavior: motion() === 'off' ? 'auto' : 'smooth'});
    } else for (const citation of document.querySelectorAll(`.message[data-sources="${CSS.escape(of)}"] .citation`)) citation.classList.toggle('linked', citation.textContent === number);
}

for (const type of ['pointerover', 'focusin', 'focusout']) addEventListener(type, linkSources, {passive: true});
