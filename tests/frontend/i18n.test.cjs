// i18n.js: no English text or unfilled {placeholder} may reach a German page.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {pathToFileURL} = require('node:url');

const scripts = path.resolve(__dirname, '../../static/js');
const locales = path.resolve(__dirname, '../../static/locales');
const load = name => import(pathToFileURL(path.join(scripts, name)));
/** The language files that hold texts, without the list that names them. */
const languageFiles = () => fs.readdirSync(locales).filter(name => name.endsWith('.js') && name !== 'index.js')
    .map(name => name.replace(/\.js$/, '')).sort();
const unescape = text => text.replace(/\\(.)/g, '$1');
/** The modules that show text, without their comments. */
const sources = () => fs.readdirSync(scripts, {recursive: true}).filter(name => name.endsWith('.js') && name !== 'i18n.js').map(name => [name,
    fs.readFileSync(path.join(scripts, name), 'utf8').replace(/^\s*\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '')]);
const holes = text => [...text.matchAll(/\{(\w+)\}/g)].map(match => match[1]).sort();

/** Names of the properties of the object literal that starts at source[start] === '{'. */
function propertyNames(source, start) {
    const names = [];
    let depth = 0;
    let current = '';
    for (let index = start; index < source.length; index += 1) {
        const char = source[index];
        if (char === '\'' || char === '"' || char === '`') {
            // Skip a string, including the commas and braces in it.
            for (index += 1; source[index] !== char; index += 1) if (source[index] === '\\') index += 1;
            continue;
        }
        if ('{[('.includes(char)) depth += 1;
        if ('}])'.includes(char)) depth -= 1;
        const ends = depth === 0 || (depth === 1 && char === ',');
        if (ends && current.trim()) names.push(current.split(':')[0].trim());
        if (depth === 0) return names;
        current = ends || (depth === 1 && char === '{') ? '' : current + char;
    }
    throw new Error('Unclosed object literal');
}

test('every t() call fills exactly the placeholders of its text', async () => {
    const wrong = [];
    let checked = 0;
    for (const [file, source] of sources()) {
        for (const match of source.matchAll(/\bt\(\s*'((?:[^'\\]|\\.)*)'\s*([,)])\s*/g)) {
            const text = unescape(match[1]);
            const after = match.index + match[0].length;
            let given = [];
            if (match[2] === ',') {
                assert.equal(source[after], '{', `${file}: values of "${text}" are not written out`);
                given = propertyNames(source, after).sort();
            }
            checked += 1;
            if (given.join() !== holes(text).join()) wrong.push(`${file}: "${text}" gets {${given}}`);
        }
    }
    assert.deepEqual(wrong, []);
    // The scan has to keep finding the calls it is meant to check.
    assert.ok(checked > 300, `${checked} calls`);
});

test('texts that reach t() through tables and lists are translated too', async () => {
    const {DE} = await load('i18n.js');
    const missing = [];
    const need = (file, text) => { if (!Object.hasOwn(DE, text)) missing.push(`${file}: ${text}`); };
    const literals = source => [...source.matchAll(/'((?:[^'\\\n]|\\.)*)'/g)].map(match => unescape(match[1]));
    // Not shown as they are: the label the agent writes, which is mapped to a text, and an example of a company name.
    const kept = new Set(['Queries this hour', 'Example Ltd']);
    const found = [];
    for (const [file, source] of sources()) {
        // A capitalized phrase of several words is a sentence or a label for a person to read.
        for (const text of literals(source)) {
            if (/^[A-Z][a-z]+,? \S/.test(text) && !kept.has(text)) { found.push(text); need(file, text); }
        }
    }
    const answers = fs.readFileSync(path.join(scripts, 'answers.js'), 'utf8');
    for (const table of ['STEP_LABELS', 'ERRORS', 'LIMIT_LABELS', 'COMPLEXITY']) {
        const body = new RegExp(`const ${table} = \\{([\\s\\S]*?)\\};`).exec(answers)[1];
        const values = [...body.matchAll(/: *'((?:[^'\\\n]|\\.)*)'/g)].map(match => unescape(match[1]));
        assert.ok(values.length >= 4, table);
        for (const text of values) need(`answers.js ${table}`, text);
    }
    const research = fs.readFileSync(path.join(scripts, 'research.js'), 'utf8');
    for (const [, text] of research.matchAll(/placeholder: '((?:[^'\\\n]|\\.)*)'/g)) {
        // Examples of a value are the same in every language.
        if (/ \w+ /.test(text) && !/\d/.test(text)) need('research.js placeholder', unescape(text));
    }
    assert.deepEqual(missing, []);
    assert.ok(found.length > 250, `${found.length} texts`);
});

test('every translation says something and names what the page says in German', async t => {
    const {DE, setLanguage, t: translate} = await load('i18n.js');
    for (const [source, german] of Object.entries(DE)) {
        assert.equal(typeof german, 'string', source);
        assert.ok(german.trim(), source);
        assert.equal(german, german.trim(), source);
    }
    const before = globalThis.document;
    globalThis.document = {documentElement: {}};
    t.after(() => {
        setLanguage('en');
        if (before === undefined) delete globalThis.document;
        else globalThis.document = before;
    });
    const {errorText, stepLabel, answerText} = await load('answers.js');
    const {sourceQuery} = await load('sources.js');
    setLanguage('de');
    assert.equal(document.documentElement.lang, 'de');
    // server text is looked up too: a name every object inherits is no translation
    assert.equal(translate('constructor'), 'constructor');
    assert.equal(translate('{n} selected', {n: 3}), '3 ausgewählt');
    assert.equal(translate('Delete {entry}', {entry: '{entry} {n} $& $1'}), '{entry} {n} $& $1 löschen');
    // Text without a translation, such as the message of a plugin, stays as it is.
    assert.equal(translate('Plugin says {what}', {what: 'hi'}), 'Plugin says hi');
    assert.equal(errorText('model_missing'), 'Das gewählte Modell ist in Ollama nicht installiert. Wähle ein anderes.');
    assert.equal(errorText('unknown_code'), 'Es konnte keine Antwort erstellt werden. Details stehen im Server-Log.');
    assert.equal(stepLabel({step: 'tool', name: 'osint.domain'}), 'Prüfe die Domain');
    assert.equal(stepLabel({step: 'tool', name: 'my_tool'}), 'Verwende my tool');
    assert.equal(stepLabel({step: 'llm', seconds: 1.5}), 'Modellschritt fertig (1,5 s)');
    assert.equal(answerText({content: 'No relevant documents found.'}), 'Keine passenden Dokumente gefunden.');
    // The agent understands the German words for its source syntax.
    assert.equal(sourceQuery([1, 3], 'Wer?'), 'Quellen 1, 3: Wer?');
    assert.equal(sourceQuery([2]), 'Quelle 2');
    setLanguage('en');
    assert.equal(document.documentElement.lang, 'en');
    assert.equal(translate('{n} selected', {n: 3}), '3 selected');
    assert.equal(stepLabel({step: 'llm', seconds: 1.5}), 'Model step done (1.5 s)');
});

test('the language is the saved choice, else that of the browser, else English', async t => {
    const before = ['localStorage', 'navigator', 'document'].map(name => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
    t.after(() => {
        for (const [name, descriptor] of before) {
            if (descriptor) Object.defineProperty(globalThis, name, descriptor);
            else delete globalThis[name];
        }
    });
    let run = 0;
    const started = async (saved, browser) => {
        const stored = {};
        const storage = saved instanceof Error
            ? {getItem() { throw saved; }, setItem() { throw saved; }}
            : {getItem: key => key === 'crawllama_language' ? saved : null, setItem: (key, value) => { stored[key] = value; }};
        Object.defineProperty(globalThis, 'localStorage', {configurable: true, value: storage});
        Object.defineProperty(globalThis, 'navigator', {configurable: true, value: browser === undefined ? undefined : {language: browser}});
        Object.defineProperty(globalThis, 'document', {configurable: true, writable: true, value: {documentElement: {}}});
        const module = await import(`${pathToFileURL(path.join(scripts, 'i18n.js'))}?start=${run += 1}`);
        return {...module, stored};
    };
    const chosen = async (saved, browser) => (await started(saved, browser)).language();
    assert.equal(await chosen('de', 'en-US'), 'de');
    assert.equal(await chosen('en', 'de-DE'), 'en');
    assert.equal(await chosen(null, 'de-AT'), 'de');
    assert.equal(await chosen(null, 'DE'), 'de');
    // A language that is not a file in static/locales is none the page can be shown in.
    const {CODES} = await started(null, 'en-US');
    const unused = ['fr', 'zz'].find(code => !CODES.includes(code));
    assert.equal(await chosen(null, `${unused}-FR`), 'en');
    assert.equal(await chosen(null, undefined), 'en');
    assert.equal(await chosen(unused, 'de-DE'), 'de');
    assert.equal(await chosen('__proto__', 'en-GB'), 'en');
    // A browser that blocks the storage still gets a page, and can still switch.
    const blocked = await started(new Error('SecurityError'), 'de-DE');
    assert.equal(blocked.language(), 'de');
    blocked.setLanguage('en');
    assert.equal(blocked.t('Cancel'), 'Cancel');

    const page = await started(null, 'en-US');
    assert.equal(document.documentElement.lang, 'en');
    page.setLanguage('de');
    assert.deepEqual([page.stored, page.t('Cancel'), page.formatNumber(1234.5)], [{crawllama_language: 'de'}, 'Abbrechen', '1.234,5']);
});

test('every language is a file of its own, complete and with the placeholders of the German one', async () => {
    const {LANGUAGES} = await import(pathToFileURL(path.join(locales, 'index.js')));
    const {DE} = await load('i18n.js');
    // English is the source language and needs no file; every other language is listed and has one.
    assert.deepEqual(Object.keys(LANGUAGES).filter(code => code !== 'en').sort(), languageFiles(),
        'the files in static/locales/ and the list in static/locales/index.js differ');
    for (const [code, entry] of Object.entries(LANGUAGES)) {
        assert.ok(entry.name.trim(), `${code}: no name for the settings`);
        if (code === 'en') continue;
        const missing = Object.keys(DE).filter(text => !Object.hasOwn(entry.texts, text));
        const unknown = Object.keys(entry.texts).filter(text => !Object.hasOwn(DE, text));
        assert.deepEqual([missing, unknown], [[], []], `${code}: does not match the entries of de.js`);
        const wrong = Object.entries(entry.texts)
            .filter(([source, text]) => !text.trim() || text !== text.trim() || holes(text).join() !== holes(source).join());
        assert.deepEqual(wrong, [], `${code}: empty, untrimmed or with other placeholders`);
    }
});
