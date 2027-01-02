// Colours for code blocks: comments, strings, numbers and keywords.
// Text in, text nodes and spans out. A wrong guess only costs a colour.
import {h} from './dom.js';


const WORDS = {
    python: 'and as assert async await break class continue def del elif else except False finally for from global if import in is lambda match None nonlocal not or pass raise return True try while with yield',
    js: 'abstract as async await break case catch class const continue default delete do else enum export extends false finally for from function if implements import in instanceof interface let new null of private public readonly return static super switch this throw true try type typeof undefined var void while yield',
    shell: 'case do done elif else esac exit export fi for function if in local return set sudo then until while',
    sql: 'add all alter and as asc between by case create delete desc distinct drop else end exists from full group having in index inner insert into is join key left like limit not null offset on or order outer primary references right select set table then union unique update values view when where with',
    c: 'abstract auto bool boolean break byte case catch chan char class const continue default defer delete do double else enum extends extern false final finally float fn for func go goto if impl implements import in include inline int interface let long loop map match mod mut namespace new nil null nullptr override package private protected pub public range return self short signed sizeof static str string struct super switch template this throw throws trait true try type typedef union unsigned use using var virtual void volatile while',
    data: 'true false null yes no on off',
};
const LANGUAGES = {
    python: ['python', '#'], py: ['python', '#'],
    js: ['js', '/'], javascript: ['js', '/'], jsx: ['js', '/'], ts: ['js', '/'], tsx: ['js', '/'], typescript: ['js', '/'],
    sh: ['shell', '#'], bash: ['shell', '#'], zsh: ['shell', '#'], shell: ['shell', '#'], console: ['shell', '#'],
    dockerfile: ['shell', '#'], powershell: ['shell', '#'],
    sql: ['sql', '-'],
    c: ['c', '/'], cpp: ['c', '/'], 'c++': ['c', '/'], h: ['c', '/'], cs: ['c', '/'], csharp: ['c', '/'], java: ['c', '/'],
    kotlin: ['c', '/'], go: ['c', '/'], rust: ['c', '/'], rs: ['c', '/'], swift: ['c', '/'], php: ['c', '/'], css: ['c', 'css'],
    json: ['data', ''], yaml: ['data', '#'], yml: ['data', '#'], toml: ['data', '#'], ini: ['data', '#'],
};
const COMMENTS = {
    '#': '(?<![^\\s])#.*', '/': '\\/\\/.*|\\/\\*[^]*?(?:\\*\\/|$)', '-': '--.*|\\/\\*[^]*?(?:\\*\\/|$)',
    css: '\\/\\*[^]*?(?:\\*\\/|$)', '': '(?!)',
};
// Strings end at the line end, so that an apostrophe cannot colour the rest of the block.
const STRINGS = '"""[^]*?(?:"""|$)|\'\'\'[^]*?(?:\'\'\'|$)|"(?:[^"\\\\\\n]|\\\\.)*"?|\'(?:[^\'\\\\\\n]|\\\\.)*\'?|`[^`]*`?';
const MAX_CHARS = 20_000;
const rules = new Map();

function ruleFor(language) {
    const known = LANGUAGES[language.toLowerCase()];
    if (!known) return null;
    const [family, comment] = known;
    const key = known.join();
    if (!rules.has(key)) {
        rules.set(key, new RegExp(
            `(?<comment>${COMMENTS[comment]})|(?<string>${STRINGS})|(?<number>\\b(?:0x[\\da-f]+|\\d[\\d_]*(?:\\.\\d+)?)\\b)|(?<keyword>\\b(?:${WORDS[family].replaceAll(' ', '|')})\\b)`,
            family === 'sql' ? 'gi' : 'g'));
    }
    return rules.get(key);
}

/** *code* as a list of strings and coloured spans. An unknown language stays plain. */
export function highlight(code, language = '') {
    const rule = code.length <= MAX_CHARS && ruleFor(language);
    if (!rule) return [code];
    const nodes = [];
    let position = 0;
    for (const match of code.matchAll(rule)) {
        if (!match[0]) continue;
        if (match.index > position) nodes.push(code.slice(position, match.index));
        const kind = Object.keys(match.groups).find(name => match.groups[name] !== undefined);
        nodes.push(h('span', {class: `code-${kind}`}, match[0]));
        position = match.index + match[0].length;
    }
    if (position < code.length) nodes.push(code.slice(position));
    return nodes;
}
