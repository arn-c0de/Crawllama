// dom.js: the only place where the page creates elements, copies and downloads.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const {fakeDocument, tree} = require('./fake-dom.cjs');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));

async function dom(t) {
    const fake = fakeDocument(t);
    const {setLanguage} = await load('i18n.js');
    setLanguage('en');
    const toasts = document.createElement('div');
    document.getElementById = id => id === 'toasts' ? toasts : null;
    return {...await load('dom.js'), ...await load('overlays.js'), ...fake, toasts};
}

test('only complete http(s) addresses without credentials can be opened', async () => {
    const {webHref} = await load('dom.js');
    const opened = {
        'https://example.com': 'https://example.com/', 'HTTP://Example.COM/Path': 'http://example.com/Path',
        ' https://example.com/a b ': 'https://example.com/a%20b', 'https://example.com/"><script>': 'https://example.com/%22%3E%3Cscript%3E',
        'https://example.com\\@evil.example': 'https://example.com/@evil.example', 'https://@example.com/': 'https://example.com/',
    };
    for (const [value, href] of Object.entries(opened)) assert.equal(webHref(value), href, value);
    const refused = [
        'javascript:alert(1)', ' javascript:alert(1)', 'JAVASCRIPT:alert(1)', 'java\tscript:alert(1)', 'java\nscript:alert(1)', '\u0000javascript:alert(1)',
        'data:text/html,x', 'vbscript:x', 'file:///etc/passwd', 'blob:https://example.com/1', 'ftp://example.com/', 'mailto:a@example.com',
        'https://user:secret@example.com/', 'https://user@example.com/', 'https://:secret@example.com/', 'http://example.com:80@evil.example/',
        '//example.com/', '/path', 'example.com', 'https://', 'https://exa mple.com/', 'https://example.com:99999/', '', null, undefined, 42, {},
    ];
    for (const value of refused) assert.equal(webHref(value), null, String(value));
});

test('h() adds children as text and handlers as listeners, never as attributes', async t => {
    const {h} = await dom(t);
    const hostile = '<img src=x onerror=alert(1)>';
    const node = h('p', {title: hostile, class: 'a b', hidden: true, id: null, lang: undefined, dir: false, onclick: () => {}},
        hostile, 7, 0, null, undefined, false, ['nested', [h('b', {}, 'bold')]]);
    assert.deepEqual(tree(node), ['p', {title: hostile, hidden: '', class: 'a b'}, hostile, '7', '0', 'nested', ['b', 'bold']]);
    assert.deepEqual(Object.keys(node.listeners), ['click']);
    const input = h('input', {value: hostile, checked: 1, disabled: 0});
    assert.deepEqual([input.value, input.checked, input.disabled, input.attributes], [hostile, true, false, {}]);
});

test('copying falls back when the clipboard is not available and says when nothing was copied', async t => {
    const {copyText, toasts, created} = await dom(t);
    const navigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    const clipboard = [];
    let allowed = true;
    Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {clipboard: {async writeText(text) {
        if (!allowed) throw new Error('NotAllowedError');
        clipboard.push(text);
    }}}});
    t.after(() => Object.defineProperty(globalThis, 'navigator', navigator));
    t.mock.timers.enable({apis: ['setTimeout']});
    const text = 'line 1\n<b>line 2</b>';

    await copyText(text);
    assert.deepEqual(clipboard, [text]);
    assert.deepEqual(toasts.childNodes.map(tree), [['div', {class: 'toast'}, 'Copied']]);

    // Without HTTPS the text is selected in a hidden field and copied from there.
    allowed = false;
    let works = true;
    const commands = [];
    document.execCommand = command => { commands.push(command); return works; };
    await copyText(text);
    const area = created.findLast(node => node.tagName === 'TEXTAREA');
    assert.deepEqual([area.value, area.removed, commands], [text, true, ['copy']]);
    assert.equal(toasts.childNodes.at(-1).textContent, 'Copied');

    works = false;
    await copyText(text);
    assert.deepEqual(tree(toasts.childNodes.at(-1)), ['div', {class: 'toast error'}, 'Copying failed']);
    assert.equal(toasts.childNodes.length, 3);
});

test('a download carries the text as UTF-8 under the given name and frees its address afterwards', async t => {
    const {download, created} = await dom(t);
    t.mock.timers.enable({apis: ['setTimeout']});
    const blobs = [];
    const revoked = [];
    t.mock.method(URL, 'createObjectURL', blob => { blobs.push(blob); return 'blob:fixture'; });
    t.mock.method(URL, 'revokeObjectURL', url => revoked.push(url));
    const content = '# Grüße 😀\n\n<script>alert(1)</script>\n';
    const before = created.length;
    download('Bericht "ä".md', content, 'text/markdown');
    const [anchor] = created.slice(before);
    assert.deepEqual([anchor.tagName, anchor.clicks, anchor.attributes], ['A', 1, {href: 'blob:fixture', download: 'Bericht "ä".md'}]);
    assert.equal(blobs[0].type, 'text/markdown;charset=utf-8');
    assert.deepEqual(new Uint8Array(await blobs[0].arrayBuffer()), new TextEncoder().encode(content));
    assert.deepEqual(revoked, []);
    t.mock.timers.tick(10_000);
    assert.deepEqual(revoked, ['blob:fixture']);
    download('plain.txt', 'x');
    assert.equal(blobs[1].type, 'text/plain;charset=utf-8');
});
