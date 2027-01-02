// The answer in progress: its steps, the pages found and the growing text.
import {stepLabel} from '../answers.js';
import {h, webHref} from '../dom.js';
import {formatNumber, t} from '../i18n.js';
import {llama, runMood, setLlama} from '../llama.js';
import {markdown} from '../markdown.js';
import {fly, motion, place, pop, send as sendAway} from '../motion.js';
import {hostname} from '../sources.js';
import {stepItem} from './messages.js';
import {sourcesVisible} from './source-panel.js';
import {$, app} from './state.js';
import {arrange, keepingEnd} from './thread.js';

const FOUND_SHOWN = 10; // pages listed while searching

export function runView(run) {
    const waiting = !run.steps.length;
    const latest = run.steps.at(-1);
    // A model step is reported when it ends, every other step when it begins.
    const between = latest?.step === 'llm';
    const others = [...app.runs.keys()].some(id => id !== app.chat?.id);
    const label = run.lost ? t('Connection lost, reconnecting …') : run.stopping ? t('Stopping after the current step…')
        : waiting ? (others ? t('Waiting for another chat to finish') : t('Waiting for the agent')) : run.writing ? t('Writing the answer') : between ? t('Working on the answer') : stepLabel(latest, run.steps.some(step => step.step === 'llm'));
    // Waiting is part of the model step that is listed when it ends.
    const past = (between || run.writing ? run.steps : run.steps.slice(0, -1)).filter(step => step.step !== 'waiting');
    const seconds = Math.floor((Date.now() - run.started) / 1000);
    const [state, symbol] = runMood(run);
    const steps = past.slice(-6).map(stepItem);
    if (past.length > run.listed) steps.slice(run.listed - past.length).forEach(pop);
    run.listed = past.length;
    return h('article', {id: 'run', class: 'message assistant running'},
        h('div', {class: 'run-now', role: 'status'}, llama({size: 64, state, symbol, mode: run.mode}), h('span', {class: 'run-label'}, label),
            h('time', {class: 'muted', 'aria-hidden': 'true'}, `${seconds} s`)),
        steps.length > 0 && h('ol', {class: 'run-steps'}, steps), run.found.node,
        h('div', {id: 'draft', class: 'prose draft'}, markdown(run.draft)));
}

/** Show newly found pages below the steps. They keep their node, so a redraw does not disturb them. */
export function addFound(run, pages) {
    const {found} = run;
    found.node ??= h('ul', {class: 'found', 'aria-label': t('Pages found')});
    for (const {url, title} of pages) {
        const href = webHref(url);
        if (!href) continue;
        found.count += 1;
        if (found.count > FOUND_SHOWN) continue;
        const chip = h('li', {}, h('a', {href, title, target: '_blank', rel: 'noopener noreferrer'}, hostname(href)));
        found.node.append(chip);
        pop(chip);
    }
    found.more?.remove();
    if (found.count > FOUND_SHOWN) found.node.append(found.more = h('li', {class: 'muted'}, t('{n} more', {n: formatNumber(found.count - FOUND_SHOWN)})));
}

export function drawRun() {
    const run = app.runs.get(app.chat?.id);
    const node = $('run');
    if (!run || !node) return;
    keepingEnd(() => {
        // The llama stays in place, so that it moves from one state to the next.
        const next = runView(run);
        setLlama(node.querySelector('.llama'), ...runMood(run));
        const label = next.querySelector('.run-label').textContent;
        if (node.querySelector('.run-label').textContent !== label) node.querySelector('.run-label').textContent = label;
        arrange(node, [node.firstChild, ...[...next.childNodes].slice(1)]);
    });
}

let draftTimer = 0;

let draftCost = 0; // milliseconds the last redraw took

// Long answers take longer to draw: leave the browser four times as long in between.
const draftDelay = () => Math.min(1000, Math.max(60, draftCost * 4));

/** Redraw the growing answer a few times per second, however fast it arrives. */
export function scheduleDraft() {
    draftTimer ||= setTimeout(() => {
        draftTimer = 0;
        const run = app.runs.get(app.chat?.id);
        const node = $('draft');
        if (!run || !node) return;
        const began = performance.now();
        keepingEnd(() => {
            // Only the end grows: blocks that did not change stay as they are.
            const blocks = markdown(run.draft);
            const before = [...node.childNodes];
            let same = 0;
            while (same < blocks.length && before[same]?.isEqualNode(blocks[same])) same += 1;
            for (const old of before.slice(same)) old.remove();
            node.append(...blocks.slice(same));
        });
        draftCost = performance.now() - began;
    }, draftDelay());
}

// Only the clock: rebuilding the node each second would be announced again.
setInterval(() => {
    const run = app.runs.get(app.chat?.id);
    const clock = document.querySelector('#run time');
    if (run && clock) clock.textContent = `${Math.floor((Date.now() - run.started) / 1000)} s`;
}, 1000);

/** The answer is there: the found pages move to the panel, and the llama nods and leaves. */
export function sayGoodbye(from, chips) {
    if (motion() !== 'full' || !from) return;
    const target = sourcesVisible() && place($('sources').querySelector('.source-list'));
    if (target) chips.forEach(([node, box], index) => sendAway(h('span', {}, node.textContent), box, {left: target.left, top: target.top, width: target.width, height: 60}, {delay: index * 40}));
    const article = [...$('thread').querySelectorAll('.message.assistant')].at(-1);
    if (!article) return;
    const node = h('div', {class: 'goodbye', 'aria-hidden': 'true'}, llama({size: 64, state: 'done'}));
    article.append(node);
    fly(node, from);
    setTimeout(() => node.remove(), 2200);
}
