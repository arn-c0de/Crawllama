// The languages the web UI can be shown in. English is the source language: a text
// without an entry in a language file stays English.
//
// To add a language, copy de.js to <code>.js, translate the values (keys and
// {placeholders} stay as they are) and add one line here, for example:
//
//     import FR from './fr.js';
//     fr: {name: 'Français', texts: FR},
//
// `name` is how the language appears in the settings. Nothing else in the code has
// to change; tests/frontend/i18n.test.cjs checks the new file for missing entries.
import DE from './de.js';

export const LANGUAGES = {
    en: {name: 'English', texts: null},
    de: {name: 'Deutsch', texts: DE},
};
