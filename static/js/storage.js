// What this browser remembers for the page. A browser may block the storage: then nothing is kept.
const name = key => `crawllama_${key}`;

export const storage = {
    get(key) { try { return localStorage.getItem(name(key)); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(name(key), value); } catch { /* storage blocked */ } },
    remove(key) { try { localStorage.removeItem(name(key)); } catch { /* storage blocked */ } },
    /** A saved list or object; *fallback* if there is none or it cannot be read. */
    getJson(key, fallback) { try { return JSON.parse(storage.get(key)) ?? fallback; } catch { return fallback; } },
    setJson(key, value) { storage.set(key, JSON.stringify(value)); },
};
