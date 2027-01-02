// Small DOM toolkit. Text always goes in as text nodes, never as HTML:
// answers quote web pages and must not be able to add markup.
import {t} from './i18n.js';
import {ICONS} from './icons.js';


export function webHref(value) {
    try {
        const url = new URL(value);
        if ((url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password) {
            return url.href;
        }
    } catch { /* The label is still displayed as text. */ }
    return null;
}

export function h(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props ?? {})) {
        if (value === undefined || value === null || value === false) continue;
        if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
        else if (key === 'class') node.className = value;
        else if (key === 'value') node.value = value;
        else if (key === 'checked' || key === 'disabled' || key === 'selected') node[key] = Boolean(value);
        else node.setAttribute(key, value === true ? '' : value);
    }
    append(node, children);
    return node;
}

export function append(node, children) {
    for (const child of children.flat(Infinity)) {
        if (child === null || child === undefined || child === false) continue;
        node.append(child instanceof Node ? child : String(child));
    }
    return node;
}

const SVG = 'http://www.w3.org/2000/svg';

export function icon(name) {
    const svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(SVG, 'path');
    path.setAttribute('d', ICONS[name] ?? ICONS.help);
    svg.append(path);
    return svg;
}

export function iconButton(name, label, onclick, props = {}) {
    return h('button', {
        type: 'button', title: label, 'aria-label': label, onclick, ...props,
        class: `icon-button ${props.class ?? ''}`.trim(),
    }, icon(name));
}

export function button(label, onclick, {kind = '', iconName, ...props} = {}) {
    return h('button', {type: 'button', onclick, ...props, class: `button ${kind}`.trim()},
        iconName && icon(iconName), label);
}

/** A short notice. With *action* and *run* it has a button, for example to undo. */
export function toast(message, kind = '', {duration = kind === 'error' ? 7000 : 3500, action, run} = {}) {
    const node = h('div', {class: `toast ${kind}`.trim()}, message,
        action && h('button', {type: 'button', onclick: () => { node.remove(); run(); }}, action));
    document.getElementById('toasts').append(node);
    setTimeout(() => node.remove(), duration);
    return node;
}

/** Run *operation* and report a failure as a toast. Tells whether it succeeded. */
export async function attempt(operation) {
    try {
        await operation();
        return true;
    } catch (error) {
        toast(error.message, 'error');
        return false;
    }
}

export function download(filename, content, type = 'text/plain') {
    const url = URL.createObjectURL(new Blob([content], {type: `${type};charset=utf-8`}));
    h('a', {href: url, download: filename}).click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export async function copyText(text) {
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        // The clipboard API needs HTTPS or localhost.
        const area = h('textarea', {class: 'offscreen', value: text});
        document.body.append(area);
        area.select();
        const copied = document.execCommand('copy');
        area.remove();
        if (!copied) {
            toast(t('Copying failed'), 'error');
            return;
        }
    }
    toast(t('Copied'));
}
