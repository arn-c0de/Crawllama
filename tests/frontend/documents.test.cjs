// documents.js: a file reaches the index whole and in order, or not at all.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));
const origin = 'http://localhost:8000';
const reply = (data, status = 200) => Response.json(data, {status});
const file = (name, text) => {
    const bytes = new TextEncoder().encode(text);
    return {name, size: bytes.length, arrayBuffer: async () => bytes.buffer};
};

/** addDocument with *answer(body, count)* as the server's reply to each request about documents. */
async function uploader(t, answer) {
    const before = globalThis.window;
    globalThis.window = {location: new URL('/', origin)};
    t.after(() => {
        if (before === undefined) delete globalThis.window;
        else globalThis.window = before;
    });
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (url.endsWith('/csrf-token')) return reply({csrf_token: 'token'});
        const body = JSON.parse(options.body);
        requests.push([options.method, body]);
        return answer(body, requests.length, options.method);
    });
    const {setApiKey} = await load('api.js');
    setApiKey('test-key');
    return {...await load('documents.js'), requests};
}

test('a long file is sent part by part under the upload the server opened', async t => {
    const {addDocument, requests} = await uploader(t, () => reply({upload: 'upload-1'}));
    const text = `${'Absatz mit Umlauten: äöü 😀\n\n'.repeat(3000)}Ende`;
    const progress = [];
    await addDocument(file(`${'n'.repeat(300)}.txt`, text), share => progress.push(share));
    const bodies = requests.map(([, body]) => body);
    assert.ok(bodies.length > 2);
    assert.equal(bodies.map(body => body.text).join(''), text);
    assert.deepEqual(bodies.map(body => [body.part, body.parts, body.upload]),
        bodies.map((_, index) => [index, bodies.length, index ? 'upload-1' : null]));
    assert.deepEqual(progress, bodies.map((_, index) => index / bodies.length));
    assert.deepEqual([...new Set(bodies.map(body => body.name))], ['n'.repeat(200)]);
    assert.deepEqual([...new Set(requests.map(([method]) => method))], ['POST']);
});

test('an upload that fails half way is withdrawn, so that the earlier version of the document stays', async t => {
    const {addDocument, requests} = await uploader(t, (body, count, method) => method === 'DELETE' ? reply({})
        : body.part < 1 ? reply({upload: 'upload-7'}) : reply({detail: 'The document index is full. Delete documents first.'}, 507));
    await assert.rejects(addDocument(file('notes.txt', 'x'.repeat(70_000))), {status: 507});
    assert.deepEqual(requests.map(([method, body]) => [method, body.part, body.upload]),
        [['POST', 0, null], ['POST', 1, 'upload-7'], ['DELETE', undefined, 'upload-7']]);
    assert.equal(requests.at(-1)[1].name, 'notes.txt');
});

test('a file the server refuses at once leaves nothing to withdraw, and an empty one is not sent', async t => {
    const {addDocument, requests} = await uploader(t, () => reply({detail: 'Only administrators can add documents'}, 403));
    await assert.rejects(addDocument(file('notes.txt', 'text')), {status: 403});
    assert.deepEqual(requests.map(([method]) => method), ['POST']);
    requests.length = 0;
    const {t: translate} = await load('i18n.js');
    await assert.rejects(addDocument(file('empty.txt', ' \n\t ')), {message: translate('The file is empty')});
    await assert.rejects(addDocument(file('scan.bin', '%PDF-1.7 text')), Error);
    assert.deepEqual(requests, []);
});

test('a rate limit is waited out instead of failing the upload', async t => {
    t.mock.timers.enable({apis: ['setTimeout']});
    const {addDocument, requests} = await uploader(t, (body, count) => count === 2 ? reply({detail: 'Slow down'}, 429) : reply({upload: 'upload-1'}));
    let done = false;
    const upload = addDocument(file('notes.txt', 'x'.repeat(70_000))).then(() => { done = true; });
    for (let turn = 0; turn < 50 && requests.length < 2; turn += 1) await new Promise(resolve => setImmediate(resolve));
    await new Promise(resolve => setImmediate(resolve));
    // The refused part is not sent again before the pause is over.
    assert.deepEqual([requests.length, done], [2, false]);
    t.mock.timers.tick(5000);
    await upload;
    assert.deepEqual(requests.map(([, body]) => body.part), [0, 1, 1, 2]);
    assert.equal(requests.map(([, body]) => body.text).filter((_, index) => index !== 1).join(''), 'x'.repeat(70_000));
});
