// What can be asked next: buttons below the latest answer, and the domains,
// addresses and emails in a text that can be looked up.
import {t} from './i18n.js';
import {hostname, splitSources} from './sources.js';


const OCTET = '(?:25[0-5]|2[0-4]\\d|1?\\d?\\d)';
const ENTITY = new RegExp([
    '(?<email>[\\w.+-]{1,64}@(?:[a-z\\d-]{1,63}\\.){1,5}[a-z]{2,24})\\b',
    `(?<![\\w.:/-])(?<ip>${OCTET}(?:\\.${OCTET}){3})(?![\\w.-]*\\w|/\\d)`,
].join('|'), 'gi');
const DOMAIN = /^(?:[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?\.){1,5}[a-z]{2,24}$/i;
const PRIVATE_IP = /^(?:0|10|127|169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01])|22[4-9]|2[3-5]\d)\./;

/** Split *text* into strings and {tool, value} for what the research tools can look up. */
export function entities(text) {
    const parts = [];
    let position = 0;
    for (const match of text.matchAll(ENTITY)) {
        const {email, ip} = match.groups;
        if (ip && PRIVATE_IP.test(ip)) continue;
        if (match.index > position) parts.push(text.slice(position, match.index));
        parts.push(email ? {tool: 'email', value: email} : {tool: 'ip', value: ip});
        position = match.index + match[0].length;
    }
    if (position < text.length) parts.push(text.slice(position));
    return parts;
}

/** A value that is a domain as a whole, for example a name server. */
export const isDomain = value => DOMAIN.test(value.replace(/\.$/, ''));


/** The lookups an OSINT *answer* suggests, without what the *question* already asked for. */
export function lookups(answer, question, limit = 3) {
    const asked = question.toLowerCase();
    const found = new Map();
    for (const part of entities(answer)) {
        if (typeof part === 'string') continue;
        const options = [part];
        if (part.tool === 'email') options.push({tool: 'domain', value: part.value.split('@')[1]});
        for (const option of options) {
            const key = option.value.toLowerCase();
            const known = option.tool === 'domain' ? asked.includes(`domain:${key}`) : asked.includes(key);
            if (!known && !found.has(key)) found.set(key, option);
        }
    }
    return [...found.values()].slice(0, limit);
}

/**
 * The buttons below the latest answer. Each is {label, icon, run}.
 * *on*: {again(mode), ask(text, mode), tool(id, field, value)}.
 */
export function followUps({message, question, answer}, on) {
    if (message.error || !question) return [];
    const {complexity, mode} = message.report ?? {};
    if (complexity === 'osint') {
        return lookups(answer, question.content).map(({tool, value}) =>
            ({label: t('Check {value}', {value}), icon: {email: 'mail', ip: 'server', domain: 'globe'}[tool], run: () => on.tool(tool, '', value)}));
    }
    const list = [];
    if (['low', 'mid', 'standard'].includes(complexity) && mode !== 'high' && mode !== 'offline' && !message.passages?.length) {
        list.push({label: t('Search more thoroughly'), icon: 'search', run: () => on.again('high')});
    }
    if (answer.length > 600) list.push({label: t('Shorter'), icon: 'note', run: () => on.ask(t('Summarize your last answer in three sentences.'), 'offline')});
    const {cited} = splitSources(message.sources ?? [], answer);
    if (cited.length) {
        const host = hostname(cited[0].url);
        list.push({label: t('Search only {host}', {host}), icon: 'globe', run: () => on.tool('site', host, question.content)});
    }
    return list;
}
