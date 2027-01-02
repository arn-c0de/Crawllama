// What a model is good for, told by its name and, for installed models, by what Ollama reports.
import {h, icon} from './dom.js';
import {language, t} from './i18n.js';

/** Billions of parameters in names such as "qwen3:4b" and "dolphin-phi:2.7b"; null if the name has none. */
function billions(name) {
    const size = /[:_-](\d+(?:\.\d+)?)b(?![a-z0-9])/.exec(name);
    return size ? Number(size[1]) : null;
}

const SMALL = 4; // billions of parameters: fits into nearly every graphics card

const LABELS = [
    {
        id: 'osint', icon: 'fingerprint', text: () => t('OSINT'), hint: () => t('Uncensored: rarely refuses research about people and companies'),
        fits: name => /uncensored|unfiltered|abliterat|heretic|dolphin/.test(name),
    },
    {
        id: 'code', icon: 'code', text: () => t('Code'), hint: () => t('Trained for programming'),
        fits: name => /coder|codellama|codestral|codegemma|devstral|code(?![a-z])/.test(name),
    },
    {
        id: 'reasoning', icon: 'bulb', text: () => t('Reasoning'), hint: () => t('Thinks before it answers: better for hard questions, but slower'),
        // qwen3 reasons, its coder and vision variants do not
        fits: (name, can) => can.includes('thinking') || /(?:^|\/)qwen3(?!-?(?:coder|vl))|deepseek-r\d|qwq|gpt-oss|magistral|thinking|reason|(?:^|\/)o[1-9](?:-|$)|(?:^|\/)gpt-5/.test(name),
    },
    {
        id: 'vision', icon: 'eye', text: () => t('Images'), hint: () => t('The model understands images. CrawlLama only sends it text.'),
        fits: (name, can) => can.includes('vision') || /\d?vl(?![a-z])|llava|vision|moondream/.test(name),
    },
    {
        id: 'fast', icon: 'bolt', text: () => t('Fast'), hint: () => t('Small model: quick answers, less knowledge'),
        fits: name => /(?:^|-)(?:mini|nano|haiku|instant|flash)(?:-|$)/.test(name) || (billions(name) ?? Infinity) <= SMALL,
    },
];
const ALLROUND = {id: 'allround', icon: 'chat', text: () => t('All-round'), hint: () => t('For everyday questions and research')};

/** What the lists can be filtered by, in this order. */
export const FILTERS = [...LABELS, ALLROUND];
const SLOW = {
    id: 'slow', icon: 'hourglass', text: () => t('Slow here'),
    hint: () => t('Probably does not fit into the graphics memory. Part of it then runs on the processor, which is much slower.'),
};

/** Estimate for a model file of *size* bytes: the context needs memory too, and the desktop takes some. */
const tooLarge = (size, gpuMemory) => size * 1.25 + 1e9 > gpuMemory * 2 ** 30 * 0.9;

/** The labels of the model *name*. Every model has at least one besides "slow". */
export function modelLabels(name, {size, capabilities = []} = {}, gpuMemory = null) {
    const lower = name.toLowerCase();
    const found = LABELS.filter(label => label.fits(lower, capabilities));
    return [...(found.length ? found : [ALLROUND]), ...(size && gpuMemory && tooLarge(size, gpuMemory) ? [SLOW] : [])];
}

/** "7.4 GB", as `ollama list` shows it. */
export const modelSize = size => size ? `${(size / 1e9).toLocaleString(language(), {maximumFractionDigits: 1})} GB` : '';

/** The labels as small badges with an icon. */
export const labelBadges = (labels, size = '') => h('span', {class: 'model-labels'}, labels.map(label =>
    h('span', {class: `model-label ${label.id}`, title: label.hint()}, icon(label.icon), label.text())), size && h('small', {}, size));
