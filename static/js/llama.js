// The logo's llama as a living part of the page: its visor, ears and head show
// what the agent does, the badge next to it which tool is in use.
// The drawing is the one of llama.svg without the speech bubble; css/llama.css moves it by data-state.
import {ICONS} from './icons.js';


const SVG = 'http://www.w3.org/2000/svg';
const EAR = 'M87 96C68 62 62 28 75 19c16-6 31 26 33 62z';
const HEAD = 'M128 64c-22 0-39 13-43 36-7 19-3 34-12 50l8 3-5 24 9 3v84h86v-84l9-3-5-24 8-3c-9-16-5-31-12-50-4-23-21-36-43-36z';
const HEAD_SHADE = 'M128 64c22 0 39 13 43 36 7 19 3 34 12 50l-8 3 5 24-9 3v84h-43z';
const MIRROR = 'matrix(-1 0 0 1 256 0)';

const TOOL_SYMBOLS = {
    web_search: 'search', wiki_lookup: 'memory', rag_search: 'file', read_page: 'globe', read_url: 'globe',
    'osint.email': 'mail', 'osint.phone': 'phone', 'osint.ip': 'server', 'osint.domain': 'globe',
    'osint.username': 'user', 'osint.advanced_search': 'search', 'osint.company': 'building',
};

function s(tag, attributes, ...children) {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    node.append(...children);
    return node;
}

const path = (d, attributes) => s('path', {d, ...attributes});

/** The llama in *size* pixels. States: still, idle, start, think, tool, write, wait, deep, lost, stop, done, error, sleep, happy, hungry, eat.
    *mode*: the answer mode, which colours the visor while it is not busy. */
export function llama({size, state = 'idle', symbol = '', mode = ''}) {
    const ears = (attributes, shade) => [
        s('g', {class: 'ear-left'}, path(EAR, attributes), ...(shade ? [path('M90 82c-10-22-15-43-10-49 8 2 17 22 20 45z', {fill: '#ca6513'})] : [])),
        s('g', {class: 'ear-right'}, path(EAR, {...attributes, transform: MIRROR}), ...(shade ? [path('M166 82c10-22 15-43 10-49-8 2-17 22-20 45z', {fill: '#8f4309'})] : [])),
    ];
    const outline = {fill: '#fff', stroke: '#fff', 'stroke-width': 13, 'stroke-linejoin': 'round'};
    const node = s('svg', {class: 'llama', viewBox: '0 0 256 256', width: size, height: size, 'data-mode': mode, 'aria-hidden': 'true'},
        s('g', {class: 'head'},
            ...ears(outline), path(HEAD, outline),
            ...ears({fill: '#f8a83d'}, true), path(HEAD, {fill: '#f8a83d'}), path(HEAD_SHADE, {fill: '#ca6513'}),
            s('g', {class: 'face'},
            path('M128 112c-17 0-23 18-21 38 2 18 11 26 21 26s19-8 21-26c2-20-4-38-21-38z', {fill: '#fff'}),
            path('M128 112c17 0 23 18 21 38-2 18-11 26-21 26z', {fill: '#dfe6ec'}),
            path('M117 145h22l-11 11zM126 152h4v11h-4z', {fill: '#06203a'}),
            path('M118 164q10 7 20 0', {class: 'mouth'}), path('M119 168q9-7 18 0', {class: 'mouth sad'}), s('ellipse', {class: 'mouth-open', cx: 128, cy: 168, rx: 10, ry: 7}),
            s('rect', {x: 91, y: 97, width: 74, height: 32, rx: 9, fill: '#06203a'}),
            s('rect', {class: 'screen', x: 96, y: 102, width: 64, height: 22, rx: 5}),
            path('M104 102h15l-9 22H96v-4z', {class: 'glare'}),
            s('rect', {class: 'on-screen scan', x: 98, y: 104, width: 20, height: 18, rx: 3}),
            s('g', {class: 'on-screen dots'}, ...[112, 128, 144].map(cx => s('circle', {cx, cy: 113, r: 4.5}))),
            s('g', {class: 'on-screen lines'}, s('rect', {x: 102, y: 106, width: 52, height: 4}), s('rect', {x: 102, y: 115, width: 36, height: 4})),
            path('M105 117l7-8 7 8M137 117l7-8 7 8', {class: 'on-screen happy'}),
            path('M107 108l10 10M117 108l-10 10M139 108l10 10M149 108l-10 10', {class: 'on-screen cross'}),
            path('M105 111q7 6 14 0M137 111q7 6 14 0', {class: 'on-screen asleep'}))),
        path('M208 68h12l-12 14h12', {class: 'snore'}), path('M228 38h17l-17 19h17', {class: 'snore'}),
        s('g', {class: 'badge'}, s('circle', {cx: 212, cy: 206, r: 31}),
            s('g', {transform: 'translate(191.6 185.6) scale(1.7)'}, path('', {class: 'symbol'}))));
    setLlama(node, state, symbol);
    return node;
}

/** Change what an existing llama shows. Nothing restarts when it shows that already. */
export function setLlama(node, state, symbol = '') {
    if (!node) return;
    if (node.getAttribute('data-state') !== state) node.setAttribute('data-state', state);
    if (node.getAttribute('data-symbol') === symbol) return;
    node.setAttribute('data-symbol', symbol);
    // Without a symbol the last one stays while the badge fades out.
    if (symbol) node.querySelector('.symbol').setAttribute('d', ICONS[symbol] ?? ICONS.plugin);
}

/** The scanning llama next to a text that says what is being loaded. */
export const working = () => llama({size: 40, state: 'tool'});

/** The icon for a finished *step* of an answer. */
export function stepSymbol(step) {
    if (step.step === 'tool') return TOOL_SYMBOLS[step.name] ?? 'plugin';
    return {started: 'help', thinking: 'more', llm: 'chat', escalated: 'retry'}[step.step] ?? 'status';
}

/** How far the face turns towards the point *x*, *y* of the window, in units of the drawing. */
export function gaze(box, x, y) {
    const turn = (distance, most) => Math.round(Math.max(-1, Math.min(1, distance / 400)) * most * 10) / 10;
    // Measured from the visor, not from the middle of the picture.
    return [turn(x - box.left - box.width / 2, 7), turn(y - box.top - box.height * .44, 5)];
}

/** Let *node* look at a point of the window. */
export function lookAt(node, x, y) {
    const [right, down] = gaze(node.getBoundingClientRect(), x, y);
    node.style.setProperty('--look-x', `${right}px`);
    node.style.setProperty('--look-y', `${down}px`);
}

/** State and symbol for a running answer, in the order of the label next to it. */
export function runMood(run) {
    const latest = run.steps.at(-1);
    if (run.lost) return ['lost', ''];
    if (run.stopping) return ['stop', ''];
    if (!latest) return ['wait', ''];
    if (run.writing) return ['write', ''];
    if (latest.step === 'started') return ['start', ''];
    if (latest.step === 'escalated') return ['deep', ''];
    if (latest.step === 'tool') return ['tool', TOOL_SYMBOLS[latest.name] ?? 'plugin'];
    return ['think', ''];
}
