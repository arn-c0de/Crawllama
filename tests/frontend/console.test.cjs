const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const directory = path.resolve(__dirname, '../../static');
const importModule = name => import(pathToFileURL(path.join(directory, 'js', name)));
const origin = 'http://localhost:8000';
const reply = (data, status = 200) => Response.json(data, {status});

async function client(t, fetch) {
    const before = globalThis.window;
    globalThis.window = {location: new URL('/', origin)};
    t.after(() => {
        if (before === undefined) delete globalThis.window;
        else globalThis.window = before;
    });
    t.mock.method(globalThis, 'fetch', fetch);
    const module = await importModule('api.js');
    module.setApiKey('test-key');
    return module;
}

test('the console entrypoint loads its local module without inline handlers', () => {
    const html = fs.readFileSync(path.join(directory, 'index.html'), 'utf8');
    assert.match(html, /<script type="module" src="\/static\/js\/app\.js"><\/script>/);
    assert.doesNotMatch(html, /onclick=/);
    for (const asset of html.matchAll(/(?:src|href)="\/static\/([^"]+)"/g)) {
        assert.ok(fs.existsSync(path.join(directory, asset[1])), asset[1]);
    }
});

test('memory deletion requests CSRF and keeps credentials on the same origin', async t => {
    const requests = [];
    const {api} = await client(t, async (url, options) => {
        requests.push({url, ...options});
        return url.endsWith('/csrf-token') ? reply({csrf_token: 'fixture-csrf'}) : reply({status: 'success'});
    });
    assert.deepEqual(await api.delete('/memory/forget', {category: 'email', value: null}), {status: 'success'});
    assert.deepEqual(requests.map(request => request.url), [origin + '/csrf-token', origin + '/memory/forget']);
    assert.equal(requests[1].headers['X-CSRF-Token'], 'fixture-csrf');
    assert.equal(requests[1].headers['X-API-Key'], 'test-key');
    assert.equal(requests[1].redirect, 'error');
    assert.equal(requests[1].mode, 'same-origin');
    assert.deepEqual(JSON.parse(requests[1].body), {category: 'email', value: null});
});

test('an empty CSRF response stops a write', async t => {
    const requests = [];
    const {api} = await client(t, async url => {
        requests.push(url);
        return reply({csrf_token: ''});
    });
    await assert.rejects(api.delete('/memory/forget', {category: 'email', value: null}), {status: 403});
    assert.deepEqual(requests, [origin + '/csrf-token']);
});

test('cross-origin API addresses are rejected before fetch', async t => {
    const {api} = await client(t, async () => assert.fail('Unexpected fetch'));
    await assert.rejects(api.get('https://outside.example/chats'), {status: 400});
});

test('a write waiting on CSRF cannot be sent with a replacement API key', async t => {
    let finish;
    const requests = [];
    const {api, setApiKey} = await client(t, (url, options) => {
        requests.push({url, ...options});
        return new Promise(resolve => { finish = resolve; });
    });
    const pending = api.post('/memory/remember', {category: 'note', value: 'sample'});
    setApiKey('replacement-key');
    finish(reply({csrf_token: 'old-token'}));
    await assert.rejects(pending, {status: 401});
    assert.equal(requests.length, 1);
    assert.equal(requests[0].headers['X-API-Key'], 'test-key');
});

test('switching keys stops delivery of events already buffered for the old key', async t => {
    const {setApiKey, stream} = await client(t, async () => new Response('{"event":1}\n{"event":2}\n'));
    const events = [];
    await assert.rejects(stream('GET', '/chats/example/run', undefined, event => {
        events.push(event);
        setApiKey('replacement-key');
    }), {status: 401});
    assert.deepEqual(events, [{event: 1}]);
});

test('the chat stream rejects truncated and oversized events', async t => {
    let response = '{"event":';
    const {stream} = await client(t, async () => new Response(response));
    const onEvent = () => assert.fail('Unexpected chat event');
    await assert.rejects(stream('GET', '/chats/example/run', undefined, onEvent), {status: 502});
    response = 'x'.repeat(6 * 1024 * 1024) + '\n';
    await assert.rejects(stream('GET', '/chats/example/run', undefined, onEvent), {status: 502});
});

test('source links allow public web schemes and omit credentials', async () => {
    const {webHref} = await importModule('dom.js');
    assert.equal(webHref('https://example.test/article'), 'https://example.test/article');
    assert.equal(webHref('ftp://example.test/article'), null);
    assert.equal(webHref('https://demo:pass@example.test/article'), null);
});
