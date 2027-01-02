// Follow-ups, OSINT sheets, code colours and PDF uploads of the chat page.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const {all, fakeDocument} = require('./fake-dom.cjs');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));
const texts = (nodes, tag) => all(nodes, tag).map(node => node.textContent);

test('addresses in a text are found, private and partial ones are not', async () => {
    const {entities, lookups} = await load('followups.js');
    const found = text => entities(text).filter(part => typeof part !== 'string').map(part => part.value);
    const text = 'Mail a.b@example.com, 8.8.8.8 and 192.168.0.1, 10.0.0.1, 1.2.3.4.5, v1.2.3.400.';
    assert.deepEqual(found(text), ['a.b@example.com', '8.8.8.8']);
    assert.equal(entities(text).map(part => part.value ?? part).join(''), text);
    assert.deepEqual(lookups('a@example.com 8.8.8.8 8.8.8.8', 'email:a@example.com').map(({tool, value}) => [tool, value]),
        [['domain', 'example.com'], ['ip', '8.8.8.8']]);
    const started = Date.now();
    for (const part of ['a.', '1.', 'a@', 'a@a.', '-']) entities(part.repeat(20_000));
    assert.ok(Date.now() - started < 3000, `${Date.now() - started} ms`);
});

test('the next steps fit the answer', async () => {
    const {followUps} = await load('followups.js');
    const calls = [];
    const on = {again: mode => calls.push(['again', mode]), ask: (...args) => calls.push(['ask', ...args]), tool: (...args) => calls.push(['tool', ...args])};
    const question = {content: 'Why?'};
    const steps = (message, answer = 'Short [1].') => followUps({message, question, answer}, on);
    const sources = [{number: 1, url: 'https://www.a.example/x', title: 'A'}];
    const list = steps({report: {complexity: 'low', mode: 'auto'}, sources}, `${'x'.repeat(700)} [1]`);
    list.forEach(step => step.run());
    assert.deepEqual(calls.map(([name, first]) => [name, first]), [['again', 'high'], ['ask', 'Summarize your last answer in three sentences.'], ['tool', 'site']]);
    assert.deepEqual(calls[2], ['tool', 'site', 'a.example', 'Why?']);
    assert.deepEqual(steps({report: {complexity: 'high', mode: 'high'}}), []);
    assert.deepEqual(steps({report: {complexity: 'low', mode: 'offline'}}), []);
    assert.deepEqual(steps({error: 'failed'}), []);
    assert.deepEqual(steps({report: {complexity: 'osint'}}, 'IP 8.8.8.8').map(step => step.label), ['Check 8.8.8.8']);
});

test('an OSINT report becomes sheets of facts without losing a line', async t => {
    fakeDocument(t);
    const {osintReport} = await load('osint-report.js');
    const picked = [];
    const report = [
        '', '═══ Domain Intelligence ═══', '', '🌐 Domain Analysis: example.com', '   Confidence: 85.0%', '', '📍 IPv4 Addresses:', '   • 93.184.216.34', '',
        '🔧 NS Records (Name Servers):', '   • ns1.example.net', '', '**Valid:** ✗ False', 'A free remark <img src=x>.', '',
        '═══ AI Analysis ═══', '', 'Risk: this stays a sentence of the model.',
    ].join('\n');
    const nodes = osintReport(report, {pick: (...args) => picked.push(args)});
    assert.deepEqual(texts(nodes, 'H3'), ['Domain Intelligence', 'AI Analysis']);
    assert.deepEqual(texts(nodes, 'H4'), ['IPv4 Addresses', 'NS Records (Name Servers)']);
    assert.deepEqual(texts(nodes, 'DT'), ['Confidence', 'Valid']);
    assert.deepEqual(texts(nodes, 'DD'), ['85.0%', 'No']);
    all(nodes, 'BUTTON').forEach(button => button.click());
    assert.deepEqual(picked, [['ip', '93.184.216.34'], ['domain', 'ns1.example.net']]);
    assert.equal(all(nodes, 'IMG').length, 0);
    const text = nodes.map(node => node.textContent).join('\n');
    for (const line of ['Domain Analysis: example.com', 'A free remark <img src=x>.', 'Risk: this stays a sentence']) assert.ok(text.includes(line), line);
    assert.equal(osintReport('Just a sentence.'), null);
});

test('code keeps its text and gets colours only in a known language', async t => {
    fakeDocument(t);
    const {highlight} = await load('highlight.js');
    const code = 'def f(x):  # it\'s "fine"\n    return "a # b" + 12\n';
    const nodes = highlight(code, 'Python');
    assert.equal(nodes.map(node => node.textContent ?? node).join(''), code);
    assert.deepEqual(nodes.filter(node => node.className).map(node => [node.className.slice(5), node.textContent]),
        [['keyword', 'def'], ['comment', '# it\'s "fine"'], ['keyword', 'return'], ['string', '"a # b"'], ['number', '12']]);
    assert.deepEqual(highlight(code, 'brainfuck'), [code]);
    assert.deepEqual(highlight(code), [code]);
    const started = Date.now();
    for (const part of ['"', '\'', '/*', '`', '\\"', '#', '"""']) highlight(part.repeat(6000), 'js');
    assert.ok(Date.now() - started < 3000, `${Date.now() - started} ms`);
});

test('a PDF is converted by the server, other binary files are refused', async t => {
    const before = globalThis.window;
    globalThis.window = {location: new URL('http://localhost:8000/')};
    t.after(() => { globalThis.window = before; });
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (url, {headers, body}) => {
        const {pathname} = new URL(url);
        requests.push([pathname, headers['Content-Type'], body]);
        return Response.json(pathname === '/csrf-token' ? {csrf_token: 'token'} : pathname === '/documents/text' ? {text: 'page text'} : {upload: 'u'});
    });
    const {setApiKey} = await load('api.js');
    const {addDocument} = await load('documents.js');
    setApiKey('key');
    const file = (name, text) => ({name, size: text.length, arrayBuffer: async () => new TextEncoder().encode(text).buffer});
    await addDocument(file('Report.PDF', '%PDF-1.7 ...'));
    const [, convert, add] = requests;
    assert.deepEqual(convert.slice(0, 2), ['/documents/text', 'application/octet-stream']);
    assert.equal(new TextDecoder().decode(convert[2]), '%PDF-1.7 ...');
    assert.deepEqual([add[0], JSON.parse(add[2]).text, JSON.parse(add[2]).name], ['/documents', 'page text', 'Report.PDF']);
    requests.length = 0;
    await assert.rejects(addDocument(file('sheet.xlsx', 'PK\u0003\u0004')), /Only text, PDF and Word/);
    await assert.rejects(addDocument({name: 'big.pdf', size: 26 * 1024 * 1024, arrayBuffer() { assert.fail('read'); }}), /25 MB/);
    assert.deepEqual(requests, []);
});
