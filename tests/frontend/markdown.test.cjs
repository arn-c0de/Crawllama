// markdown.js draws text written by a model that has read web pages. Nothing in
// that text may become markup, a script link or an attribute of its own choosing.
const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');
const {all, fakeDocument, tree} = require('./fake-dom.cjs');

const load = name => import(pathToFileURL(path.resolve(__dirname, '../../static/js', name)));

async function renderer(t) {
    const dom = fakeDocument(t);
    const {setLanguage} = await load('i18n.js');
    setLanguage('en');
    return {...await load('markdown.js'), ...dom};
}

const LINK = {target: '_blank', rel: 'noopener noreferrer'};
const link = (href, ...children) => ['a', {href, ...LINK}, ...children];

const HOSTILE = [
    '<script>alert(1)</script>',
    '<img src=x onerror=alert(1)>',
    '<svg/onload=alert(1)><iframe srcdoc="<script>alert(1)</script>"></iframe>',
    '<a href="javascript:alert(1)" onclick="alert(2)" style="x">click</a>',
    '# <script>alert(1)</script>\n\n- <img src=x onerror=alert(1)>\n\n> <b onmouseover=alert(1)>q</b>\n\n| <i>a</i> |\n|---|\n| <object data=x> |',
    '[<img src=x onerror=alert(1)>](https://example.com/)',
    '![<script>](https://example.com/x.png "onerror=alert(1)")',
    '[a](javascript:alert(1)) [b](JaVaScRiPt:alert(1)) [c](data:text/html,alert(1)) [d](vbscript:msgbox(1))',
    '[a](&#106;avascript:alert(1)) [b](java&#09;script:alert(1)) [c](javascript&colon;alert(1)) [d](%6Aavascript:alert(1))',
    '[a](\u0001javascript:alert(1)) [b](java\u200bscript:alert(1)) [c]( javascript:alert(1)) [d](\tjavascript:alert(1))',
    '[a](https://example.com/"onmouseover="alert(1)) [b](https://example.com/ "x" onmouseover="alert(1)")',
    '[a](https://example.com/ "t\\" onmouseover=\\"alert(1)")',
    '[a](https://user:secret@evil.example/) https://user:secret@evil.example/ [b](//evil.example/) [c](/etc/passwd) [d](file:///etc/passwd)',
    'http://example.com/a"onmouseover="alert(1) https://example.com/<script>alert(1)</script>',
    '<javascript:alert(1)> <https://example.com/> javascript:alert(1)',
    '```html\n<script>alert(1)</script>\n[a](javascript:alert(1))\n```',
    '```" onload="alert(1)\ncode\n```',
    '`<img src=x onerror=alert(1)>` **<b>** _<i>_ ~~<s>~~',
    'See [1], [2] and [1, 2].',
    '═══ <script>alert(1)</script> ═══',
];
const HOSTILE_SOURCES = [
    {number: 1, url: 'javascript:alert(1)', title: 'one'},
    {number: 2, url: 'https://example.com/two', title: '"><script>alert(1)</script> onmouseover="alert(1)'},
];

test('hostile text only ever builds the renderer\'s own elements, attributes and web links', async t => {
    const {markdown, created} = await renderer(t);
    const tags = new Set(['P', 'H3', 'H4', 'H5', 'H6', 'UL', 'OL', 'LI', 'BLOCKQUOTE', 'HR', 'BR', 'STRONG', 'EM', 'DEL', 'CODE', 'PRE',
        'A', 'SPAN', 'DIV', 'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'BUTTON', 'svg', 'path']);
    const attributes = {A: ['href', 'target', 'rel', 'title'], OL: ['start'], BUTTON: ['type'], svg: ['viewBox', 'class', 'aria-hidden'], path: ['d']};
    for (const text of HOSTILE) {
        created.length = 0;
        const nodes = markdown(text, {sources: HOSTILE_SOURCES});
        for (const node of created) {
            assert.ok(tags.has(node.tagName), `${node.tagName} from ${text}`);
            for (const name of Object.keys(node.attributes)) {
                assert.ok(attributes[node.tagName]?.includes(name), `${node.tagName} ${name} from ${text}`);
            }
            // Only the copy button of a code block reacts to anything.
            assert.deepEqual(Object.keys(node.listeners), node.tagName === 'BUTTON' ? ['click'] : [], text);
            if (node.tagName !== 'A') continue;
            const url = new URL(node.attributes.href);
            assert.ok(['https:', 'http:'].includes(url.protocol), `${node.attributes.href} from ${text}`);
            assert.equal(url.username + url.password, '', text);
            assert.doesNotMatch(url.hostname, /evil/, text);
            assert.equal(node.attributes.target, '_blank', text);
            assert.equal(node.attributes.rel, 'noopener noreferrer', text);
        }
        // What was written between angle brackets is still there to read.
        const shown = nodes.map(node => node.textContent).join('\n');
        for (const [markup] of text.matchAll(/<[a-z][^>\n]*>/g)) assert.ok(shown.includes(markup), `${markup} lost from ${text}`);
    }
});

test('a link is drawn only for an http(s) or mailto address without credentials', async t => {
    const {markdown} = await renderer(t);
    const target = text => {
        const nodes = markdown(text);
        const links = all(nodes, 'A');
        assert.ok(links.length <= 1, text);
        return links[0]?.attributes.href ?? null;
    };
    const refused = [
        'javascript:alert(1)', 'JAVASCRIPT:alert(1)', 'JaVaScRiPt:alert(document.cookie)', 'javascript://example.com/%0Aalert(1)',
        'data:text/html;base64,PHNjcmlwdD4=', 'DATA:text/html,x', 'vbscript:msgbox(1)', 'VbScript:x',
        '&#106;avascript:alert(1)', '&#x6A;avascript:alert(1)', 'java&#09;script:alert(1)', 'java&Tab;script:alert(1)',
        'javascript&colon;alert(1)', '%6Aavascript:alert(1)', 'java%0Ascript:alert(1)', '\u0001javascript:alert(1)',
        'java\u200bscript:alert(1)', '\u00a0javascript:alert(1)', 'file:///etc/passwd', 'blob:https://example.com/1', 'ftp://example.com/a',
        'tel:+123', 'ws://example.com/', 'about:blank', 'view-source:https://example.com/', 'filesystem:https://example.com/x',
        '//evil.example/a', '/relative', 'relative', '#fragment', '?query', 'https://user:secret@example.com/', 'https://user@example.com/',
        'http://example.com:99999/', 'mailto', 'xmailto:a@example.com',
    ];
    for (const href of refused) assert.equal(target(`[label](${href})`), null, href);
    // A space or tab ends the address: the whole construct then stays text.
    for (const text of ['[label]( javascript:alert(1))', '[label](java\tscript:alert(1))', '[label](java script:alert(1))']) {
        const nodes = markdown(text);
        assert.deepEqual(tree(nodes), [['p', text]]);
    }
    assert.equal(target('[label](https://example.com/a?b=1&c=2#d)'), 'https://example.com/a?b=1&c=2#d');
    assert.equal(target('[label](HTTP://EXAMPLE.com/A)'), 'http://example.com/A');
    assert.equal(target('[label](https://example.com/wiki/A_(b))'), 'https://example.com/wiki/A_(b)');
    assert.equal(target('[label](mailto:someone@example.com)'), 'mailto:someone@example.com');
    // Quotes in an address are encoded, not carried into the attribute.
    assert.equal(target('[label](https://example.com/"onmouseover="alert(1))'), 'https://example.com/%22onmouseover=%22alert(1)');
    // The parser may read an address differently than it looks: the link then names the real host.
    assert.equal(target('[label](https://example.com\\@evil.example/)'), 'https://example.com/@evil.example/');
});

test('a refused link keeps its label as text and an image is never loaded', async t => {
    const {markdown} = await renderer(t);
    assert.deepEqual(tree(markdown('Go [**here**](javascript:alert(1)) now')), [['p', 'Go ', ['span', ['strong', 'here']], ' now']]);
    assert.deepEqual(tree(markdown('![logo](https://example.com/a.png)')), [['p', link('https://example.com/a.png', 'logo')]]);
    assert.deepEqual(tree(markdown('![x](javascript:alert(1))')), [['p', ['span', 'x']]]);
    assert.deepEqual(tree(markdown('[](https://example.com/)')), [['p', link('https://example.com/', link('https://example.com/', 'https://example.com/'))]]);
});

test('link titles and source titles cannot add attributes', async t => {
    const {markdown} = await renderer(t);
    // A title in the link is accepted and dropped.
    assert.deepEqual(tree(markdown('[a](https://example.com/ "onclick=alert(1)")')), [['p', link('https://example.com/', 'a')]]);
    // One that tries to close the quote is no link syntax at all; only the address in it is linked.
    assert.deepEqual(tree(markdown('[a](https://example.com/ "t" onclick="alert(1)")')),
        [['p', '[a](', link('https://example.com/', 'https://example.com/'), ' "t" onclick="alert(1)")']]);
    const title = '" onmouseover="alert(1)"><script>alert(1)</script>';
    const [paragraph] = markdown('[7]', {sources: [{number: 7, url: 'https://example.com/', title}]});
    assert.deepEqual(tree(paragraph), ['p', ['span', {class: 'citations'}, ['a', {href: 'https://example.com/', ...LINK, title, class: 'citation'}, '7']]]);
});

test('citations link only when every cited source has a web address', async t => {
    const {markdown} = await renderer(t);
    const sources = [
        {number: 1, url: 'https://one.example/', title: 'One'}, {number: 2, url: 'https://two.example/', title: 'Two'},
        {number: 3, url: 'javascript:alert(1)', title: 'Three'}, {number: 4, url: 'https://user:secret@four.example/', title: 'Four'},
    ];
    const hrefs = text => all(markdown(text, {sources}), 'A').map(node => node.attributes.href);
    assert.deepEqual(hrefs('[1] [2, 1]'), ['https://one.example/', 'https://two.example/', 'https://one.example/']);
    for (const text of ['[3]', '[4]', '[1, 3]', '[5]', '[1,5]', '[0]']) {
        const nodes = markdown(text, {sources});
        assert.deepEqual(tree(nodes), [['p', text]], text);
    }
    assert.deepEqual(hrefs('`[1]` and [1](https://other.example/)'), ['https://other.example/']);
    assert.deepEqual(tree(markdown('[1]')), [['p', '[1]']]);
});

test('an address in the text is linked without the punctuation around it', async t => {
    const {markdown} = await renderer(t);
    assert.deepEqual(tree(markdown('See https://example.com/a, (https://example.com/b) or https://example.com/c_(d).')), [['p',
        'See ', link('https://example.com/a', 'https://example.com/a'), ', (', link('https://example.com/b', 'https://example.com/b'),
        ') or ', link('https://example.com/c_(d)', 'https://example.com/c_(d)'), '.']]);
    assert.deepEqual(tree(markdown('**https://example.com/a**')), [['p', ['strong', link('https://example.com/a', 'https://example.com/a')]]]);
    // With a password in it the address is shown, not linked.
    assert.deepEqual(tree(markdown('https://user:secret@example.com/a')), [['p', ['span', 'https://user:secret@example.com/a']]]);
    assert.deepEqual(tree(markdown('http://example.com/a"onmouseover="x')), [['p', link('http://example.com/a', 'http://example.com/a'), '"onmouseover="x']]);
});

test('code is shown exactly as written and never read as markdown', async t => {
    const {markdown} = await renderer(t);
    const code = '<script>alert(1)</script>\n**not bold** [a](https://example.com/)\n  indented\n# no heading\n- no list';
    const [block, after] = markdown(`\`\`\`html\n${code}\n\`\`\`\nafter`);
    assert.deepEqual(tree(all(block, 'PRE')), [['pre', ['code', code]]]);
    assert.equal(all(block, 'SPAN')[0].textContent, 'html');
    assert.deepEqual(tree(after), ['p', 'after']);
    // An answer that was cut off inside a block keeps the rest as code.
    const [open] = markdown('~~~\n<b>\n```\n[a](javascript:alert(1))');
    assert.deepEqual(tree(all(open, 'PRE')), [['pre', ['code', '<b>\n```\n[a](javascript:alert(1))']]]);
    // A longer fence is needed to close a longer one.
    assert.equal(all(markdown('````\n```\ninner\n```\n````'), 'PRE')[0].textContent, '```\ninner\n```');
    assert.deepEqual(tree(markdown('Use `<b>**x**</b>` and ``a ` b`` and \\`no code\\`.')),
        [['p', 'Use ', ['code', '<b>**x**</b>'], ' and ', ['code', 'a ` b'], ' and ', '`', 'no code', '`', '.']]);
    // Unequal rows of backticks do not pair up.
    assert.deepEqual(tree(markdown('a ```b`` c')), [['p', 'a ```b`` c']]);
    assert.deepEqual(tree(markdown('a `b')), [['p', 'a `b']]);
});

test('the copy button of a code block copies the code itself', async t => {
    const {markdown} = await renderer(t);
    const copied = [];
    const navigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {clipboard: {writeText: async text => { copied.push(text); }}}});
    t.after(() => Object.defineProperty(globalThis, 'navigator', navigator));
    t.mock.timers.enable({apis: ['setTimeout']});
    const toasts = document.createElement('div');
    document.getElementById = () => toasts;
    const [block] = markdown('```sh\nrm -rf "$dir" # <b>\n```');
    all(block, 'BUTTON')[0].fire('click');
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(copied, ['rm -rf "$dir" # <b>']);
    assert.equal(toasts.childNodes.length, 1);
});

test('headings, emphasis and line breaks become the matching elements', async t => {
    const {markdown} = await renderer(t);
    // The page owns h1 and h2, so headings start at h3.
    assert.deepEqual(tree(markdown('# One\n## Two ##\n###### Six\n####### seven\n#nospace')),
        [['h3', 'One'], ['h4', 'Two'], ['h6', 'Six'], ['p', '####### seven', ['br'], '#nospace']]);
    assert.deepEqual(tree(markdown('**bold _both_** *em* __strong__ ~~gone~~ snake_case_name 2*3*4 \\*plain\\*')), [['p',
        ['strong', 'bold ', ['em', 'both']], ' ', ['em', 'em'], ' ', ['strong', 'strong'], ' ', ['del', 'gone'],
        ' snake_case_name 2', ['em', '3'], '4 ', '*', 'plain', '*']]);
    assert.deepEqual(tree(markdown('first\nsecond\r\n\r\nthird')), [['p', 'first', ['br'], 'second'], ['p', 'third']]);
    assert.deepEqual(tree(markdown('above\n\n---\n***\nbelow')), [['p', 'above'], ['hr'], ['hr'], ['p', 'below']]);
    assert.deepEqual(tree(markdown('> quoted **text**\n> > inner\n\nafter')),
        [['blockquote', ['p', 'quoted ', ['strong', 'text']], ['blockquote', ['p', 'inner']]], ['p', 'after']]);
    assert.deepEqual(markdown(''), []);
    assert.deepEqual(markdown(' \n\t\n'), []);
});

test('lists keep their numbering, nesting and the blocks inside an item', async t => {
    const {markdown} = await renderer(t);
    assert.deepEqual(tree(markdown('- a\n- b\n  - c\n    1. d\n- e')),
        [['ul', ['li', 'a'], ['li', 'b', ['ul', ['li', 'c', ['ol', {start: '1'}, ['li', 'd']]]]], ['li', 'e']]]);
    assert.deepEqual(tree(markdown('3. three\n4. four\n\n5. five\n\ntext')),
        [['ol', {start: '3'}, ['li', 'three'], ['li', 'four'], ['li', 'five']], ['p', 'text']]);
    // A bullet after a numbered list starts a list of its own.
    assert.deepEqual(tree(markdown('1. a\n- b\n* c')), [['ol', {start: '1'}, ['li', 'a']], ['ul', ['li', 'b'], ['li', 'c']]]);
    const [list] = markdown('1. step\n\n   ```\n   code\n   ```\n\n   more\n2. next');
    assert.deepEqual(list.childNodes.map(item => item.childNodes.map(node => node.tagName ?? node)), [['step', 'DIV', 'P'], ['next']]);
    // The indentation that puts a block into its item is not part of the code.
    assert.equal(all(list, 'PRE')[0].textContent, 'code');
    assert.equal(all(markdown('- x\n\n  ```py\n  if a:\n      b\n  ```'), 'PRE')[0].textContent, 'if a:\n    b');
    assert.equal(all(markdown('  ```\n    two\n one\nnone\n  ```'), 'PRE')[0].textContent, '  two\none\nnone');
});

test('a table has one cell per heading in every row', async t => {
    const {markdown} = await renderer(t);
    const [scroll, after] = markdown('| Name | Value |\n|:--|--:|\n| a | **1** | extra |\n| b |\n| c \\| d | `x` |\n\nafter');
    assert.deepEqual(tree(scroll), ['div', {class: 'table-scroll'}, ['table',
        ['thead', ['tr', ['th', 'Name'], ['th', 'Value']]],
        ['tbody', ['tr', ['td', 'a'], ['td', ['strong', '1']]], ['tr', ['td', 'b'], ['td']], ['tr', ['td', 'c ', '|', ' d'], ['td', ['code', 'x']]]]]]);
    assert.deepEqual(tree(after), ['p', 'after']);
    // A pipe alone makes no table.
    assert.deepEqual(tree(markdown('a | b\nc | d')), [['p', 'a | b', ['br'], 'c | d']]);
});

test('long rows of markdown characters are drawn quickly', async t => {
    const {markdown, citedNumbers} = await renderer(t);
    const units = ['*', '_', '`', '~', '[', ']', '(', '\\', '|', '#', '>', '![', '[a](', '[1,', '**a', '`a', '~~a', '**_', '*_`[~', '[a](b "'];
    const started = performance.now();
    for (const unit of units) {
        for (const text of [unit.repeat(10_000), `x ${unit.repeat(10_000)} y`]) {
            markdown(text);
            citedNumbers(text);
        }
    }
    // These take quadratic time; a shorter row still has to be quick.
    for (const unit of ['__a ', 'a__', '_a_']) {
        markdown(unit.repeat(2000));
        citedNumbers(unit.repeat(2000));
    }
    const elapsed = performance.now() - started;
    assert.ok(elapsed < 3000, `${Math.round(elapsed)} ms`);
});

test('a row of backticks or underscores inside a sentence neither hangs nor overflows', async t => {
    const {markdown, citedNumbers} = await renderer(t);
    const started = performance.now();
    // Each of these took minutes or ended in a stack overflow before the renderer bounded them.
    assert.deepEqual(tree(markdown(`x ${'`'.repeat(10_000)}`)), [['p', `x ${'`'.repeat(10_000)}`]]);
    assert.deepEqual(citedNumbers(`x ${'`'.repeat(10_000)} [3]`), [3]);
    assert.deepEqual(citedNumbers(`${'_'.repeat(10_000)} [4]`), [4]);
    assert.deepEqual(citedNumbers(`${'_'.repeat(10_001)}a [4]`), [4]);
    assert.ok(performance.now() - started < 2000, `${Math.round(performance.now() - started)} ms`);
});

test('deep nesting is cut off without losing text', async t => {
    const {markdown, citedNumbers} = await renderer(t);
    const depth = node => 1 + Math.max(0, ...(node.childNodes ?? []).filter(child => child.childNodes).map(depth));
    const started = performance.now();
    const lists = markdown(Array.from({length: 2000}, (_, index) => `${' '.repeat(index * 2)}- item${index}`).join('\n'));
    const quotes = markdown(`${'> '.repeat(2000)}quoted`);
    const emphasis = markdown(`${'**_'.repeat(500)}word${'_**'.repeat(500)}`);
    const mixed = markdown(`${'> - '.repeat(500)}mixed`);
    // Each pair of underscores around the rest is one more level of bold.
    const underscores = markdown(`${'_'.repeat(2000)}word${'_'.repeat(2000)}`);
    for (const [name, nodes, text] of [['lists', lists, 'item1999'], ['quotes', quotes, 'quoted'], ['emphasis', emphasis, 'word'],
        ['mixed', mixed, 'mixed'], ['underscores', underscores, 'word']]) {
        assert.ok(Math.max(...nodes.map(depth)) < 40, name);
        assert.ok(nodes.map(node => node.textContent).join('\n').includes(text), name);
    }
    assert.equal(lists.map(node => node.textContent).join('').match(/item\d+/g).length, 2000);
    assert.deepEqual(citedNumbers('**_**_[1]_**_**'), [1]);
    assert.ok(performance.now() - started < 2000, `${Math.round(performance.now() - started)} ms`);
});
