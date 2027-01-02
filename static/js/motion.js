// How much the page moves, and the few movements that CSS cannot do alone.
import {storage} from './storage.js';

const reduced = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)');
export const MOTIONS = [['full', 'Full'], ['calm', 'Subtle'], ['off', 'Off']];

function saved() {
    const value = storage.get('motion');
    return MOTIONS.some(([name]) => name === value) ? value : 'full';
}

let chosen = saved();
if (globalThis.document?.documentElement?.dataset) document.documentElement.dataset.motion = chosen;

export const chosenMotion = () => chosen;

export function setMotion(value) {
    chosen = value;
    storage.set('motion', value);
    document.documentElement.dataset.motion = value;
}

/** full, calm (only what reports progress) or off. The system's setting wins. */
export const motion = () => reduced?.matches ? 'off' : chosen;

const EASE = 'cubic-bezier(.2, .8, .2, 1)';

/** Where *node* is, for a later fly(); null if it is not visible. */
export function place(node) {
    const box = node?.getBoundingClientRect();
    return box?.width ? box : null;
}

/** Let *node* arrive at its place from *from*, a place() taken before the page changed. */
export function fly(node, from, {duration = 550, resize = true} = {}) {
    const to = place(node);
    if (motion() !== 'full' || !from || !to) return;
    const scale = resize ? from.height / to.height : 1;
    node.animate([
        {transformOrigin: '0 0', transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${scale})`},
        {transformOrigin: '0 0', transform: 'none'},
    ], {duration, easing: EASE});
}

/** Let a copy of *node* fly from *from* to *to* and vanish there. Resolves when it has arrived. */
export function send(node, from, to, {duration = 600, delay = 0} = {}) {
    if (motion() !== 'full' || !from || !to) return Promise.resolve();
    node.classList.add('flying');
    node.setAttribute('aria-hidden', 'true');
    node.style.left = `${from.left}px`;
    node.style.top = `${from.top}px`;
    document.body.append(node);
    const way = `translate(${to.left + to.width / 2 - from.left - from.width / 2}px, ${to.top + to.height / 2 - from.top - from.height / 2}px)`;
    const flight = node.animate([{opacity: 1, transform: 'none'}, {opacity: 1, offset: .8}, {opacity: 0, transform: `${way} scale(.3)`}],
        {duration, delay, easing: 'ease-in', fill: 'both'});
    return flight.finished.catch(() => {}).then(() => node.remove());
}

/** A new entry of a list appears. Unlike a CSS animation it does not restart when the node is moved. */
export function pop(node) {
    if (motion() !== 'off') node.animate?.([{opacity: 0, transform: 'translateY(6px) scale(.9)'}, {opacity: 1, transform: 'none'}], {duration: 260, easing: EASE});
}
