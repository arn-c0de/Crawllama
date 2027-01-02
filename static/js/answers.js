// What the agent reports about an answer, made ready for the page: its text
// without the appended lists, its progress, its errors and its details.
import {h} from './dom.js';
import {formatNumber, t} from './i18n.js';
import {hostname, splitSources} from './sources.js';

const STEP_LABELS = {
    web_search: 'Searching the web', wiki_lookup: 'Looking it up on Wikipedia', rag_search: 'Searching local documents',
    read_page: 'Reading a page', read_url: 'Reading a page', 'osint.email': 'Checking the email address',
    'osint.phone': 'Checking the phone number', 'osint.ip': 'Checking the IP address', 'osint.domain': 'Checking the domain',
    'osint.username': 'Looking for profiles', 'osint.advanced_search': 'Searching with operators', 'osint.company': 'Researching the company',
};

/** What a step event of a running answer means. *loaded*: the model has answered before in this run. */
export function stepLabel(event, loaded = false) {
    if (event.step === 'started') return t('Analyzing the question');
    if (event.step === 'waiting') return loaded ? t('The model is reading') : t('Loading the model and reading the question');
    if (event.step === 'thinking') return t('The model is thinking');
    if (event.step === 'llm') return t('Model step done ({seconds} s)', {seconds: formatNumber(event.seconds)});
    if (event.step === 'escalated') return t('Not certain enough, searching more thoroughly');
    const label = STEP_LABELS[event.name];
    return label ? t(label) : t('Using {tool}', {tool: event.name.replace(/[._]/g, ' ')});
}

const ERRORS = {
    cancelled: 'Stopped.',
    llm_unavailable: 'Ollama is not reachable. Start it with "ollama serve", or choose a cloud provider.',
    model_missing: 'The selected model is not installed in Ollama. Choose another one.',
    storage_limit: 'Chat storage limit reached. Clear or delete old chats.',
    busy: 'The chat is in use. Try again.',
    not_found: 'Chat not found',
    failed: 'No answer could be created. Details are in the server log.',
};

/** The sentence for the error *code* of an answer that was not created. */
export const errorText = code => t(ERRORS[code] ?? ERRORS.failed);

// Fixed replies of the document search, which the agent writes in English.
const NOTICES = new Set([
    'No relevant documents found.', 'Local document search failed. Check the RAG configuration and local index.',
    'Local document search is unavailable. Enable RAG and check the local index.',
    'Local document search failed. The embedding model does not answer. Check that Ollama is running and the model is installed.',
]);

// Every OSINT answer ends with the remaining lookups: kept, but out of the way.
const LIMIT_LABELS = {'Queries this hour': 'Lookups in the last hour', Email: 'Email lookups left', Phone: 'Phone lookups left', General: 'Other lookups left'};
const LIMITS = /\n+═+ Usage Stats ═+\n([\s\S]*)$/;

/** The agent appends its source list as text; the page has its own one. */
export function answerText({content: full, sources}) {
    if (NOTICES.has(full)) return t(full);
    const content = full.replace(LIMITS, '');
    return sources?.length ? content.replace(/\n+═+ (?:Source Reference|Processed Sources) ═+\n[\s\S]*?(?=\n\n⚠️|$)/, '') : content;
}

/** The remaining lookups at the end of an OSINT answer, if it has them. */
export const limitsText = content => LIMITS.exec(content)?.[1];

export function lookupLimits(text) {
    const facts = [...text.matchAll(/^[\s•]*([^:\n]+): *(\S.*)$/gm)];
    return h('dl', {class: 'facts report'}, facts.map(([, label, value]) => [h('dt', {}, t(LIMIT_LABELS[label] ?? label)), h('dd', {}, value)]));
}

const COMPLEXITY = {low: 'Low', mid: 'Medium', high: 'High', osint: 'OSINT lookup', result_reference: 'Source of this chat', standard: 'Direct'};

/** How an answer came about: the "Details" below it. */
export function report(data) {
    const facts = [
        [t('Complexity'), t(COMPLEXITY[data.complexity] ?? data.complexity)], [t('Agent'), data.agent],
        [t('Model'), data.model],
        [t('Confidence'), typeof data.confidence === 'number' && `${formatNumber(Math.round(data.confidence * 100))} %`],
        [t('Duration'), `${formatNumber(Math.round(data.elapsed * 10) / 10)} s${data.cached ? ` (${t('from cache')})` : ''}`],
        [t('Attempts'), data.attempts], [t('Search steps'), data.steps],
        [t('Reasoning'), data.reasoning.join(' · ')], [t('Searched for'), data.search_queries.join(' · ')],
        [t('Fallback'), {multihop_empty: t('A new answer was created with a single search.'), multihop_reused: t('The earlier answer was kept.')}[data.fallback]],
        ...data.escalations.map(item => [t('Escalation'), `${item.from_agent} → ${item.to_agent}${item.reason ? `: ${item.reason}` : ''}`]),
    ].filter(([, value]) => value);
    return h('dl', {class: 'facts report'}, facts.map(([label, value]) => [h('dt', {}, label), h('dd', {}, String(value))]));
}

export const passageList = passages => h('div', {class: 'sources passages'}, h('ol', {}, passages.map(passage => h('li', {},
    h('span', {class: 'source-number'}, passage.number), h('div', {}, h('strong', {}, passage.name), h('p', {}, passage.text))))));

/** The first websites of an answer, so that its basis shows without opening the list. */
export function hosts(message) {
    const {cited, others} = splitSources(message.sources, answerText(message));
    const names = [...new Set([...cited, ...others].map(source => hostname(source.url)))];
    return names.slice(0, 2).join(', ') + (names.length > 2 ? ` +${names.length - 2}` : '');
}
