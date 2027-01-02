// The panel on the right: every result of a search, to read, filter and choose.
// Chosen results become "sources 1, 3: question", the syntax of the command line.
import {button, copyText, h, icon, iconButton, webHref} from './dom.js';
import {formatNumber, t} from './i18n.js';
import {citedNumbers} from './markdown.js';
import {textButton} from './widgets.js';

export function hostname(url) {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; }
}

/** A coloured letter per website. Real icons would tell each site, or a service, what is being read. */
export function siteMark(host) {
    const tone = [...host].reduce((sum, letter) => (sum * 31 + letter.codePointAt(0)) % 997, 7) % 6;
    return h('span', {class: `site-mark tone-${tone}`, 'aria-hidden': 'true', 'data-letter': [...host][0]?.toUpperCase() ?? '?'});
}

/** A thorough answer finds dozens of pages and uses a few: those come first. */
export function splitSources(sources, text) {
    const used = new Set(citedNumbers(text));
    const usable = sources.filter(source => webHref(source.url));
    return {cited: usable.filter(source => used.has(source.number)), others: usable.filter(source => !used.has(source.number))};
}

/** "Sources 1, 3", or with *text* a question that only these pages answer. */
export function sourceQuery(numbers, text = '') {
    const names = t(numbers.length === 1 ? 'Source {numbers}' : 'Sources {numbers}', {numbers: numbers.join(', ')});
    return text ? `${names}: ${text}` : names;
}

/** Sources whose title, address or excerpt contains every typed word. */
export function filterSources(sources, text) {
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    return sources.filter(({title, url, snippet}) => {
        const haystack = `${title} ${url} ${snippet ?? ''}`.toLowerCase();
        return words.every(word => haystack.includes(word));
    });
}

/**
 * Build the panel for the *sources* of one answer. Returns {node, update}; update({chosen, busy})
 * changes the marks in place, so that focus and scroll position stay.
 * *on*: {close, choose(numbers), summarize, compare, ask, site(host), latest}.
 */
export function sourcePanel({sources, text, queries, canAsk, outdated, canSearch}, on) {
    const {cited, others} = splitSources(sources, text);
    const rows = new Map();
    let chosen = [];
    let visible = [];
    const toggle = number => on.choose(chosen.includes(number) ? chosen.filter(other => other !== number) : [...chosen, number]);

    const card = source => {
        const host = hostname(source.url);
        const box = canAsk && h('input', {type: 'checkbox', 'aria-label': t('Select source {n}', {n: source.number}), onchange: () => toggle(source.number)});
        const row = h('li', {
            class: `source-card ${canAsk ? 'selectable' : ''}`, 'data-source': source.number,
            // The whole card selects, except its link and buttons or while text is being marked.
            onclick: event => {
                if (canAsk && !event.target.closest('a, button, input') && !String(getSelection())) toggle(source.number);
            },
        }, box, h('span', {class: 'source-number'}, source.number), h('div', {},
            h('a', {href: webHref(source.url), target: '_blank', rel: 'noopener noreferrer'}, source.title),
            h('small', {}, siteMark(host), host), source.snippet && h('p', {title: source.snippet}, source.snippet)),
        h('div', {class: 'source-tools'},
            iconButton('copy', t('Copy link'), () => copyText(source.url)),
            canSearch && iconButton('search', t('Search only {host}', {host}), () => on.site(host))));
        rows.set(source.number, {row, box});
        return row;
    };
    for (const source of [...cited, ...others]) card(source);

    const list = h('div', {class: 'source-list'});
    const draw = () => {
        const wanted = field?.value ?? '';
        const shown = [[t('Cited in the answer'), filterSources(cited, wanted)], [t('Also found'), filterSources(others, wanted)]]
            .filter(([, items]) => items.length);
        visible = shown.flatMap(([, items]) => items.map(source => source.number));
        list.replaceChildren(...shown.map(([label, items]) => h('section', {}, h('h3', {}, `${label} (${formatNumber(items.length)})`),
            h('ol', {}, items.map(source => rows.get(source.number).row)))));
        if (!shown.length) list.append(h('p', {class: 'muted empty'}, t('Nothing found')));
    };
    const field = rows.size > 5 && h('input', {type: 'search', placeholder: t('Filter results'), 'aria-label': t('Filter results'), oninput: () => { draw(); mark(); }});

    const count = h('span', {role: 'status'});
    const all = textButton('', () => {
        on.choose(visible.every(number => chosen.includes(number))
            ? chosen.filter(number => !visible.includes(number)) : [...new Set([...chosen, ...visible])]);
    });
    const ask = button(t('Ask'), on.ask, {kind: 'primary', iconName: 'chat'});
    const summarize = button(t('Summarize'), on.summarize);
    const compare = button(t('Compare'), on.compare, {title: t('Select exactly two sources to compare them.')});
    let busy = false;
    const mark = () => {
        for (const [number, {row, box}] of rows) {
            const on = chosen.includes(number);
            row.classList.toggle('chosen', on);
            if (box) box.checked = on;
        }
        count.textContent = chosen.length ? t('{n} selected', {n: chosen.length}) : t('Select results to ask about them');
        all.textContent = visible.length && visible.every(number => chosen.includes(number)) ? t('Select none') : t('Select all');
        all.disabled = !visible.length;
        ask.disabled = summarize.disabled = busy || !chosen.length;
        compare.disabled = busy || chosen.length !== 2;
    };
    draw();
    const node = h('div', {class: 'source-panel-body'},
        h('header', {}, h('h2', {}, t('Sources')), h('span', {class: 'muted'}, formatNumber(rows.size)), h('div', {class: 'spacer'}),
            iconButton('close', t('Hide sources'), on.close)),
        queries.length > 0 && h('p', {class: 'source-queries'}, icon('search'), h('span', {}, queries.join(' · '))),
        field, list,
        canAsk ? h('footer', {}, h('div', {class: 'row'}, count, h('div', {class: 'spacer'}), all), h('div', {class: 'row'}, ask, summarize, compare))
            : outdated && h('footer', {}, h('small', {class: 'muted'}, t('Only the sources of the latest search can be opened in the chat.')),
                button(t('Show latest sources'), on.latest)));
    return {node, update(state) { ({chosen, busy} = state); mark(); }};
}
