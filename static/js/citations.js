// A small card next to a citation: what source [1] is, without leaving the page.
import {h, webHref} from './dom.js';
import {t} from './i18n.js';
import {hostname} from './sources.js';


const DELAY = 180;
let card = null;
let timer = 0;

function close() {
    clearTimeout(timer);
    card?.remove();
    card = null;
}

/** Keep the card open while the pointer moves from the citation to it. */
function closeSoon() {
    clearTimeout(timer);
    timer = setTimeout(close, DELAY);
}

function open(link, source) {
    close();
    card = h('div', {class: 'cite-card', onpointerenter: () => clearTimeout(timer), onpointerleave: closeSoon},
        h('small', {}, hostname(source.url)), h('strong', {}, source.title), source.snippet && h('p', {}, source.snippet),
        h('a', {href: webHref(source.url), target: '_blank', rel: 'noopener noreferrer', tabindex: '-1'}, t('Open page')));
    document.body.append(card);
    const mark = link.getBoundingClientRect();
    const size = card.getBoundingClientRect();
    card.style.left = `${Math.max(8, Math.min(mark.left - 12, innerWidth - size.width - 8))}px`;
    const above = mark.top - size.height - 6;
    card.style.top = `${above >= 8 ? above : mark.bottom + 6}px`;
}

/**
 * Give the citations inside *node* their cards. A plain click calls *show(number)*;
 * with Ctrl or the middle button the browser opens the page as usual.
 * *wanted* tells whether a card helps: not while the list of sources is beside the text.
 */
export function previewCitations(node, sources, show, wanted = () => true) {
    const find = event => {
        const link = event.target.closest?.('.citation');
        const source = link && sources?.find(({number}) => String(number) === link.textContent);
        return source ? [link, source] : null;
    };
    node.addEventListener('pointerover', event => {
        const found = event.pointerType !== 'touch' && wanted() && find(event);
        if (!found) return;
        clearTimeout(timer);
        timer = setTimeout(open, DELAY, ...found);
    });
    node.addEventListener('pointerout', event => { if (find(event)) closeSoon(); });
    node.addEventListener('focusin', event => {
        const found = find(event);
        if (found && wanted() && found[0].matches(':focus-visible')) open(...found);
    });
    node.addEventListener('focusout', close);
    node.addEventListener('click', event => {
        const found = find(event);
        if (!found || event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        close();
        show(found[1].number);
    });
    return node;
}

if (typeof addEventListener === 'function') {
    addEventListener('scroll', close, {capture: true, passive: true});
    addEventListener('keydown', event => { if (event.key === 'Escape') close(); });
}
