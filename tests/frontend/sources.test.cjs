// The source panel and the helpers around it show addresses that came from
// search results: only web pages may become links, and hosts are named honestly.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const {all, fakeDocument, tree} = require('./fake-dom.cjs');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));

async function page(t) {
    const dom = fakeDocument(t);
    const {setLanguage} = await load('i18n.js');
    setLanguage('en');
    globalThis.getSelection = () => '';
    t.after(() => { delete globalThis.getSelection; });
    return dom;
}

const SOURCES = [
    {number: 1, url: 'https://www.alpha.example/page?x=1', title: 'Alpha <script>alert(1)</script>', snippet: 'red fox <img src=x onerror=alert(1)>'},
    {number: 2, url: 'javascript:alert(1)', title: 'Script'},
    {number: 3, url: 'https://user:secret@gamma.example/', title: 'Password'},
    {number: 4, url: 'HTTP://Delta.example/A B', title: 'Delta'},
    {number: 5, url: 'data:text/html,<script>alert(1)</script>', title: 'Data'},
    {number: 6, url: '//epsilon.example/', title: 'No scheme'},
    {number: 7, url: 'https://eta.example/', title: 'Eta'},
];

/** Build the panel; *on* records what it asks the page to do. */
async function panel(t, options = {}) {
    await page(t);
    const {sourcePanel} = await load('sources.js');
    const calls = [];
    const on = new Proxy({}, {get: (_, name) => (...args) => calls.push([name, ...args])});
    const built = sourcePanel({sources: SOURCES, text: 'Answer [7].', queries: [], canAsk: true, outdated: false, canSearch: true, ...options}, on);
    const buttons = () => Object.fromEntries(all(built.node, 'BUTTON').map(node => [node.textContent || node.attributes.title, node]));
    const cards = () => all(built.node, 'LI').map(card => Number(all(card, 'SPAN')[0].textContent));
    return {...built, calls, buttons, cards};
}

test('the source panel lists and links only pages with a web address', async t => {
    const {node, cards} = await panel(t);
    // Cited first; sources 2, 3, 5 and 6 have no address that may be opened.
    assert.deepEqual(cards(), [7, 1, 4]);
    assert.deepEqual(tree(all(node, 'A')), [
        ['a', {href: 'https://eta.example/', target: '_blank', rel: 'noopener noreferrer'}, 'Eta'],
        ['a', {href: 'https://www.alpha.example/page?x=1', target: '_blank', rel: 'noopener noreferrer'}, 'Alpha <script>alert(1)</script>'],
        ['a', {href: 'http://delta.example/A%20B', target: '_blank', rel: 'noopener noreferrer'}, 'Delta'],
    ]);
    assert.deepEqual(all(node, 'SMALL').map(host => host.textContent), ['eta.example', 'alpha.example', 'delta.example']);
    assert.deepEqual(tree(all(node, 'P')), [['p', {title: SOURCES[0].snippet}, SOURCES[0].snippet]]);
    assert.deepEqual([...new Set(all(node).map(element => element.tagName))].filter(tag => ['SCRIPT', 'IMG', 'IFRAME'].includes(tag)), []);
});

test('the buttons of a source card copy its address and search its site', async t => {
    const copied = [];
    const navigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {clipboard: {writeText: async text => { copied.push(text); }}}});
    t.after(() => Object.defineProperty(globalThis, 'navigator', navigator));
    t.mock.timers.enable({apis: ['setTimeout']});
    const {node, calls} = await panel(t);
    document.getElementById = () => document.createElement('div');
    const [, alpha] = all(node, 'LI');
    const [copy, site] = all(alpha, 'BUTTON');
    copy.click();
    site.click();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(copied, ['https://www.alpha.example/page?x=1']);
    assert.deepEqual(calls, [['site', 'alpha.example']]);
    assert.equal(site.attributes.title, 'Search only alpha.example');

    const reader = await panel(t, {canSearch: false});
    assert.equal(all(all(reader.node, 'LI')[0], 'BUTTON').length, 1);
});

test('selecting sources decides what can be asked about them', async t => {
    const {node, update, calls, buttons} = await panel(t);
    const boxes = all(node, 'INPUT');
    assert.deepEqual(boxes.map(box => box.attributes['aria-label']), ['Select source 7', 'Select source 1', 'Select source 4']);
    const state = () => ['Ask', 'Summarize', 'Compare'].map(name => !buttons()[name].disabled);

    update({chosen: [], busy: false});
    assert.deepEqual(state(), [false, false, false]);
    boxes[1].fire('change');
    assert.deepEqual(calls.pop(), ['choose', [1]]);

    update({chosen: [1], busy: false});
    assert.deepEqual(state(), [true, true, false]);
    assert.deepEqual(boxes.map(box => box.checked), [false, true, false]);
    assert.equal(all(node, 'SPAN').find(span => span.attributes.role === 'status').textContent, '1 selected');
    boxes[0].fire('change');
    assert.deepEqual(calls.pop(), ['choose', [1, 7]]);
    boxes[1].fire('change');
    assert.deepEqual(calls.pop(), ['choose', []]);
    // A click on the card selects too, but not while its text is being marked.
    all(node, 'LI')[2].fire('click');
    assert.deepEqual(calls.pop(), ['choose', [1, 4]]);
    globalThis.getSelection = () => 'marked text';
    all(node, 'LI')[2].fire('click');
    assert.deepEqual(calls, []);

    update({chosen: [1, 7], busy: false});
    assert.deepEqual(state(), [true, true, true]);
    update({chosen: [1, 7, 4], busy: false});
    assert.deepEqual(state(), [true, true, false]);
    // While an answer is being written nothing can be sent.
    update({chosen: [1, 7], busy: true});
    assert.deepEqual(state(), [false, false, false]);

    buttons().Ask.click();
    buttons().Summarize.click();
    buttons().Compare.click();
    assert.deepEqual(calls.map(([name]) => name), ['ask', 'summarize', 'compare']);
});

test('"select all" means the sources the filter shows', async t => {
    const sources = Array.from({length: 8}, (_, index) => ({
        number: index + 1, url: `https://site${index + 1}.example/`, title: index % 2 ? 'Odd fox' : 'Even owl', snippet: index === 7 ? 'fox den' : '',
    }));
    const {node, update, calls, buttons, cards} = await panel(t, {sources, text: ''});
    update({chosen: [], busy: false});
    const [filter] = all(node, 'INPUT').filter(input => input.attributes.type === 'search');
    assert.equal(cards().length, 8);
    buttons()['Select all'].click();
    assert.deepEqual(calls.pop(), ['choose', [1, 2, 3, 4, 5, 6, 7, 8]]);

    filter.value = 'FOX  odd';
    filter.fire('input');
    assert.deepEqual(cards(), [2, 4, 6, 8]);
    update({chosen: [1], busy: false});
    buttons()['Select all'].click();
    assert.deepEqual(calls.pop(), ['choose', [1, 2, 4, 6, 8]]);
    // With all of the shown ones chosen the button takes exactly those away again.
    update({chosen: [1, 2, 4, 6, 8], busy: false});
    buttons()['Select none'].click();
    assert.deepEqual(calls.pop(), ['choose', [1]]);

    filter.value = 'no such page';
    filter.fire('input');
    assert.deepEqual(cards(), []);
    assert.equal(buttons()['Select all'].disabled, true);
    assert.equal(all(node, 'P').at(-1).textContent, 'Nothing found');
});

test('sources that cannot be used in the chat can be read but not selected', async t => {
    const old = await panel(t, {canAsk: false, outdated: true});
    assert.equal(all(old.node, 'INPUT').length, 0);
    all(old.node, 'LI')[0].fire('click');
    assert.deepEqual(old.calls, []);
    assert.deepEqual(Object.keys(old.buttons()).filter(name => ['Ask', 'Summarize', 'Compare', 'Select all'].includes(name)), []);
    old.buttons()['Show latest sources'].click();
    assert.deepEqual(old.calls.map(([name]) => name), ['latest']);
    // Few sources need no filter.
    assert.equal(all((await panel(t)).node, 'INPUT').filter(input => input.attributes.type === 'search').length, 0);
});

test('a host is named without www, without credentials and with lookalike letters spelled out', async () => {
    const {hostname} = await load('sources.js');
    assert.equal(hostname('https://www.Example.com:8443/a?b#c'), 'example.com');
    assert.equal(hostname('https://user:secret@example.com/'), 'example.com');
    assert.equal(hostname('https://www.www.example/'), 'www.example');
    // A Cyrillic "а" in "аpple.com" is not the Latin one: the name shows it.
    assert.equal(hostname('https://\u0430pple.com/'), 'xn--pple-43d.com');
    assert.equal(hostname('https://example.com.evil.example/https://example.com'), 'example.com.evil.example');
    assert.equal(hostname('not an address'), 'not an address');
});

test('the websites named below an answer are those of its usable sources', async t => {
    await page(t);
    const {hosts, answerText} = await load('answers.js');
    const sources = [...SOURCES, {number: 8, url: 'https://alpha.example/other', title: 'Alpha again'}, {number: 9, url: 'https://theta.example/', title: 'Theta'}];
    assert.equal(hosts({content: 'Answer [7].', sources}), 'eta.example, alpha.example +2');
    assert.equal(hosts({content: 'Answer.', sources: SOURCES.slice(1, 3)}), '');
    // A long row of underscores in an answer once ended in a stack overflow here.
    assert.equal(hosts({content: `Name: ${'_'.repeat(20_000)} [1]`, sources}), 'alpha.example, delta.example +2');

    const list = 'Answer [1].\n\n═══ Processed Sources ═══\n1. Alpha - https://www.alpha.example/page\n2. Script - javascript:alert(1)';
    assert.equal(answerText({content: list, sources}), 'Answer [1].');
    assert.equal(answerText({content: list, sources: []}), list);
});

test('passages of local documents are shown as text', async t => {
    await page(t);
    const {passageList} = await load('answers.js');
    const node = passageList([{number: 1, name: '<b>notes</b>.md', text: '[x](javascript:alert(1)) <script>alert(1)</script>'}]);
    assert.deepEqual(tree(all(node, 'LI')), [['li', ['span', {class: 'source-number'}, '1'],
        ['div', ['strong', '<b>notes</b>.md'], ['p', '[x](javascript:alert(1)) <script>alert(1)</script>']]]]);
});
