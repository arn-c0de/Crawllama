// The message box: text, research tool, answer mode and slash commands.
import {actions, parseCommand, search} from '../actions.js';
import {h, icon, iconButton, toast} from '../dom.js';
import {t} from '../i18n.js';
import {showMenu} from '../overlays.js';
import {palette} from '../palette.js';
import {RESEARCH, researchTool} from '../research.js';
import {sourceQuery} from '../sources.js';
import {storage} from '../storage.js';
import {createWelcome} from '../welcome.js';
import {preparing, send, stop} from './answering.js';
import {editMessage} from './messages.js';
import {composerModel} from './model-menu.js';
import {isNarrow} from './sidebar.js';
import {chooseSources, chosenSources, closeSources} from './source-panel.js';
import {$, app, MAX_LENGTH, MODES} from './state.js';

export const input = () => $('input');

const focusInput = () => ($('tool-field') ?? input())?.focus();

export function saveDraft() {
    if (input()) app.drafts.set(app.chat?.id ?? '', input().value);
}

function setMode(mode) {
    app.mode = mode;
    storage.set('mode', mode);
    saveDraft();
    drawComposer();
}

const researchItems = () => [
    {heading: t('Research')},
    ...RESEARCH.map(item => ({icon: item.icon, label: t(item.label), hint: t(item.hint), run: () => { saveDraft(); app.useTool(item); }})),
];

export const welcome = createWelcome(app, {
    input: () => input(), focusInput: () => focusInput(), setMode: mode => setMode(mode), palette: () => palette(app),
    openMenu: anchor => showMenu(anchor, researchItems(), {above: true, wide: true}),
});

/** Put *value* into the message box as a lookup with the research tool *id*. Nothing is sent yet. */
export function lookUp(id, value, field = '') {
    closeSources();
    saveDraft();
    app.useTool(researchTool(id), field);
    input().value = value;
    resize();
    input().focus();
}

export function drawComposer({focus = true} = {}) {
    const {tool} = app;
    welcome.update();
    const chosen = tool ? [] : chosenSources();
    const running = app.runs.get(app.chat?.id);
    if (!app.state.can_write) {
        $('composer').replaceChildren();
        return;
    }
    // A redraw must not cost what is being typed: text, tool field, caret and focus stay.
    const old = input();
    const oldField = $('tool-field');
    const sameChat = old?.dataset.chat === (app.chat?.id ?? '');
    const current = sameChat ? old.value : app.drafts.get(app.chat?.id ?? '') ?? '';
    const fieldValue = sameChat && oldField && oldField.dataset.tool === tool?.id ? oldField.value : '';
    const active = sameChat && [old, oldField].includes(document.activeElement) ? document.activeElement : null;
    const caret = active && {id: active.id, start: active.selectionStart, end: active.selectionEnd};
    const area = h('textarea', {
        id: 'input', rows: 1, maxlength: MAX_LENGTH, value: current, 'data-chat': app.chat?.id ?? '',
        placeholder: tool ? t(tool.placeholder) : chosen.length ? t('Ask about the chosen sources, or send to summarize') : t('Ask a question'), 'aria-label': t('Message'),
        oninput: () => { resize(); slashMenu(); },
        onkeydown: composerKeys,
    });
    const plus = iconButton('plus', t('Research and tools'), () => showMenu(plus, researchItems(), {above: true, wide: true}), {'aria-haspopup': 'menu'});
    const mode = MODES.find(([key]) => key === app.mode);
    const modeButton = h('button', {type: 'button', class: 'mode-button', title: t('Answer mode'), 'aria-label': `${t('Answer mode')}: ${t(mode[1])}`, 'aria-haspopup': 'menu', onclick: () => showMenu(modeButton,
        MODES.map(([key, label, hint]) => ({label: t(label), hint: t(hint), checked: key === app.mode, run: () => setMode(key)})), {above: true})},
    t(mode[1]), icon('chevron'));
    const submit = running
        ? iconButton('stop', t('Stop'), stop, {class: 'send', disabled: running.stopping})
        : h('button', {type: 'submit', class: 'icon-button send', 'aria-label': t('Send'), title: t('Send')}, icon('send'));
    $('composer').replaceChildren(iconButton('down', t('Jump to the end'), () => {
        $('thread').scrollTo({top: $('thread').scrollHeight, behavior: 'smooth'});
    }, {class: 'jump'}), h('form', {class: 'composer', onsubmit: event => { event.preventDefault(); submitInput(); }},
        h('div', {id: 'slash', class: 'slash-menu', role: 'listbox', hidden: true}),
        tool && h('div', {class: 'tool-chip'}, icon(tool.icon), h('span', {}, t(tool.label)),
            tool.field && h('input', {type: 'text', id: 'tool-field', 'data-tool': tool.id, value: fieldValue, placeholder: tool.field, 'aria-label': t(tool.label), spellcheck: 'false', onkeydown: event => {
                if (event.key === 'Enter') { event.preventDefault(); input().focus(); }
            }}),
            iconButton('close', t('Remove'), () => { app.tool = null; drawComposer(); })),
        chosen.length > 0 && h('div', {class: 'tool-chip'}, icon('sources'), h('span', {}, sourceQuery(chosen)),
            iconButton('close', t('Remove'), () => chooseSources([]))),
        area,
        h('div', {class: 'composer-row'}, plus, modeButton, h('div', {class: 'spacer'}), composerModel(), submit)),
    h('p', {class: 'disclaimer'}, t('Answers can be wrong. Check the sources.')));
    resize();
    const again = caret && $(caret.id);
    if (again) {
        again.focus();
        again.setSelectionRange(caret.start, caret.end);
    } else if (focus && (!isNarrow() || tool)) focusInput();
}

export function resize() {
    const area = input();
    area.style.height = 'auto';
    area.style.height = `${Math.min(area.scrollHeight, 260)}px`;
}

let slashIndex = 0;

function slashMatches() {
    const text = input()?.value ?? '';
    return !app.tool && /^\/[\w-]*$/.test(text) ? search(actions(app), text.slice(1), t) : [];
}

function slashMenu() {
    const box = $('slash');
    const matches = slashMatches();
    slashIndex = Math.min(slashIndex, Math.max(0, matches.length - 1));
    box.hidden = !matches.length;
    box.replaceChildren(...matches.map((action, index) => h('button', {
        type: 'button', role: 'option', 'aria-selected': String(index === slashIndex), onclick: () => runAction(action),
    }, icon(action.icon), h('span', {}, t(action.label)), h('code', {}, `/${action.slash[0]}`))));
    box.children[slashIndex]?.scrollIntoView({block: 'nearest'});
}

function runAction(action, args) {
    input().value = '';
    resize();
    slashMenu();
    action.run(args);
}

function composerKeys(event) {
    const matches = slashMatches();
    if (matches.length) {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            slashIndex = (slashIndex + (event.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length;
            return slashMenu();
        }
        if (event.key === 'Tab') {
            event.preventDefault();
            input().value = `/${matches[slashIndex].slash[0]}`;
            return slashMenu();
        }
        if (event.key === 'Escape') {
            input().value = '';
            return slashMenu();
        }
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        // A fully typed command wins over the highlighted suggestion.
        const typed = matches.find(action => action.slash.includes(input().value.slice(1).toLowerCase()));
        if (matches.length && (typed || input().value.length > 1)) runAction(typed ?? matches[slashIndex]);
        else submitInput();
    } else if (event.key === 'ArrowUp' && !input().value && !app.tool && !app.runs.has(app.chat?.id)) {
        const last = [...document.querySelectorAll('.message.user')].at(-1);
        const message = app.chat?.messages.findLast(item => item.role === 'user');
        if (last && message) {
            event.preventDefault();
            editMessage(last, message);
        }
    } else if (event.key === 'Backspace' && !input().value) {
        if (app.tool) {
            app.tool = null;
            drawComposer();
        } else if (chosenSources().length) chooseSources([]);
    }
}

async function submitInput() {
    const key = app.chat?.id ?? '';
    if (app.runs.has(key) || preparing.has(key)) return;
    const {tool} = app;
    let text = input().value.trim();
    const typed = text;
    if (tool) {
        const field = $('tool-field')?.value.trim() ?? '';
        if ((!text && !tool.optionalText) || (tool.field && !field)) return focusInput();
        text = tool.build(text, field);
    } else if (text.startsWith('/')) {
        const command = parseCommand(text, actions(app));
        if (command?.action) return runAction(command.action, command.args);
        if (command?.unknown) {
            return toast(command.suggestion ? t('Unknown command /{name}. Did you mean /{suggestion}?', {name: command.unknown, suggestion: command.suggestion})
                : t('Unknown command /{name}. Type / to see all commands.', {name: command.unknown}), 'error');
        }
        text = text.replace(/^\/\s*/, '');
    }
    const chosen = tool ? [] : chosenSources();
    if (chosen.length) text = sourceQuery(chosen, text);
    if (!text) return;
    if (text.length > MAX_LENGTH) return toast(t('The message is too long'), 'error');
    const field = $('tool-field')?.value;
    input().value = '';
    app.drafts.delete(key);
    app.tool = tool?.stays ? tool : null;
    if (tool) welcome.countTool(tool.id);
    if (!await send(text)) {
        // Nothing was sent: give the text back.
        if ((app.chat?.id ?? '') !== key) {
            if (!app.drafts.get(key)) app.drafts.set(key, tool ? text : typed);
            return;
        }
        if (!input() || input().value) return;
        app.tool = tool;
        app.drafts.set(key, tool ? text : typed);
        input().value = typed;
        drawComposer();
        if (field && $('tool-field')) $('tool-field').value = field;
    }
}
