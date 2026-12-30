const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

function mountConsole(reply, token = 'token', confirmed = true) {
    const notices = [];
    const directory = path.join(__dirname, '../../static');
    const html = fs.readFileSync(path.join(directory, 'index.html'), 'utf8');
    assert.match(html, /<script src="\/static\/console.js" defer>/);
    assert.doesNotMatch(html, /onclick=/);

    const legacy = ['api_key', 'input_query', 'input_osint', 'input_memory'];
    const storage = new Map(legacy.map(key => ['crawllama_' + key, 'private']));
    const elements = new Map([...html.matchAll(/ id="([^"]+)"/g)].map(([, id]) =>
        [id, {style: {}, value: '', addEventListener(event, callback) { this[event] = callback; }}]));
    const requests = [];
    let initialize;
    vm.runInNewContext(fs.readFileSync(path.join(directory, 'console.js'), 'utf8'), {
        document: {
            getElementById: id => elements.get(id),
            createElement: () => ({style: {}}),
            documentElement: {setAttribute() {}},
            head: {appendChild() {}}, body: {appendChild(node) { notices.push(node.textContent); }},
        },
        window: {addEventListener(event, callback) { initialize = callback; }},
        localStorage: {
            removeItem: key => storage.delete(key), getItem: key => storage.get(key),
            setItem: (key, value) => storage.set(key, value),
        },
        setTimeout() {}, confirm: () => confirmed, prompt: () => 'temporary-key',
        fetch: async (url, options) => {
            requests.push({url, ...options});
            if (url === '/csrf-token') return {ok: true, json: async () => ({csrf_token: token})};
            return reply;
        },
    });
    initialize();
    elements.get('memory-category').value = 'email';
    return {elements, requests, storage, notices};
}

test('console clears legacy secrets and authorizes category-only deletion', async () => {
    const {elements, requests, storage, notices} = mountConsole({ok: true, json: async () => ({status: 'success'})});
    await elements.get('action-forgetValue').click();
    assert.deepEqual(notices, ['Memory deleted']);
    assert.deepEqual(requests.map(r => r.url), ['/csrf-token', '/memory/forget']);
    assert.equal(requests[1].headers['X-CSRF-Token'], 'token');
    assert.equal(requests[1].headers['X-API-Key'], 'temporary-key');
    assert.deepEqual(JSON.parse(requests[1].body), {category: 'email', value: null});
    assert.equal(storage.size, 0);
});

for (const [action, success, failure] of [
    ['rememberValue', 'Memory saved', 'Failed to save'],
    ['forgetValue', 'Memory deleted', 'Delete failed'],
]) {
    for (const [label, reply, expected] of [
        ['confirmed', {ok: true, json: async () => ({status: 'success'})}, success],
        ['declined', {ok: true, json: async () => ({status: 'failed', message: 'Not changed'})}, failure],
        ['missing status', {ok: true, json: async () => ({})}, failure],
        ['http error', {ok: false, status: 401}, failure],
        ['invalid json', {ok: true, json: async () => JSON.parse('invalid')}, failure],
    ]) {
        test(`${action} reports ${label}`, async () => {
            const {elements, notices} = mountConsole(reply);
            elements.get('memory-value').value = 'entry';
            await elements.get('action-' + action).click();
            assert.deepEqual(notices, [expected]);
            if (label === 'declined') {
                assert.equal(elements.get('memory-response').textContent, 'Error: Not changed');
            }
        });
    }
}

test('an empty CSRF response stops the request before a write', async () => {
    const {elements, requests, notices} = mountConsole(null, '');
    elements.get('memory-value').value = 'entry';
    await elements.get('action-rememberValue').click();
    assert.deepEqual(requests.map(r => r.url), ['/csrf-token']);
    assert.deepEqual(notices, ['Failed to save']);
});

test('cancelling category deletion sends no request', async () => {
    const {elements, requests, notices} = mountConsole(null, 'token', false);
    await elements.get('action-forgetValue').click();
    assert.deepEqual(requests, []);
    assert.deepEqual(notices, []);
});
