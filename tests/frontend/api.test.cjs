// api.js: what the page tells the user when a request fails, and that writes
// carry a fresh CSRF token to this origin only.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));
const origin = 'http://localhost:8000';
const reply = (data, status = 200) => Response.json(data, {status});

/** The client with *fetch* in place of the network; requests are recorded as [method, path, headers]. */
async function client(t, fetch, language = 'en') {
    const before = [globalThis.window, globalThis.document];
    globalThis.window = {location: new URL('/app', origin)};
    globalThis.document = {documentElement: {}};
    const {setLanguage} = await load('i18n.js');
    setLanguage(language);
    t.after(() => {
        setLanguage('en');
        [globalThis.window, globalThis.document] = before;
        for (const name of ['window', 'document']) if (globalThis[name] === undefined) delete globalThis[name];
    });
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const request = {method: options.method, path: url.replace(origin, ''), headers: options.headers, body: options.body};
        requests.push(request);
        return fetch(request, requests.length);
    });
    const module = await load('api.js');
    module.setApiKey('test-key');
    return {...module, requests};
}
const sent = requests => requests.map(request => `${request.method} ${request.path}`);
const failure = async promise => {
    const error = await promise.then(() => assert.fail('The request succeeded'), error => error);
    return [error.constructor.name, error.status, error.message];
};

test('a failed request is explained with the server\'s reason, or its status when there is none', async t => {
    let response;
    const {api} = await client(t, () => response());
    const cases = [
        [() => reply({detail: 'Chat not found'}, 404), 404, 'Chat not found'],
        [() => reply({detail: [{loc: ['body', 'text'], msg: 'Value error, The message is too long'}]}, 422), 422, 'The message is too long'],
        [() => reply({detail: 'Slow down'}, 429), 429, 'Too many requests. Wait a moment and try again.'],
        [() => new Response('<html><h1>Bad Gateway</h1></html>', {status: 502}), 502, 'Request failed (HTTP 502)'],
        [() => new Response('', {status: 500}), 500, 'Request failed (HTTP 500)'],
        [() => reply({detail: {code: 7}}, 500), 500, 'Request failed (HTTP 500)'],
        [() => reply({detail: []}, 422), 422, 'Request failed (HTTP 422)'],
        [() => reply(null, 503), 503, 'Request failed (HTTP 503)'],
    ];
    for (const [make, status, message] of cases) {
        response = make;
        assert.deepEqual(await failure(api.get('/chats')), ['ApiError', status, message]);
    }
});

test('server reasons are shown in the language of the page', async t => {
    const {api} = await client(t, () => reply({detail: 'Chat not found'}, 404), 'de');
    assert.deepEqual(await failure(api.get('/chats/1')), ['ApiError', 404, 'Chat nicht gefunden']);
});

test('an unreachable server is reported as such and a write is not attempted without its token', async t => {
    const {api, requests} = await client(t, () => { throw new TypeError('fetch failed'); });
    assert.deepEqual(await failure(api.get('/chats')), ['ApiError', 0, 'The server cannot be reached']);
    assert.deepEqual(await failure(api.post('/chats', {title: 'a'})), ['ApiError', 0, 'The server cannot be reached']);
    assert.deepEqual(sent(requests), ['GET /chats', 'POST /csrf-token']);
});

test('reading needs no CSRF token and writes share one', async t => {
    const {api, requests} = await client(t, request => reply(request.path === '/csrf-token' ? {csrf_token: 'token-1'} : {ok: true}));
    assert.deepEqual(await api.get('/chats'), {ok: true});
    await api.post('/chats', {title: 'a'});
    await api.put('/settings', {});
    await api.patch('/chats/1', {});
    await api.delete('/chats/1');
    assert.deepEqual(sent(requests), ['GET /chats', 'POST /csrf-token', 'POST /chats', 'PUT /settings', 'PATCH /chats/1', 'DELETE /chats/1']);
    assert.deepEqual(requests.map(request => request.headers['X-CSRF-Token']), [undefined, undefined, 'token-1', 'token-1', 'token-1', 'token-1']);
    // A body is announced as JSON, and only then.
    assert.deepEqual(requests.map(request => [request.headers['Content-Type'], request.body]),
        [[undefined, undefined], [undefined, undefined], ['application/json', '{"title":"a"}'], ['application/json', '{}'], ['application/json', '{}'], [undefined, undefined]]);
    await api.get('/chats');
    assert.equal('X-CSRF-Token' in requests.at(-1).headers, false);
});

test('an expired CSRF token is replaced and the write repeated once', async t => {
    let token = 0;
    let accepted = 'token-2';
    const {api, requests} = await client(t, request => {
        if (request.path === '/csrf-token') return reply({csrf_token: `token-${token += 1}`});
        return request.headers['X-CSRF-Token'] === accepted ? reply({saved: true}) : reply({detail: 'Invalid or expired CSRF token'}, 403);
    });
    assert.deepEqual(await api.post('/memory/remember', {value: 'x'}), {saved: true});
    assert.deepEqual(sent(requests), ['POST /csrf-token', 'POST /memory/remember', 'POST /csrf-token', 'POST /memory/remember']);
    assert.deepEqual(requests.filter(request => request.path === '/memory/remember').map(request => [request.headers['X-CSRF-Token'], request.body]),
        [['token-1', '{"value":"x"}'], ['token-2', '{"value":"x"}']]);

    // A server that keeps refusing is asked twice, not forever.
    accepted = 'never';
    requests.length = 0;
    assert.deepEqual(await failure(api.post('/memory/remember', {value: 'y'})), ['ApiError', 403, 'Invalid or expired CSRF token']);
    assert.deepEqual(sent(requests), ['POST /memory/remember', 'POST /csrf-token', 'POST /memory/remember']);
});

test('a refusal for another reason is not repeated', async t => {
    const {api, requests} = await client(t, request => request.path === '/csrf-token'
        ? reply({csrf_token: 'token'}) : reply({detail: 'Only administrators can add documents'}, 403));
    assert.deepEqual(await failure(api.post('/documents', {})), ['ApiError', 403, 'Only administrators can add documents']);
    assert.deepEqual(await failure(api.get('/documents')), ['ApiError', 403, 'Only administrators can add documents']);
    assert.deepEqual(sent(requests), ['POST /csrf-token', 'POST /documents', 'GET /documents']);
});

test('a refused CSRF request stops the write and is explained', async t => {
    let response = () => reply({detail: 'Agent not available'}, 503);
    const {api, requests} = await client(t, () => response());
    assert.deepEqual(await failure(api.post('/chats', {})), ['ApiError', 503, 'Agent not available']);
    response = () => new Response('not json');
    assert.deepEqual(await failure(api.post('/chats', {})), ['ApiError', 403, 'The server did not authorize this change']);
    response = () => reply({csrf_token: 42});
    assert.deepEqual(await failure(api.post('/chats', {})), ['ApiError', 403, 'The server did not authorize this change']);
    assert.deepEqual(sent(requests), ['POST /csrf-token', 'POST /csrf-token', 'POST /csrf-token']);
});

test('a new API key is sent with a token of its own, and no key means no key header', async t => {
    let token = 0;
    const {api, requests, setApiKey, hasApiKey} = await client(t, request => reply(request.path === '/csrf-token' ? {csrf_token: `token-${token += 1}`} : {}));
    await api.post('/chats', {});
    setApiKey('second-key');
    await api.post('/chats', {});
    assert.deepEqual(requests.map(request => [request.path, request.headers['X-API-Key'], request.headers['X-CSRF-Token']]), [
        ['/csrf-token', 'test-key', undefined], ['/chats', 'test-key', 'token-1'],
        ['/csrf-token', 'second-key', undefined], ['/chats', 'second-key', 'token-2'],
    ]);
    assert.equal(hasApiKey(), true);
    setApiKey('');
    assert.equal(hasApiKey(), false);
    await api.get('/state');
    assert.equal('X-API-Key' in requests.at(-1).headers, false);
});

test('the key is only ever sent to the page\'s own origin', async t => {
    const {api, requests} = await client(t, () => reply({csrf_token: 'token'}));
    const outside = [
        'https://localhost:8000/chats', 'http://localhost:8001/chats', 'http://localhost.evil.example:8000/chats', '//evil.example/chats',
        '\\\\evil.example/chats', '/\\evil.example/chats', 'http://localhost:8000@evil.example/chats', 'http://user:secret@localhost:8000/chats',
        'http://user@localhost:8000/chats', 'javascript:alert(1)', 'data:application/json,{}', 'file:///etc/passwd',
    ];
    for (const url of outside) {
        assert.deepEqual((await failure(api.get(url))).slice(0, 2), ['ApiError', 400], url);
        assert.deepEqual((await failure(api.post(url, {}))).slice(0, 2), ['ApiError', 400], url);
    }
    // Only the CSRF token for the first write was fetched, from this origin.
    assert.deepEqual(sent(requests), ['POST /csrf-token']);
    requests.length = 0;
    await api.get('chats?limit=5');
    await api.get(`${origin}/chats/../state`);
    assert.deepEqual(sent(requests), ['GET /chats?limit=5', 'GET /state']);
});

function chunks(parts, error) {
    const queue = [...parts];
    return new Response(new ReadableStream({
        pull(controller) {
            if (queue.length) controller.enqueue(queue.shift());
            else if (error) controller.error(error);
            else controller.close();
        },
    }));
}

test('chat events arrive whole however the network cuts the stream', async t => {
    const bytes = new TextEncoder().encode('{"text":"Grüße 😀"}\n\n  \n{"n":2}\r\n{"n":3}\n');
    let parts;
    const {stream} = await client(t, () => chunks(parts));
    for (const size of [1, 2, 3, 5, 7, bytes.length]) {
        parts = Array.from({length: Math.ceil(bytes.length / size)}, (_, index) => bytes.slice(index * size, (index + 1) * size));
        const events = [];
        await stream('GET', '/chats/1/run', undefined, event => events.push(event));
        assert.deepEqual(events, [{text: 'Grüße 😀'}, {n: 2}, {n: 3}], `chunks of ${size}`);
    }
});

test('a stream that breaks off delivers what came before and says the connection was lost', async t => {
    const encoder = new TextEncoder();
    const {stream} = await client(t, () => chunks([encoder.encode('{"n":1}\n{"n":'), encoder.encode('2}\n{"n":3')], new Error('reset')));
    const events = [];
    assert.deepEqual(await failure(stream('GET', '/chats/1/run', undefined, event => events.push(event))),
        ['ApiError', 0, 'The connection to the server was lost']);
    assert.deepEqual(events, [{n: 1}, {n: 2}]);
});

test('a stream that is refused reports the reason and starting one needs a CSRF token', async t => {
    const {stream, requests} = await client(t, request => request.path === '/csrf-token'
        ? reply({csrf_token: 'token'}) : reply({detail: 'This chat is still being answered'}, 409));
    const onEvent = () => assert.fail('Unexpected chat event');
    assert.deepEqual(await failure(stream('POST', '/chats/1/messages', {text: 'q'}, onEvent)), ['ApiError', 409, 'This chat is still being answered']);
    assert.deepEqual(sent(requests), ['POST /csrf-token', 'POST /chats/1/messages']);
    assert.equal(requests[1].headers['X-CSRF-Token'], 'token');
});

test('a handler that fails ends the stream and frees the connection', async t => {
    let cancelled = false;
    const body = new ReadableStream({
        start(controller) { controller.enqueue(new TextEncoder().encode('{"n":1}\n{"n":2}\n')); },
        cancel() { cancelled = true; },
    });
    const {stream} = await client(t, () => new Response(body));
    const events = [];
    await assert.rejects(stream('GET', '/chats/1/run', undefined, event => {
        events.push(event);
        throw new RangeError('handler');
    }), RangeError);
    assert.deepEqual(events, [{n: 1}]);
    assert.equal(cancelled, true);
    assert.equal(body.locked, false);
});
