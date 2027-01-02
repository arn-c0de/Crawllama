// A DOM stand-in for the frontend tests. Not a test file itself.
// Text stays a string and elements stay objects, so a test can tell whether
// untrusted text became markup. Writing HTML strings is an error.

class Node {
    constructor(tag, namespace = null) {
        this.tagName = namespace ? tag : tag.toUpperCase();
        this.namespace = namespace;
        this.childNodes = [];
        this.attributes = {};
        this.listeners = {};
        this.className = '';
        const names = () => new Set(this.className.split(/\s+/).filter(Boolean));
        this.classList = {
            contains: name => names().has(name),
            add: name => { this.className = [...names().add(name)].join(' '); },
            toggle: (name, on) => {
                const set = names();
                if (on ?? !set.has(name)) set.add(name);
                else set.delete(name);
                this.className = [...set].join(' ');
            },
        };
    }
    append(...nodes) { this.childNodes.push(...nodes); }
    replaceChildren(...nodes) { this.childNodes = [...nodes]; }
    setAttribute(key, value) { this.attributes[key] = String(value); }
    getAttribute(key) { return this.attributes[key] ?? null; }
    addEventListener(type, listener) { (this.listeners[type] ??= []).push(listener); }
    /** Call the listeners of *type* like the browser would for an event on this node. */
    fire(type, event = {}) {
        for (const listener of this.listeners[type] ?? []) listener({target: this, preventDefault() {}, ...event});
    }
    click() { this.clicks = (this.clicks ?? 0) + 1; this.fire('click'); }
    select() {}
    focus() {}
    closest() { return null; }
    remove() { this.removed = true; }
    get textContent() { return this.childNodes.map(node => node.textContent ?? node).join(''); }
    set textContent(value) { this.childNodes = [String(value)]; }
    set innerHTML(_) { throw new Error('innerHTML must not be used'); }
    set outerHTML(_) { throw new Error('outerHTML must not be used'); }
    insertAdjacentHTML() { throw new Error('insertAdjacentHTML must not be used'); }
}

/** Replace the globals the modules use; they are restored after the test *t*. */
function fakeDocument(t) {
    const before = [globalThis.document, globalThis.Node];
    const created = [];
    const make = (tag, namespace) => {
        const node = new Node(tag, namespace);
        created.push(node);
        return node;
    };
    globalThis.Node = Node;
    globalThis.document = {
        documentElement: {},
        body: make('body'),
        createElement: tag => make(tag),
        createElementNS: (namespace, tag) => make(tag, namespace),
        write() { throw new Error('document.write must not be used'); },
    };
    t.after(() => { [globalThis.document, globalThis.Node] = before; });
    return {created};
}

/** Every element below *nodes*, in document order; with *tag* only those. */
function all(nodes, tag) {
    return [nodes].flat().flatMap(node => node?.childNodes
        ? [...(!tag || node.tagName === tag ? [node] : []), ...all(node.childNodes, tag)] : []);
}

/** The tree as nested arrays: text as strings, elements as [tag, attributes?, ...children]. */
function tree(node) {
    if (Array.isArray(node)) return node.map(tree);
    if (typeof node === 'string') return node;
    const attributes = {...node.attributes, ...(node.className ? {class: node.className} : {})};
    return [node.tagName.toLowerCase(), ...(Object.keys(attributes).length ? [attributes] : []), ...node.childNodes.map(tree)];
}

module.exports = {all, fakeDocument, tree};
