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
    for (const file of fs.readdirSync(scripts, {recursive: true}).filter(name => name.endsWith('.js') && name !== 'i18n.js')) {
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

const {all, fakeDocument} = require('./fake-dom.cjs');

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
    assert.equal(decodeText(new TextEncoder().encode('PK 2026')), 'PK 2026');
    assert.equal(decodeText(bytes([0x47, 0x72, 0xfc, 0xdf, 0x65])), 'Grüße');
    for (const binary of [[0x25, 0x50, 0x44, 0x46, 0x2d], [0x50, 0x4b, 3, 4], [0x50, 0x4b, 5, 6], [65, 0, 66], [32, 10]]) {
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

test('an answer is shown without the lists the agent appends to it', async t => {
    fakeDocument(t);
    const {answerText, hosts, limitsText, lookupLimits} = await load('answers.js');
    const sources = [
        {number: 1, url: 'https://a.example/', title: 'Alpha'}, {number: 2, url: 'https://www.b.example/', title: 'Beta'},
        {number: 3, url: 'https://c.example/', title: 'Gamma'}, {number: 4, url: 'https://a.example/more', title: 'Alpha again'},
    ];
    const body = 'Answer [2].\n\n═══ Source Reference ═══\n[2] https://www.b.example/\n\n⚠️ Check the facts.';
    const content = `${body}\n\n═══ Usage Stats ═══\n• Queries this hour: 3/50\n• Email: 9`;
    assert.equal(answerText({content, sources}), 'Answer [2].\n\n⚠️ Check the facts.');
    // Without sources of its own the list is all there is to see.
    assert.equal(answerText({content}), body);
    assert.equal(answerText({content: 'No relevant documents found.'}), 'No relevant documents found.');
    assert.equal(hosts({content, sources}), 'b.example, a.example +1');

    assert.equal(limitsText(body), undefined);
    const facts = lookupLimits(limitsText(content));
    assert.deepEqual(all([facts], 'DT').map(node => node.textContent), ['Lookups in the last hour', 'Email lookups left']);
    assert.deepEqual(all([facts], 'DD').map(node => node.textContent), ['3/50', '9']);
});

test('steps and errors of an answer are named, unknown ones in general terms', async () => {
    const {errorText, stepLabel} = await load('answers.js');
    assert.equal(stepLabel({step: 'tool', name: 'web_search'}), 'Searching the web');
    assert.equal(stepLabel({step: 'tool', name: 'my.custom_tool'}), 'Using my custom tool');
    assert.equal(stepLabel({step: 'waiting'}), 'Loading the model and reading the question');
    assert.equal(stepLabel({step: 'waiting'}, true), 'The model is reading');
    assert.equal(stepLabel({step: 'llm', seconds: 2}), 'Model step done (2 s)');
    assert.equal(errorText('cancelled'), 'Stopped.');
    assert.equal(errorText('no_such_code'), errorText('failed'));
});

test('the llama shows the state of a running answer and the symbol of its tool', async () => {
    const {runMood} = await load('llama.js');
    const {ICONS} = await load('icons.js');
    const mood = (steps, more = {}) => runMood({steps, lost: false, stopping: false, writing: false, ...more});
    const search = {step: 'tool', name: 'web_search'};
    assert.deepEqual(mood([]), ['wait', '']);
    assert.deepEqual(mood([{step: 'started'}]), ['start', '']);
    assert.deepEqual(mood([search]), ['tool', 'search']);
    assert.deepEqual(mood([{step: 'tool', name: 'my.custom_tool'}]), ['tool', 'plugin']);
    assert.deepEqual(mood([search, {step: 'llm', seconds: 1}]), ['think', '']);
    assert.deepEqual(mood([{step: 'escalated'}]), ['deep', '']);
    assert.deepEqual(mood([search], {writing: true}), ['write', '']);
    assert.deepEqual(mood([search], {writing: true, stopping: true}), ['stop', '']);
    assert.deepEqual(mood([search], {stopping: true, lost: true}), ['lost', '']);
    for (const name of ['web_search', 'wiki_lookup', 'rag_search', 'read_page', 'osint.email', 'osint.company']) {
        assert.ok(ICONS[mood([{step: 'tool', name}])[1]], name);
    }
});

test('the llama turns its face towards a point, but only so far', async () => {
    const {gaze} = await load('llama.js');
    const box = {left: 100, top: 100, width: 200, height: 200};
    assert.deepEqual(gaze(box, 200, 188), [0, 0]);
    assert.deepEqual(gaze(box, 400, 88), [3.5, -1.2]);
    assert.deepEqual(gaze(box, -9000, 9000), [-7, 5]);
});

test('suggestions of a new chat put the most used tools first', async () => {
    const {suggestedTools} = await load('welcome.js');
    assert.deepEqual(suggestedTools({}, 3), ['domain', 'email', 'site']);
    assert.deepEqual(suggestedTools({ip: 2, site: 5, gone: 9}, 3), ['site', 'ip', 'domain']);
});

test('every finished step has an icon', async () => {
    const {stepSymbol} = await load('llama.js');
    const {ICONS} = await load('icons.js');
    for (const step of [{step: 'started'}, {step: 'thinking'}, {step: 'llm'}, {step: 'escalated'}, {step: 'new'}, {step: 'tool', name: 'x'}, {step: 'tool', name: 'osint.ip'}]) {
        assert.ok(ICONS[stepSymbol(step)], JSON.stringify(step));
    }
});

test('the details of an answer list only what is known', async t => {
    fakeDocument(t);
    const {report} = await load('answers.js');
    const facts = report({
        complexity: 'mid', agent: 'search', model: '', confidence: 0.824, elapsed: 3.26, cached: true, attempts: 1, steps: 0,
        reasoning: [], search_queries: ['a', 'b'], escalations: [{from_agent: 'low', to_agent: 'high', reason: 'unsure'}],
    });
    assert.deepEqual(all([facts], 'DT').map(node => node.textContent),
        ['Complexity', 'Agent', 'Confidence', 'Duration', 'Attempts', 'Searched for', 'Escalation']);
    assert.deepEqual(all([facts], 'DD').map(node => node.textContent),
        ['Medium', 'search', '82 %', '3.3 s (from cache)', '1', 'a · b', 'low → high: unsure']);
});

test('the command palette offers actions, research tools and chats that match', async () => {
    const {paletteEntries} = await load('palette.js');
    const chats = Array.from({length: 8}, (_, index) => ({id: String(index), title: index ? `Domain notes ${index}` : ''}));
    const {app, calls} = fakeApp({is_admin: true, can_write: true});
    app.chats = chats;
    const labels = found => Object.fromEntries(Object.entries(found).map(([group, entries]) => [group, entries.map(entry => entry.label)]));

    const everything = paletteEntries(app, '');
    assert.equal(everything.chats.length, 5);
    assert.equal(everything.chats[0].label, 'New chat');
    const found = paletteEntries(app, 'DOMAIN');
    assert.deepEqual(labels(found), {actions: [], tools: ['Domain'], chats: chats.slice(1).map(chat => chat.title)});
    found.tools[0].run();
    paletteEntries(app, 'settings').actions[0].run();
    assert.deepEqual(calls.map(([name, argument]) => [name, argument?.id]), [['useTool', 'domain'], ['settings', undefined]]);

    const reader = fakeApp({is_admin: false, can_write: false}).app;
    reader.chats = [];
    assert.deepEqual(paletteEntries(reader, 'domain').tools, []);
});

test('the model list folds providers without a key and filters by every word', async t => {
    fakeDocument(t);
    const {modelPicker} = await load('dialogs/models.js');
    const provider = (name, ready, suggestions) => ({name, ready, suggestions, default_model: 'x', api_key_env: `${name.toUpperCase()}_API_KEY`});
    const picked = [];
    const picker = modelPicker({
        provider: 'ollama', model: 'qwen3', installed: ['qwen3:latest', 'gemma3:4b'], error: '',
        providers: [provider('ollama', true, []), provider('openai', true, ['gpt-a']), provider('groq', false, ['gemma-g'])],
    }, (...choice) => picked.push(choice));
    const [local, cloud, locked] = all(picker, 'SECTION');
    const body = section => section.childNodes[1];
    assert.deepEqual([local, cloud, locked].map(section => body(section).hidden), [false, false, true]);
    assert.match(locked.textContent, /GROQ_API_KEY/);
    const fold = all(locked, 'BUTTON')[0];
    fold.click();
    assert.equal(body(locked).hidden, false);
    fold.click();

    const [search] = all(picker, 'INPUT');
    const type = text => { search.value = text; search.fire('input'); };
    type('GEMMA');
    assert.deepEqual([local, cloud, locked].map(section => section.hidden), [false, true, false]);
    assert.equal(body(locked).hidden, false);
    search.fire('keydown', {key: 'Enter'});
    assert.deepEqual(picked, [['gemma3:4b', 'ollama', false]]);
    type('groq gemma');
    search.fire('keydown', {key: 'Enter'});
    assert.equal(picked.length, 1, 'a model without a key cannot be chosen');
    type('nope');
    assert.equal(picker.childNodes.at(-1).hidden, false);
    type('');
    assert.deepEqual([local, cloud, locked].map(section => body(section).hidden), [false, false, true]);
    assert.equal(picker.childNodes.at(-1).hidden, true);
});

test('models are labelled by what they are good for, and the labels can be searched', async t => {
    fakeDocument(t);
    const {modelLabels} = await load('model-labels.js');
    const {modelPicker} = await load('dialogs/models.js');
    for (const [name, ids] of Object.entries({
        'wizardlm-uncensored:13b': 'osint', 'dolphin-phi:2.7b': 'osint fast', 'hf.co/x/Qwen3.5-9B-Uncensored-Heretic-GGUF:Q4_K_M': 'osint reasoning',
        'qwen2.5-coder:7b': 'code', 'starcoder:15b': 'code', 'qwen3-coder:30b': 'code', 'qwen2.5vl:7b': 'vision',
        'qwen3:4b': 'reasoning fast', 'qwen3:30b': 'reasoning', 'llama3.1:8b': 'allround', 'llama-3.1-8b-instant': 'fast',
        'openai/gpt-oss-20b': 'reasoning', 'gpt-4o': 'allround', 'gpt-4o-mini': 'fast', 'gemini-pro': 'allround', 'claude-haiku-4-5': 'fast',
    })) assert.equal(modelLabels(name).map(label => label.id).join(' '), ids, name);

    const installed = ['llama3.1:8b', 'wizardlm-uncensored:13b'];
    const picked = [];
    const picker = modelPicker({
        provider: 'ollama', model: 'llama3.1:8b', installed, error: '', providers: [{name: 'ollama', ready: true, suggestions: []}],
    }, name => picked.push(name));
    const [search] = all(picker, 'INPUT');
    search.value = 'osint';
    search.fire('input');
    search.fire('keydown', {key: 'Enter'});
    assert.deepEqual(picked, ['wizardlm-uncensored:13b']);

    // Clicking a label shows only its models, a second click all of them.
    search.value = '';
    search.fire('input');
    const shown = () => all(picker, 'BUTTON').filter(node => node.className === 'menu-item' && !node.hidden).length;
    const filter = all(picker, 'BUTTON').find(node => node.className === 'model-label osint');
    filter.click();
    assert.deepEqual([shown(), filter.getAttribute('aria-pressed')], [1, 'true']);
    filter.click();
    assert.deepEqual([shown(), filter.getAttribute('aria-pressed')], [2, 'false']);

    const ids = (...model) => modelLabels(...model).map(label => label.id).join(' ');
    assert.equal(ids('mine', {size: 5e9, capabilities: ['thinking', 'vision']}, 10), 'reasoning vision');
    assert.equal(ids('wizardlm-uncensored:13b', {size: 7.4e9}, 10), 'osint slow');
    assert.equal(ids('llama3.1:8b', {size: 4.9e9}, 10), 'allround');
    assert.equal(ids('llama3.1:70b', {size: 40e9}, null), 'allround', 'unknown graphics memory');
});

test('the message box is redrawn without a tool field', () => {
    // Without a tool both ids are undefined: the missing field must not be read.
    const source = fs.readFileSync(path.join(scripts, 'chat/composer.js'), 'utf8');
    const [, expression] = /const fieldValue = (.+);/.exec(source);
    const value = new Function('sameChat', 'oldField', 'tool', `return ${expression}`);
    assert.equal(value(true, null, null), '');
    assert.equal(value(true, null, {id: 'site'}), '');
    assert.equal(value(true, {dataset: {tool: 'site'}, value: 'example.com'}, {id: 'site'}), 'example.com');
    assert.equal(value(true, {dataset: {tool: 'site'}, value: 'example.com'}, {id: 'domain'}), '');
});

test('a kept chat is shown again only while it is up to date', async () => {
    const {app} = await load('chat/state.js');
    const {keepChat, keptChat} = await load('chat/kept-chats.js');
    const open = (id, messages = []) => {
        app.chat = {id, title: 'old', pinned: false, updated: '1', messages};
        app.chats.push({id, title: 'new', pinned: true, updated: '1', running: false});
        keepChat();
        return app.chat;
    };
    const chat = open('a');
    assert.equal(keptChat('a'), chat);
    assert.deepEqual([chat.title, chat.pinned], ['new', true]);

    app.chats[0].updated = '2';
    assert.equal(keptChat('a'), null, 'changed elsewhere');
    Object.assign(app.chats[0], {updated: '1', running: true});
    assert.equal(keptChat('a'), null, 'being answered elsewhere');
    app.chats[0].running = false;
    app.runs.set('a', {});
    assert.equal(keptChat('a'), null, 'being answered here');
    app.runs.clear();
    app.chats = [];
    assert.equal(keptChat('a'), null, 'deleted');

    open('pending', [{pending: true}]);
    assert.equal(keptChat('pending'), null);
    for (let n = 0; n < 12; n += 1) open(`n${n}`);
    assert.equal(app.opened.size, 10);
    assert.equal(keptChat('n1'), null);
    assert.ok(keptChat('n2'));
});

test('the settings show their tabs before the server answers', async t => {
    const {created} = fakeDocument(t);
    const {settings} = await load('dialogs/settings.js');
    const proto = Object.getPrototypeOf(document.body);
    const before = [globalThis.fetch, globalThis.window];
    t.after(() => {
        [globalThis.fetch, globalThis.window] = before;
        delete proto.showModal;
        delete proto.querySelector;
    });
    proto.showModal = () => {};
    proto.querySelector = () => null;
    globalThis.window = {location: new URL('http://localhost:8000/')};
    globalThis.fetch = () => new Promise(() => {}); // never answers
    settings({state: {is_admin: true}, theme: () => 'system', reading: () => 'normal', tips: () => true});
    const nav = created.find(node => node.tagName === 'NAV');
    assert.deepEqual(nav.childNodes.map(node => [node.textContent, node.attributes['aria-current']]),
        [['Appearance', 'page'], ['Data', undefined], ['About', undefined]]);
});
