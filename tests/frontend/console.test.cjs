const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

test('console clears legacy secrets and authorizes category-only deletion', async () => {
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
            head: {appendChild() {}}, body: {appendChild() {}},
        },
        window: {addEventListener(event, callback) { initialize = callback; }},
        localStorage: {
            removeItem: key => storage.delete(key), getItem: key => storage.get(key),
            setItem: (key, value) => storage.set(key, value),
        },
        setTimeout() {}, confirm: () => true, prompt: () => 'temporary-key',
        fetch: async (url, options) => {
            requests.push({url, ...options});
            return {ok: true, json: async () => ({csrf_token: 'token'})};
        },
    });
    initialize();
    elements.get('memory-category').value = 'email';
    await elements.get('action-forgetValue').click();
    assert.deepEqual(requests.map(r => r.url), ['/csrf-token', '/memory/forget']);
    assert.equal(requests[1].headers['X-CSRF-Token'], 'token');
    assert.equal(requests[1].headers['X-API-Key'], 'temporary-key');
    assert.deepEqual(JSON.parse(requests[1].body), {category: 'email', value: null});
    assert.equal(storage.size, 0);
});
