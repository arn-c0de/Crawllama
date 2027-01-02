# Translations

> **Status:** Current | **Version:** v1.5.0 | **Last Updated:** 2027-01-02 | **Last Reviewed:** 2027-01-02

**Navigation:** [README](../../README.md) | [Docs](../README.md) | [Contributing](../../.github/CONTRIBUTING.md)

English is the source language. A text without an entry in a language file stays English, so a partly translated language never shows an empty page.

## What is translated today

| Area | Source | Status |
|------|--------|--------|
| Web UI (browser console) | `static/js/**` | English and German |
| CLI prompts and messages | `cli/` | English only |
| OSINT reports and exports | `core/osint/`, `utils/report_exporter.py` | English only |
| Documentation | `docs/`, `README.md` | English only |

## Where the translations live

| File | Content |
|------|---------|
| `static/locales/index.js` | The list of languages: the code, the name in the settings and the texts |
| `static/locales/<code>.js` | The texts of one language as `'English text': 'translated text'` |
| `static/js/i18n.js` | `t()`, `language()`, `setLanguage()`, `formatNumber()`; it never changes for a language |

`static/locales/de.js` is the reference translation and holds every text that the code passes to `t()`. The check below fails when one of them is missing.

## Add a language

1. Copy `static/locales/de.js` to `static/locales/<code>.js` (ISO 639-1 code, for example `fr.js`) and translate the values. Leave the keys and the `{placeholders}` as they are.
2. List it in `static/locales/index.js`:
   ```js
   import FR from './fr.js';

   export const LANGUAGES = {
       en: {name: 'English', texts: null},
       de: {name: 'Deutsch', texts: DE},
       fr: {name: 'Français', texts: FR},
   };
   ```
3. Run the check: `node --test tests/frontend/i18n.test.cjs`

No other file has to change: the settings show every language that is listed there, `setLanguage()` stores the choice and the page keeps `<html lang>` in step with it.

## Update a text

1. Find the English text in the code: `git grep -n "'Save'" static/js`
2. Change the key in every language file as well; a text whose key no longer matches stays English.
3. Run the check.

## What the check verifies

`node --test tests/frontend/i18n.test.cjs` fails when

- a language file misses an entry of `de.js` or adds one it does not have,
- a translation is empty or its `{placeholders}` differ from the English text,
- a text that reaches `t()` through a table or list has no entry,
- a `t()` call does not pass exactly the placeholders of its text,
- a file in `static/locales/` is not listed in `static/locales/index.js`,
- a saved or browser language is not a language of the page, or the page shows English text on a German page.

## Rules

- Never translate placeholders, file names, commands, HTTP status codes, model names or API names.
- Keep the wording short: the UI has little room, and the length of the German texts is a good measure.
- Use one form of address per file and stay consistent within it.
- Numbers, dates and units are formatted by `formatNumber()`; do not format them inside a text.
