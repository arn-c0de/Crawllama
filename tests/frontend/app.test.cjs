const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const scripts = path.resolve(__dirname, '../../static/js');
const load = name => import(pathToFileURL(path.join(scripts, name)));

test('every literal text of the page has a German translation with the same placeholders', async () => {
    const {DE} = await load('i18n.js');
    const missing = new Set();
    for (const file of fs.readdirSync(scripts).filter(name => name !== 'i18n.js')) {
        const source = fs.readFileSync(path.join(scripts, file), 'utf8');
        for (const [, text] of source.matchAll(/\bt\(\s*'((?:[^'\\]|\\.)*)'/g)) {
            if (!Object.hasOwn(DE, text.replace(/\\(.)/g, '$1'))) missing.add(`${file}: ${text}`);
        }
        // Labels kept in tables and translated when they are drawn
        for (const [, text] of source.matchAll(/\b(?:label|hint|topicLabel): '((?:[^'\\]|\\.)*)'/g)) {
            if (!Object.hasOwn(DE, text.replace(/\\(.)/g, '$1'))) missing.add(`${file}: ${text}`);
        }
    }
    assert.deepEqual([...missing], []);
    const holes = text => [...text.matchAll(/\{\w+\}/g)].map(String).sort();
    for (const [source, german] of Object.entries(DE)) assert.deepEqual(holes(german), holes(source), source);
});

test('t() fills placeholders and falls back to the English source', async () => {
    const {t} = await load('i18n.js');
    assert.equal(t('Unknown {a} and {b}', {a: '$&'}), 'Unknown $& and {b}');
});

/** Just enough DOM for markdown.js; text and elements stay distinguishable. */
function fakeDocument(t) {
    class Node {
        constructor(tag) { this.tagName = tag.toUpperCase(); this.childNodes = []; this.attributes = {}; }
        append(...nodes) { this.childNodes.push(...nodes); }
        setAttribute(key, value) { this.attributes[key] = String(value); }
        addEventListener() {}
        get textContent() { return this.childNodes.map(node => node.textContent ?? node).join(''); }
    }
    const before = [globalThis.document, globalThis.Node];
    globalThis.Node = Node;
    globalThis.document = {createElement: tag => new Node(tag), createElementNS: (_, tag) => new Node(tag)};
    t.after(() => { [globalThis.document, globalThis.Node] = before; });
}
const all = (nodes, tag) => nodes.flatMap(node => node.childNodes
    ? [...(node.tagName === tag ? [node] : []), ...all(node.childNodes, tag)] : []);

test('markup and script links inside an answer stay text', async t => {
    fakeDocument(t);
    const {markdown} = await load('markdown.js');
    const nodes = markdown('<img src=x onerror=alert(1)> [click](javascript:alert(1)) **bold** https://example.com/a.');
    assert.equal(all(nodes, 'IMG').length, 0);
    assert.deepEqual(all(nodes, 'A').map(node => node.attributes.href), ['https://example.com/a']);
    assert.match(nodes[0].textContent, /<img src=x onerror=alert\(1\)> click bold/);
    assert.equal(all(nodes, 'STRONG').length, 1);
});

test('markdown draws lists, tables, code and links only known citations', async t => {
    fakeDocument(t);
    const {markdown} = await load('markdown.js');
    const text = '# Title\n\n1. one\n   - nested\n2. two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```py\n<b>\n```\n\nSee [2] and [9].';
    const nodes = markdown(text, {sources: [{number: 2, url: 'https://example.com/', title: 'Example'}]});
    assert.deepEqual(nodes.map(node => node.tagName), ['H3', 'OL', 'DIV', 'DIV', 'P']);
    assert.equal(all(nodes, 'LI').length, 3);
    assert.equal(all(nodes, 'TD').length, 2);
    assert.equal(all(nodes, 'PRE')[0].textContent, '<b>');
    assert.deepEqual(all(nodes, 'A').map(node => node.textContent), ['2']);
    assert.match(nodes.at(-1).textContent, /and \[9\]/);
    const report = markdown('═══ Domain Intelligence ═══\ntext');
    assert.deepEqual(report.map(node => [node.tagName, node.textContent]), [['H4', 'Domain Intelligence'], ['P', 'text']]);
});

test('cited numbers are found in text but not in code or links', async () => {
    const {citedNumbers} = await load('markdown.js');
    assert.deepEqual(citedNumbers('Yes [1], **bold [2, 3]** `list[4]` [5](https://e.example) [6].'), [1, 2, 3, 6]);
    assert.deepEqual(citedNumbers(''), []);
});

test('hostile markdown is drawn in reasonable time', async t => {
    fakeDocument(t);
    const {markdown} = await load('markdown.js');
    const started = Date.now();
    for (const part of ['*', '_', '[', '`', '**a', '> ', '[a](', '~~', '- ', '|']) markdown(part.repeat(5000));
    assert.ok(Date.now() - started < 5000, `${Date.now() - started} ms`);
});

function fakeApp(state) {
    const calls = [];
    const app = new Proxy({state, hasMessages: () => true}, {
        get: (target, key) => target[key] ?? ((...args) => calls.push([key, ...args])),
    });
    return {app, calls};
}

test('slash commands resolve to the same actions as the menus', async () => {
    const {actions, parseCommand} = await load('actions.js');
    const {app, calls} = fakeApp({is_admin: true, can_write: true, plugin_commands: ['greet']});
    const list = actions(app);
    for (const command of ['help', 'settings', 'model', 'clear', 'clear-cache', 'clear-memory', 'clear-all', 'save', 'load',
        'status', 'stats', 'restart', 'plugins', 'export', 'export-report', 'exit', 'quit']) {
        assert.ok(parseCommand(`/${command}`, list)?.action, command);
    }
    const model = parseCommand('/model Qwen3:4b', list);
    assert.deepEqual([model.action.id, model.args], ['model', 'Qwen3:4b']);
    parseCommand('/export-report TXT', list).action.run();
    const plugin = parseCommand('/greet "A B"', list);
    plugin.action.run(plugin.args);
    assert.deepEqual(calls, [['exportReport', 'txt'], ['pluginCommand', 'greet', '"A B"']]);
    assert.deepEqual(parseCommand('/hlep', list), {unknown: 'hlep', suggestion: 'help'});
    assert.equal(parseCommand('/etc/hosts explained', list), null);
});

test('a typed command comes before actions that merely contain its letters', async () => {
    const {actions, search} = await load('actions.js');
    const list = actions(fakeApp({is_admin: true, can_write: true}).app);
    assert.match(search(list, 'e')[0].slash[0], /^e/);
    assert.equal(search(list, 'mem')[0].id, 'memory');
    assert.equal(search(list, 'cache')[0].id, 'clear-cache');
    assert.deepEqual(search(list, ''), list);
});

test('read-only callers are not offered actions the server would refuse', async () => {
    const {actions} = await load('actions.js');
    const ids = actions(fakeApp({is_admin: false, can_write: false, plugin_commands: ['greet']}).app).map(action => action.id);
    for (const id of ['model', 'restart', 'clear', 'clear-memory', 'clear-all', 'plugin-greet']) assert.ok(!ids.includes(id), id);
    assert.ok(ids.includes('help'));
});

test('research tools build the operators of the command line', async () => {
    const {RESEARCH, needsTerms} = await load('research.js');
    const build = (id, ...args) => RESEARCH.find(tool => tool.id === id).build(...args);
    assert.equal(build('email', 'a@example.com'), 'email:a@example.com');
    assert.equal(build('phone', '+49 151 1'), 'phone:"+49 151 1"');
    assert.equal(build('site', 'docs', 'example.com'), 'site:example.com docs');
    for (const tool of RESEARCH) assert.equal(needsTerms(tool.build('value', 'field')), Boolean(tool.osint), tool.id);
});

test('files are split without losing text or breaking characters', async () => {
    const {splitParts, decodeText} = await load('documents.js');
    for (const text of ['a\n\nb\n'.repeat(50), '😀'.repeat(101), 'x'.repeat(95), 'short']) {
        const parts = splitParts(text, 21);
        assert.equal(parts.join(''), text);
        assert.ok(parts.every(part => part.length && part.length <= 21 && part.isWellFormed()));
    }
    const bytes = values => new Uint8Array(values);
    assert.equal(decodeText(new TextEncoder().encode('Grüße')), 'Grüße');
    assert.equal(decodeText(bytes([0x47, 0x72, 0xfc, 0xdf, 0x65])), 'Grüße');
    for (const binary of [[0x25, 0x50, 0x44, 0x46, 0x2d], [0x50, 0x4b, 3, 4], [65, 0, 66], [32, 10]]) {
        assert.throws(() => decodeText(bytes(binary)));
    }
});

test('document parts fit the JSON body budget and oversized files are rejected before reading', async () => {
    const {addDocument, splitParts} = await load('documents.js');
    const text = '\u0001'.repeat(30_001) + '😀'.repeat(15_000);
    const parts = splitParts(text);
    const encoder = new TextEncoder();
    assert.equal(parts.join(''), text);
    assert.ok(parts.every(part => part.isWellFormed() && encoder.encode(JSON.stringify(part)).length <= 120 * 1024));
    await assert.rejects(addDocument({
        name: 'large.txt', size: 10_000_000, arrayBuffer() { assert.fail('Unexpected file read'); },
    }), /too long/);
});

test('chosen sources become the syntax of the command line', async () => {
    const {filterSources, sourceQuery, splitSources} = await load('sources.js');
    assert.equal(sourceQuery([2]), 'Source 2');
    assert.equal(sourceQuery([1, 3], 'Who runs it?'), 'Sources 1, 3: Who runs it?');
    const sources = [
        {number: 1, url: 'https://a.example/', title: 'Alpha', snippet: 'red fox'},
        {number: 2, url: 'https://b.example/', title: 'Beta'},
        {number: 3, url: 'javascript:alert(1)', title: 'Gamma'},
    ];
    const {cited, others} = splitSources(sources, 'See [2].');
    assert.deepEqual([cited, others].map(list => list.map(source => source.number)), [[2], [1]]);
    assert.deepEqual(filterSources(sources, 'FOX alpha').map(source => source.number), [1]);
    assert.equal(filterSources(sources, '').length, 3);
});
