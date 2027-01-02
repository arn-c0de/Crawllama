// Controls and blocks that several parts of the page share. The basics are in dom.js.
import {h, icon} from './dom.js';


/** A button that reads like a link, for small actions inside the text. */
export const textButton = (content, onclick, props = {}) => h('button', {type: 'button', class: 'text-button', onclick, ...props}, content);

/** A text button with an arrow that shows and hides something. *toggle(button)* returns whether it is open now. */
export function expander(label, toggle) {
    const node = textButton([label, icon('chevron')], () => node.setAttribute('aria-expanded', String(Boolean(toggle(node)))), {'aria-expanded': 'false'});
    return node;
}

/** The button that sends a form. */
export const submitButton = (label, {kind = 'primary', ...props} = {}) => h('button', {type: 'submit', class: `button ${kind}`.trim(), ...props}, label);

/** A list of names and values: [[label, value], …]. */
export const facts = (entries, kind = '') => h('dl', {class: `facts ${kind}`.trim()}, entries.map(([label, value]) => [h('dt', {}, label), h('dd', {}, value)]));

/** One line of the settings: what it is about, and its control. */
export const settingRow = (label, control, hint) => h('div', {class: 'setting'}, h('span', {}, label, hint && h('small', {}, hint)), control);

/** Focus in a text field would open the keyboard over the page. */
export const touchScreen = () => matchMedia('(pointer: coarse)').matches;
