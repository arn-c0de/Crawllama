// Markdown to DOM nodes. Building nodes instead of an HTML string means that
// markup inside an answer can only ever appear as text.
import {copyText, h, icon, webHref} from './dom.js';
import {highlight} from './highlight.js';
import {t} from './i18n.js';
import {textButton} from './widgets.js';

const INLINE = new RegExp([
    // The opening run is taken whole: trying every shorter one takes cubic time on a long row of backticks.
    /(?<code>(?<!(?<!\\)`)(?<ticks>`+)(?!`)(?<codeText>[^]*?[^`])\k<ticks>(?!`))/,
    /(?<link>!?\[(?<label>(?:[^\[\]\\]|\\.|\[[^\[\]]*\])*)\]\((?<href>[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)(?:\s+"[^"]*")?\))/,
    /(?<cite>\[\d{1,3}(?:\s*,\s*\d{1,3})*\])/,
    /(?<url>https?:\/\/[^\s<>"'`]+)/,
    /(?<strong>\*\*(?=\S)(?<strongText>[^]*?\S)\*\*|__(?=\S)(?<strongAlt>[^]*?\S)__(?!\w))/,
    /(?<strike>~~(?=\S)(?<strikeText>[^]*?\S)~~)/,
    /(?<em>\*(?=[^\s*])(?<emText>[^*]*?[^\s*])\*(?!\*)|(?<!\w)_(?=[^\s_])(?<emAlt>[^_]*?[^\s_])_(?!\w))/,
    /(?<escape>\\(?<escaped>[\\`*_{}\[\]()#+\-.!|~>]))/,
].map(part => part.source).join('|'), 'g');

function externalLink(href, children) {
    const safe = webHref(href) ?? (/^mailto:/i.test(href) ? href : null);
    return safe ? h('a', {href: safe, target: '_blank', rel: 'noopener noreferrer'}, children) : h('span', {}, children);
}

export function inline(text, options = {}, depth = 0) {
    if (depth > 6) return [text];
    const nodes = [];
    let position = 0;
    const nested = value => inline(value, options, depth + 1);
    for (const match of text.matchAll(INLINE)) {
        const g = match.groups;
        let end = match.index + match[0].length;
        let node;
        if (g.code) node = h('code', {}, g.codeText.trim());
        else if (g.link) node = externalLink(g.href, nested(g.label || g.href));
        else if (g.cite) node = citation(g.cite, options.sources);
        else if (g.url) {
            // Punctuation after an address belongs to the sentence.
            let url = g.url.replace(/[.,;:!?*_]+$/, '');
            if (url.endsWith(')') && !url.includes('(')) url = url.slice(0, -1);
            end = match.index + url.length;
            node = externalLink(url, url);
        } else if (g.strong) node = h('strong', {}, nested(g.strongText ?? g.strongAlt));
        else if (g.strike) node = h('del', {}, nested(g.strikeText));
        else if (g.em) node = h('em', {}, nested(g.emText ?? g.emAlt));
        else node = g.escaped;
        nodes.push(text.slice(position, match.index), node);
        position = end;
    }
    nodes.push(text.slice(position));
    return nodes.filter(node => node !== '').flatMap(node => typeof node === 'string' ? lineBreaks(node) : [node]);
}

function lineBreaks(text) {
    return text.split('\n').flatMap((line, index) => index ? [h('br'), line] : [line]);
}

/** Numbers cited in *text* like [1] or [2, 3], not those inside code or links. */
export function citedNumbers(text, depth = 0) {
    // As deep as inline() draws: below that a citation stays text.
    if (depth > 6) return [];
    return [...text.matchAll(INLINE)].flatMap(({groups: g}) => g.cite ? g.cite.match(/\d+/g).map(Number)
        : citedNumbers(g.strongText ?? g.strongAlt ?? g.emText ?? g.emAlt ?? '', depth + 1));
}

function citation(text, sources) {
    const numbers = text.match(/\d+/g).map(Number);
    const known = numbers.map(number => sources?.find(source => source.number === number));
    if (!known.every(source => source && webHref(source.url))) return text;
    return h('span', {class: 'citations'}, known.map(source => h('a', {
        class: 'citation', href: webHref(source.url), target: '_blank', rel: 'noopener noreferrer', title: source.title,
    }, source.number)));
}

function codeBlock(code, language) {
    return h('div', {class: 'code-block'},
        h('div', {class: 'code-head'}, h('span', {}, language || t('Code')),
            textButton([icon('copy'), t('Copy')], () => copyText(code))),
        h('pre', {}, h('code', {}, highlight(code, language))));
}

const FENCE = /^( {0,3})(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$/;
const HEADING = /^ {0,3}(#{1,6})\s+(.+?)\s*#*$/;
const BANNER = /^ {0,3}═{2,}\s*([^═]+?)\s*═{2,}\s*$/; // section titles of the agent's reports
const RULE = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+•]|\d{1,9}[.)])\s+(.*)$/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
const QUOTE = /^ {0,3}>\s?(.*)$/;

const width = text => text.replace(/\t/g, '    ').length;
const cells = line => line.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(cell => cell.trim());

/** Render *text*; `options.sources` turns [1] into links to the numbered sources. */
export function markdown(text, options = {}) {
    return blocks(text.replace(/\r\n?/g, '\n').split('\n'), options, 0);
}

function startsBlock(lines, index) {
    const line = lines[index];
    return FENCE.test(line) || HEADING.test(line) || BANNER.test(line) || RULE.test(line) || ITEM.test(line) || QUOTE.test(line)
        || (line.includes('|') && TABLE_RULE.test(lines[index + 1] ?? '') && lines[index + 1].includes('-'));
}

function blocks(lines, options, depth) {
    const nodes = [];
    let index = 0;
    while (index < lines.length) {
        const line = lines[index];
        let match;
        if (!line.trim()) {
            index += 1;
        } else if ((match = FENCE.exec(line))) {
            const [, indent, fence, language] = match;
            const code = [];
            index += 1;
            while (index < lines.length && !(lines[index].trim().startsWith(fence) && !lines[index].trim().slice(fence.length).replaceAll(fence[0], ''))) {
                // The indentation of the fence, as under "1. ", is not part of the code.
                code.push(lines[index].replace(new RegExp(`^ {0,${indent.length}}`), ''));
                index += 1;
            }
            index += 1;
            nodes.push(codeBlock(code.join('\n'), language));
        } else if ((match = HEADING.exec(line))) {
            // The page has its own h1 and h2.
            nodes.push(h(`h${Math.min(6, match[1].length + 2)}`, {}, inline(match[2], options)));
            index += 1;
        } else if ((match = BANNER.exec(line))) {
            nodes.push(h('h4', {}, inline(match[1], options)));
            index += 1;
        } else if (RULE.test(line)) {
            nodes.push(h('hr'));
            index += 1;
        } else if (QUOTE.test(line) && depth < 8) {
            const quoted = [];
            while (index < lines.length && (match = QUOTE.exec(lines[index]))) {
                quoted.push(match[1]);
                index += 1;
            }
            nodes.push(h('blockquote', {}, blocks(quoted, options, depth + 1)));
        } else if (ITEM.test(line) && depth < 8) {
            const [list, next] = listBlock(lines, index, options, depth);
            nodes.push(list);
            index = next;
        } else if (line.includes('|') && TABLE_RULE.test(lines[index + 1] ?? '')) {
            const head = cells(line);
            const rows = [];
            index += 2;
            while (index < lines.length && lines[index].trim() && lines[index].includes('|')) {
                rows.push(cells(lines[index]));
                index += 1;
            }
            nodes.push(h('div', {class: 'table-scroll'}, h('table', {},
                h('thead', {}, h('tr', {}, head.map(cell => h('th', {}, inline(cell, options))))),
                h('tbody', {}, rows.map(row => h('tr', {},
                    head.map((_, column) => h('td', {}, inline(row[column] ?? '', options)))))))));
        } else {
            const paragraph = [line.trim()];
            index += 1;
            while (index < lines.length && lines[index].trim() && !startsBlock(lines, index)) {
                paragraph.push(lines[index].trim());
                index += 1;
            }
            nodes.push(h('p', {}, inline(paragraph.join('\n'), options)));
        }
    }
    return nodes;
}

function listBlock(lines, start, options, depth) {
    const first = ITEM.exec(lines[start]);
    const indent = width(first[1]);
    const ordered = /\d/.test(first[2]);
    const list = ordered ? h('ol', {start: parseInt(first[2], 10)}) : h('ul');
    let index = start;
    while (index < lines.length) {
        const match = ITEM.exec(lines[index]);
        if (!match || width(match[1]) < indent || width(match[1]) > indent + 1
            || /\d/.test(match[2]) !== ordered || RULE.test(lines[index])) break;
        const content = [match[3]];
        index += 1;
        while (index < lines.length) {
            const line = lines[index];
            const lineIndent = width(/^\s*/.exec(line)[0]);
            if (!line.trim()) {
                // A blank line stays inside the item only if indented text follows.
                const next = lines[index + 1] ?? '';
                if (!next.trim() || width(/^\s*/.exec(next)[0]) <= indent + 1) break;
                content.push('');
            } else if (lineIndent > indent + 1) content.push(line.replace(/\t/g, '    ').slice(Math.min(lineIndent, indent + 2)));
            else if (startsBlock(lines, index)) break;
            else content.push(line.trim());
            index += 1;
        }
        const children = blocks(content, options, depth + 1);
        // A single paragraph needs no block spacing inside its item.
        if (children[0]?.tagName === 'P') children.splice(0, 1, ...children[0].childNodes);
        list.append(h('li', {}, children));
        // Loose lists separate their items with blank lines.
        let ahead = index;
        while (ahead < lines.length && !lines[ahead].trim()) ahead += 1;
        const following = ahead > index && ahead < lines.length ? ITEM.exec(lines[ahead]) : null;
        if (following && width(following[1]) === indent && /\d/.test(following[2]) === ordered) index = ahead;
    }
    return [list, index];
}
