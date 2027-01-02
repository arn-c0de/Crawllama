// The fixed-format reports of the OSINT lookups, drawn as a sheet of facts.
// Only the layout changes: every line of the report is kept, and lines that
// are no "label: value" go through the normal markdown.
import {h} from './dom.js';
import {entities, isDomain} from './followups.js';
import {t} from './i18n.js';
import {markdown} from './markdown.js';
import {facts} from './widgets.js';

const BANNER = /^\s*═{2,}\s*([^═]+?)\s*═{2,}\s*$/;
// "**Label:** value" or "   Label: value". Deeper lines belong to the list item above them.
const FACT = /^ {0,3}(?:\*\*([^*:\n]{2,40}):\*\*|([\p{L}][^:*\n]{1,32}):)\s+(\S.*)$/u;
const EMOJI = /^(?:[\p{Extended_Pictographic}\u{FE0F}\u{200D}]+\s*)+/u;
// "📍 IPv4 Addresses:" and "**Phone Variations:**"
const HEADING = /^(?:\*\*([^*\n]{2,60}):\*\*|(.{2,60}):)\s*$/u;
const RULE = /^\s*={5,}\s*$/;
const PROSE = /analysis|results|query/i; // sections with text of the model or of web pages
const GOOD = /^(?:✓|✅)/u;
const BAD = /^(?:✗|❌)/u;
const WARN = /^⚠️/u;

const title = text => text.replace(EMOJI, '').trim();

/** The report as [{title, parts: [{facts: [[label, value]]} | {text}]}]. */
export function parseReport(content) {
    const sections = [];
    let section = null;
    let prose = false;
    const open = (name, banner = false) => {
        section = {title: name, banner, parts: []};
        sections.push(section);
    };
    for (const line of content.split('\n')) {
        const banner = BANNER.exec(line);
        if (banner) {
            prose = PROSE.test(banner[1]) && !/breach/i.test(banner[1]);
            open(banner[1], true);
            continue;
        }
        if (!section) open('');
        if (RULE.test(line)) continue;
        const last = section.parts.at(-1);
        const fact = !prose && FACT.exec(line);
        const heading = !prose && !fact && HEADING.exec(line.trim());
        if (heading && !/^\s/.test(line) && (heading[1] || EMOJI.test(line))) open(title(heading[1] ?? heading[2]));
        else if (fact) {
            const pair = [title(fact[1] ?? fact[2]) || (fact[1] ?? fact[2]), fact[3]];
            if (last?.facts) last.facts.push(pair);
            else section.parts.push({facts: [pair]});
        } else if (last?.text !== undefined) last.text += `\n${line}`;
        else if (line.trim()) section.parts.push({text: line});
    }
    return sections.filter(({title: name, parts}) => name || parts.length);
}

/** *text* with a button for each address that can be looked up. *pick(tool, value)* starts it. */
function linked(text, pick) {
    if (!pick) return [text];
    const clean = text.trim().replace(/\.$/, '');
    const parts = isDomain(clean) ? [{tool: 'domain', value: clean}] : entities(text);
    return parts.map(part => typeof part === 'string' ? part : h('button', {
        type: 'button', class: 'entity', title: t('Look up {value}', {value: part.value}), onclick: () => pick(part.tool, part.value),
    }, part.value));
}

function value(text, pick) {
    const mood = GOOD.test(text) ? 'good' : BAD.test(text) ? 'bad' : WARN.test(text) ? 'warn' : '';
    const plain = text.replace(/^(?:✓|✗)\s*(True|False)$/u, (_, word) => t(word === 'True' ? 'Yes' : 'No'))
        .replace(/^True$/, t('Yes')).replace(/^False$/, t('No'));
    if (/https?:\/\/|\*\*|`/.test(plain)) return markdown(plain);
    return mood ? h('span', {class: `mark ${mood}`}, linked(plain, pick)) : linked(plain, pick);
}

/** A list whose every line is "• item", so that its addresses can be looked up too. */
function bullets(text, pick) {
    const lines = text.split('\n').filter(line => line.trim());
    if (!lines.length || !lines.every(line => /^\s*•\s+\S/.test(line) && !/https?:|\*\*/.test(line))) return null;
    return h('ul', {}, lines.map(line => h('li', {}, linked(line.replace(/^\s*•\s+/, ''), pick))));
}

/** Nodes for the report in *content*, or null if it has no facts to lay out. */
export function osintReport(content, {sources, pick} = {}) {
    const sections = parseReport(content);
    if (!sections.some(({parts}) => parts.some(part => part.facts))) return null;
    return sections.map(({title: name, banner, parts}) => h('section', {class: `osint ${banner ? 'osint-main' : ''}`.trim()},
        name && h(banner ? 'h3' : 'h4', {}, name),
        parts.map(part => part.facts
            ? facts(part.facts.map(([label, text]) => [label, value(text, pick)]))
            : bullets(part.text, pick) ?? markdown(part.text, {sources}))));
}
