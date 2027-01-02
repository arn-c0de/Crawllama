// English is the source language: a text without an entry in the current language
// file stays English. The language files live in ../locales.
import {storage} from './storage.js';
import {LANGUAGES} from '../locales/index.js';

/** The codes of the languages the pages can be shown in, English first. */
export const CODES = Object.keys(LANGUAGES);

/** The texts of the only complete translation, for the checks that compare them. */
export const DE = LANGUAGES.de.texts;

const DEFAULT = 'en';

/** The saved choice, else the language of the browser, else English. */
function detect() {
    const saved = storage.get('language');
    if (Object.hasOwn(LANGUAGES, saved)) return saved;
    const browser = globalThis.navigator?.language?.toLowerCase() ?? '';
    return CODES.find(code => browser === code || browser.startsWith(`${code}-`)) ?? DEFAULT;
}

let current = detect();

export const language = () => current;

export function setLanguage(value) {
    current = Object.hasOwn(LANGUAGES, value) ? value : DEFAULT;
    storage.set('language', current);
    document.documentElement.lang = current;
}

/** Translate *text* and fill in {placeholders}. */
export function t(text, values = {}) {
    const table = LANGUAGES[current]?.texts;
    const template = table && Object.hasOwn(table, text) ? table[text] : text;
    return template.replace(/\{(\w+)\}/g, (match, key) => key in values ? String(values[key]) : match);
}

export const formatNumber = value => Number(value).toLocaleString(current);

if (globalThis.document) document.documentElement.lang = current;
