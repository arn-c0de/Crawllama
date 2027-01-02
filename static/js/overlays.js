// Menus and modal dialogs, which lie over the page.
import {button, h, icon, iconButton} from './dom.js';
import {t} from './i18n.js';
import {submitButton, touchScreen} from './widgets.js';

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
    if (above && box.top > 260) {
        // Held at the lower edge, so it stays at the button when its content folds or is filtered.
        const bottom = innerHeight - box.top + 6;
        node.style.bottom = `${bottom}px`;
        node.style.maxHeight = `min(30rem, calc(100dvh - ${bottom + 8}px))`;
    } else node.style.top = `${top}px`;
    anchor.setAttribute('aria-expanded', 'true');

    const outside = event => {
        if (!node.contains(event.target) && !anchor.contains(event.target)) closeMenu();
    };
    const keys = event => {
        const entries = [...node.querySelectorAll('button:not(:disabled), input')].filter(entry => !entry.closest('[hidden]'));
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
    // On a touch screen, focus in a text field would open the keyboard over the menu.
    node.querySelector(touchScreen() ? 'button:not(:disabled)' : 'button:not(:disabled), input')?.focus({preventScroll: true});
}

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
        submitButton(action))));
    input.select();
    return dialog.closed;
}
