// Small DOM toolkit. Text always goes in as text nodes, never as HTML:
// answers quote web pages and must not be able to add markup.
import {t} from './i18n.js';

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
// 24x24 stroke icons
const ICONS = {
    plus: 'M12 5v14M5 12h14',
    edit: 'M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4zM13.5 6.5l4 4',
    search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4',
    sidebar: 'M4 5h16v14H4zM9.5 5v14',
    sources: 'M4 5h16v14H4zM14.5 5v14M7 9h4M7 12.500h4',
    more: 'M4.500 12a1 1 0 1 0 2 0 1 1 0 1 0-2 0M11 12a1 1 0 1 0 2 0 1 1 0 1 0-2 0M17.500 12a1 1 0 1 0 2 0 1 1 0 1 0-2 0',
    send: 'M12 19V5M6 11l6-6 6 6',
    stop: 'M7 7h10v10H7z',
    chevron: 'M6 9l6 6 6-6',
    down: 'M12 5v14M6 13l6 6 6-6',
    check: 'M5 12.5l4.5 4.5L19 7.5',
    close: 'M6 6l12 12M18 6L6 18',
    copy: 'M9 9h10v11H9zM15 9V4H5v11h4',
    retry: 'M20 11a8 8 0 1 0-2.3 6.3M20 5v6h-6',
    download: 'M12 4v11M7 11l5 5 5-5M5 20h14',
    trash: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13M10.5 11v5M13.5 11v5',
    pin: 'M9 4h6l-1 6 3 3v2H7v-2l3-3-1-6zM12 15v5',
    settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 9.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM9 19.500a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z',
    memory: 'M6 4h12v16l-6-4-6 4z',
    status: 'M4 13h4l2.5-7 4 12L17 13h3',
    plugin: 'M9 4v4M15 4v4M6 8h12v4a6 6 0 0 1-12 0zM12 18v3',
    help: 'M9.2 9a3 3 0 1 1 4.3 2.700c-1 .5-1.5 1.1-1.5 2.300M12 17.500h.01',
    globe: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18',
    mail: 'M4 6h16v12H4zM4 7l8 6 8-6',
    phone: 'M5 4h4l2 5-2.5 1.500a11 11 0 0 0 5 5L15 13l5 2v4a1 1 0 0 1-1 1A15 15 0 0 1 4 5a1 1 0 0 1 1-1z',
    server: 'M4 5h16v5H4zM4 14h16v5H4zM8 7.500h.01M8 16.500h.01',
    user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20a7.5 7.5 0 0 1 15 0',
    building: 'M5 20V4h9v16M14 9h5v11M3 20h18M8.5 8h2M8.5 12h2M8.5 16h2',
    file: 'M6 3h8l4 4v14H6zM14 3v4h4',
    link: 'M10 14a4 4 0 0 0 6 .5l3-3a4 4 0 0 0-5.7-5.700L12 7M14 10a4 4 0 0 0-6-.5l-3 3a4 4 0 0 0 5.7 5.700L12 17',
    chat: 'M4 5h16v11H10l-5 4v-4H4z',
    restart: 'M12 4v8M7 6.500a8 8 0 1 0 10 0',
    note: 'M5 4h14v11l-5 5H5zM14 20v-5h5M8.5 9h7M8.5 13h3',
};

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

export function toast(message, kind = '') {
    const node = h('div', {class: `toast ${kind}`.trim()}, message);
    document.getElementById('toasts').append(node);
    setTimeout(() => node.remove(), kind === 'error' ? 7000 : 3500);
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

// ---------- menus ----------

let openMenu = null;

export function closeMenu() {
    if (!openMenu) return;
    const {node, anchor, cleanup} = openMenu;
    openMenu = null;
    cleanup();
    node.remove();
    anchor.setAttribute('aria-expanded', 'false');
}

/** Show a popover next to *anchor*. Items: {label, hint, icon, checked, danger, run}, {heading} or a node. */
export function showMenu(anchor, items, {above = false, wide = false} = {}) {
    const same = openMenu?.anchor === anchor;
    closeMenu();
    if (same) return;
    const node = h('div', {class: `menu ${wide ? 'wide' : ''}`, role: 'menu'}, items.filter(Boolean).map(item => {
        if (item instanceof Node) return item;
        if (item.heading) return h('div', {class: 'menu-heading'}, item.heading);
        return h('button', {
            type: 'button', role: 'menuitem', disabled: item.disabled,
            class: `menu-item ${item.danger ? 'danger' : ''}`,
            onclick: () => { closeMenu(); item.run(); },
        },
        item.icon && icon(item.icon),
        h('span', {class: 'menu-text'}, h('span', {}, item.label), item.hint && h('small', {}, item.hint)),
        item.checked && icon('check'));
    }));
    // A modal dialog is in the top layer: a menu outside of it would stay hidden.
    (anchor.closest('dialog') ?? document.body).append(node);
    const box = anchor.getBoundingClientRect();
    const size = node.getBoundingClientRect();
    const left = Math.max(8, Math.min(box.left, innerWidth - size.width - 8));
    const below = box.bottom + 6;
    const fitsBelow = below + size.height <= innerHeight - 8;
    const top = above || !fitsBelow ? Math.max(8, box.top - size.height - 6) : below;
    node.style.left = `${left}px`;
    node.style.top = `${top}px`;
    anchor.setAttribute('aria-expanded', 'true');

    const outside = event => {
        if (!node.contains(event.target) && !anchor.contains(event.target)) closeMenu();
    };
    const keys = event => {
        const entries = [...node.querySelectorAll('button:not(:disabled), input')];
        const index = entries.indexOf(document.activeElement);
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            closeMenu();
            anchor.focus();
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            const step = event.key === 'ArrowDown' ? 1 : -1;
            entries[(index + step + entries.length) % entries.length]?.focus();
        }
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', keys, true);
    openMenu = {node, anchor, cleanup() {
        document.removeEventListener('pointerdown', outside, true);
        document.removeEventListener('keydown', keys, true);
    }};
    node.querySelector('button:not(:disabled), input')?.focus();
}

// ---------- dialogs ----------

/** Open a modal. Returns {node, body, close, closed}; closed resolves with the value given to close(). */
export function openDialog(title, {size = '', dismissible = true, footer} = {}) {
    closeMenu();
    let result;
    const close = value => { result = value; node.close(); };
    const body = h('div', {class: 'dialog-body'});
    const heading = h('h2', {id: `dialog-${Math.random().toString(36).slice(2)}`, tabindex: '-1', autofocus: true}, title);
    const node = h('dialog', {class: `dialog ${size}`.trim(), 'aria-labelledby': heading.id},
        h('header', {class: 'dialog-head'}, heading,
            dismissible && iconButton('close', t('Close'), () => close())),
        body, footer);
    node.addEventListener('cancel', event => { if (!dismissible) event.preventDefault(); });
    // A click on the backdrop targets the dialog itself. Require the press to
    // start there as well: selecting text and letting go outside must not close it.
    let pressed = false;
    node.addEventListener('pointerdown', event => { pressed = event.target === node; });
    node.addEventListener('click', event => {
        if (dismissible && pressed && event.target === node) close();
    });
    const closed = new Promise(resolve => node.addEventListener('close', () => {
        node.remove();
        resolve(result);
    }));
    document.body.append(node);
    node.showModal();
    return {node, body, close, closed};
}

export function confirmDialog(title, message, action, {danger = true} = {}) {
    const footer = h('footer', {class: 'dialog-foot'});
    const dialog = openDialog(title, {size: 'small', footer});
    dialog.body.append(h('p', {}, message));
    const confirm = button(action, () => dialog.close(true), {kind: danger ? 'danger' : 'primary'});
    footer.append(button(t('Cancel'), () => dialog.close(false)), confirm);
    confirm.focus();
    return dialog.closed.then(Boolean);
}

export function promptDialog(title, label, value, action, props = {}) {
    const input = h('input', {type: 'text', value, required: true, ...props});
    const dialog = openDialog(title, {size: 'small'});
    dialog.body.append(h('form', {
        class: 'stack',
        onsubmit: event => { event.preventDefault(); dialog.close(input.value.trim()); },
    }, h('label', {class: 'field'}, h('span', {}, label), input),
    h('div', {class: 'dialog-foot'}, button(t('Cancel'), () => dialog.close()),
        h('button', {type: 'submit', class: 'button primary'}, action))));
    input.select();
    return dialog.closed;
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
