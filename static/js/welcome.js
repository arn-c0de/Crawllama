// The page of a new chat: suggestions and the llama that reacts to the person.
import {h, icon, iconButton} from './dom.js';
import {t} from './i18n.js';
import {llama, lookAt, setLlama} from './llama.js';
import {motion, place, send} from './motion.js';
import {RESEARCH, researchTool} from './research.js';
import {storage} from './storage.js';
import {textButton, touchScreen} from './widgets.js';

const SLEEP_AFTER = 3 * 60_000;
const TIP_AFTER = 8000;
const STARTERS = {
    domain: ['Check a domain', 'DNS, owner and technology'],
    email: ['Check an email address', 'Domain, leaks and mentions'],
    site: ['Search one website', 'Only results from this domain'],
};
const SYNTAX = new Set(['email', 'phone', 'ip', 'domain', 'username', 'site', 'filetype', 'inurl']);

/** The tools to suggest: the most used first, then the usual ones. *used*: {id: times}. */
export function suggestedTools(used, count) {
    const often = RESEARCH.filter(tool => used[tool.id] > 0).sort((a, b) => used[b.id] - used[a.id]).map(tool => tool.id);
    return [...new Set([...often, ...Object.keys(STARTERS)])].slice(0, count);
}

/**
 * *on*: {input(), focusInput, setMode(mode), openMenu(anchor), palette}.
 * Returns {view, update, countTool, feed, drag}.
 */
export function createWelcome(app, on) {
    let hinted = ''; // symbol of the suggestion under the pointer or with the focus
    let asleep = false;
    let passing = ''; // a state that ends by itself: being stroked or eating
    let dragging = false;
    let sleepTimer = 0;
    let passingTimer = 0;
    let tipTimer = 0;
    let looking = 0;
    let tipShown = false;
    let stroked = 0;

    const figure = () => document.querySelector('.welcome .llama');
    const stage = () => document.querySelector('.welcome .llama-stage');

    function mood() {
        if (passing) return [passing, ''];
        if (dragging) return ['hungry', 'file'];
        const symbol = hinted || app.tool?.icon;
        return symbol ? ['start', symbol] : [asleep ? 'sleep' : 'idle', ''];
    }
    function update() {
        const node = figure();
        if (!node) return;
        setLlama(node, ...mood());
        node.setAttribute('data-mode', app.mode);
    }
    function pass(state, duration) {
        passing = state;
        clearTimeout(passingTimer);
        passingTimer = setTimeout(() => { passing = ''; update(); }, duration);
        update();
    }
    const hint = symbol => { hinted = symbol; update(); };

    /** Someone is there: wake the llama and let it look at the point, if one is given. */
    function notice(x, y) {
        clearTimeout(sleepTimer);
        sleepTimer = setTimeout(() => { asleep = true; update(); }, SLEEP_AFTER);
        if (asleep) {
            asleep = false;
            update();
        }
        if (x === undefined || motion() !== 'full') return;
        cancelAnimationFrame(looking);
        looking = requestAnimationFrame(() => {
            const node = figure();
            if (node) lookAt(node, x, y);
        });
    }
    addEventListener('pointermove', event => notice(event.clientX, event.clientY), {passive: true});
    addEventListener('pointerdown', event => notice(event.clientX, event.clientY), {passive: true});
    addEventListener('keydown', () => notice());
    addEventListener('input', event => {
        const box = event.target.getBoundingClientRect();
        // About where the caret is: 8 pixels a character, in the lines of the field.
        notice(box.left + (event.target.selectionEnd ?? 0) * 8 % Math.max(box.width, 1), box.bottom);
    });
    addEventListener('focusin', event => {
        const box = event.target.getBoundingClientRect();
        notice(box.left + box.width / 2, box.top + box.height / 2);
    });
    notice();

    function stroke(event) {
        if (event.pointerType === 'touch') return;
        stroked += Math.abs(event.movementX);
        if (stroked < 260) return;
        stroked = 0;
        pass('happy', 1400);
    }

    // ---------- tips ----------

    const tips = () => [
        app.state.is_admin && {text: 'Drop a text file on me and I can answer questions about it.', action: 'Add documents', run: () => app.documents()},
        app.mode !== 'high' && {text: 'Shall I search more thoroughly? I then follow several leads.', action: 'Search thoroughly', run: () => on.setMode('high')},
        !touchScreen() && {text: 'Ctrl+K finds every action and chat.', action: 'Show me', run: () => on.palette()},
    ].filter(Boolean);

    /** At most one tip a visit, and only for someone who has not started to type. */
    function planTip() {
        clearTimeout(tipTimer);
        if (tipShown || motion() !== 'full' || !app.tips() || !app.state.can_write) return;
        tipTimer = setTimeout(() => {
            if (!stage() || asleep || on.input()?.value || app.tool || document.querySelector('dialog[open], .menu')) return;
            tipShown = true;
            const number = Number(storage.get('tip')) || 0;
            storage.set('tip', number + 1);
            const all = tips();
            const tip = all[number % all.length];
            const close = () => bubble.remove();
            const bubble = h('div', {class: 'bubble', role: 'status'},
                iconButton('close', t('Close'), close), h('p', {}, t(tip.text)),
                h('div', {class: 'row'}, textButton(t(tip.action), () => { close(); tip.run(); }),
                    textButton(t('No more tips'), () => { app.setTips(false); close(); })));
            stage().prepend(bubble);
        }, TIP_AFTER);
    }

    // ---------- the page ----------

    const usage = () => storage.getJson('used', {});

    function view() {
        hinted = '';
        const starter = (label, about, symbol, syntax, run) => h('li', {}, h('button', {
            type: 'button', onclick: run,
            onpointerenter: () => hint(symbol), onpointerleave: () => hint(''), onfocus: () => hint(symbol), onblur: () => hint(''),
        }, h('span', {}, label, h('small', {}, about)), syntax));
        const [latest] = app.chats.filter(chat => chat.title);
        const suggested = suggestedTools(usage(), latest ? 2 : 3).map(id => {
            const tool = researchTool(id);
            const [label, about] = STARTERS[id] ?? [tool.label, tool.hint];
            // What the same lookup looks like when it is typed
            return starter(t(label), t(about), tool.icon, SYNTAX.has(id) ? h('code', {}, `${id}:`) : icon(tool.icon), () => app.useTool(tool));
        });
        const [state, symbol] = mood();
        planTip();
        return h('div', {class: 'welcome'},
            h('h1', {}, t('What do you want to find out?')),
            h('div', {class: 'llama-stage'}, h('button', {
                type: 'button', class: 'llama-button', 'aria-label': t('Research and tools'), 'aria-haspopup': 'menu', disabled: !app.state.can_write,
                onclick: event => on.openMenu(event.currentTarget), onpointermove: stroke, onpointerleave: () => { stroked = 0; },
            }, llama({size: 256, state, symbol, mode: app.mode}))),
            app.state.can_write ? h('ul', {class: 'starters'},
                starter(t('Research a topic'), t('Several linked searches with sources'), 'search', h('span', {class: 'mode'}, t('Thorough')), () => { on.setMode('high'); on.focusInput(); }),
                latest && starter(t('Continue where you left off'), latest.title, 'chat', icon('chat'), () => { location.hash = `#/c/${latest.id}`; }),
                suggested)
                : h('p', {class: 'notice'}, t('Your key may only read. Ask an administrator for the user role to start chats.')));
    }

    return {
        view, update,
        /** Which tools are used is kept in this browser only, without what was searched. */
        countTool(id) {
            const used = usage();
            storage.setJson('used', {...used, [id]: (used[id] ?? 0) + 1});
        },
        /** A file is held over the page, or no longer. */
        drag(on) {
            if (dragging === on) return;
            dragging = on;
            update();
        },
        /** A file was dropped at *x*, *y*: the llama eats it. Resolves when it is done. */
        async feed(x, y) {
            const node = figure();
            if (!place(node) || motion() !== 'full') return;
            pass('hungry', 2000);
            await send(h('span', {}, icon('file')), {left: x - 20, top: y - 20, width: 40, height: 40}, place(node.querySelector('.mouth-open')) ?? place(node), {duration: 450});
            pass('eat', 900);
            await new Promise(resolve => setTimeout(resolve, 700));
        },
    };
}
