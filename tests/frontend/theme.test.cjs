// The day and night theme: the switch and its colours.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const css = fs.readFileSync(path.resolve(__dirname, '../../static/css/base.css'), 'utf8');
const colours = selector => {
    const start = css.indexOf('{', css.indexOf(selector)) + 1;
    return css.slice(start, css.indexOf('}', start)).split('\n').map(line => line.trim()).filter(Boolean);
};

test('the chosen dark theme and the one of the system have the same colours', () => {
    const chosen = colours(':root[data-theme="dark"]');
    assert.ok(chosen.length > 10);
    assert.deepEqual(colours(':root:not([data-theme])'), chosen);
});
