/* A small, page-local DOM. No bridge to the host or to the network. */
(() => {
  const { nodes, url } = JSON.parse(globalThis.__input);
  delete globalThis.__input;
  const changed = new Set(),
    pending = [],
    events = new WeakMap();
  let active = false,
    id = 0;
  const dirty = (n) => {
    if (active) changed.add(n);
  };
  const blocked = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|IFRAME|HEAD|SVG)$/;
  function addEventListener(name, fn) {
    const n = this || globalThis;
    if (!events.has(n)) events.set(n, new Map());
    const m = events.get(n);
    if (!m.has(name)) m.set(name, []);
    if (m.get(name).length < 128) m.get(name).push(fn);
  }
  function dispatchEvent(ev) {
    const fs = events.get(this)?.get(ev.type) || [];
    for (const f of [...fs, this["on" + ev.type]])
      if (typeof f === "function")
        try {
          f.call(this, ev);
        } catch {}
    return true;
  }
  const decode = (s) =>
    s.replace(
      /&(lt|gt|amp|quot|apos|nbsp);/g,
      (_, k) =>
        ({ lt: "<", gt: ">", amp: "&", quot: '"', apos: "'", nbsp: " " })[k],
    );
  const match = (n, sel) => {
    if (!n.tagName || !sel) return false;
    const tag = sel.match(/^[\w-]+/);
    if (tag && n.tagName !== tag[0].toUpperCase()) return false;
    let ok = true;
    const rest = sel
      .slice(tag ? tag[0].length : 0)
      .replace(
        /([#.])([\w-]+)|\[([\w-]+)(?:=["']?([^\]"']*)["']?)?\]/g,
        (_, op, word, key, value) => {
          if (op === "#") ok &&= n.id === word;
          else if (op === ".") ok &&= n.className.split(/\s+/).includes(word);
          else
            ok &&=
              n.hasAttribute(key) &&
              (value === undefined || n.getAttribute(key) === value);
          return "";
        },
      );
    return ok && (!rest || rest === "*");
  };
  const chain = (n, parts, k = parts.length - 1) => {
    if (!match(n, parts[k])) return false;
    if (!k) return true;
    for (let p = n.parentNode; p; p = p.parentNode)
      if (chain(p, parts, k - 1)) return true;
    return false;
  };
  class Node {
    constructor(tag, t = "") {
      if (++id > 18000) throw RangeError("Node limit");
      this.nodeType = tag ? 1 : 3;
      this.tagName = tag ? tag.toUpperCase() : undefined;
      this.nodeName = this.tagName || "#text";
      this.childNodes = [];
      this.parentNode = null;
      this.attrs = Object.create(null);
      this.style = Object.create(null);
      this._t = t;
    }
    get children() {
      return this.childNodes.filter((x) => x.nodeType === 1);
    }
    get firstChild() {
      return this.childNodes[0] || null;
    }
    get lastChild() {
      return this.childNodes.at(-1) || null;
    }
    get parentElement() {
      return this.parentNode;
    }
    get ownerDocument() {
      return document;
    }
    get id() {
      return this.getAttribute("id") || "";
    }
    set id(x) {
      this.setAttribute("id", x);
    }
    get className() {
      return this.getAttribute("class") || "";
    }
    set className(x) {
      this.setAttribute("class", x);
    }
    get classList() {
      const n = this;
      return {
        contains: (x) => n.className.split(/\s+/).includes(x),
        add: (...x) => (n.className += " " + x.join(" ")),
        remove: (x) =>
          (n.className = n.className
            .split(/\s+/)
            .filter((a) => a !== x)
            .join(" ")),
      };
    }
    get dataset() {
      return Object.fromEntries(
        Object.entries(this.attrs)
          .filter(([a]) => a.startsWith("data-"))
          .map(([a, b]) => [
            a.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase()),
            b,
          ]),
      );
    }
    getAttribute(k) {
      return this.attrs[String(k).toLowerCase()] ?? null;
    }
    hasAttribute(k) {
      return this.getAttribute(k) !== null;
    }
    setAttribute(k, v) {
      this.attrs[String(k).toLowerCase()] = String(v);
      if (k === "aria-label" || k === "alt") dirty(this);
    }
    removeAttribute(k) {
      delete this.attrs[String(k).toLowerCase()];
    }
    get textContent() {
      return this.nodeType === 3
        ? this._t
        : this.childNodes.map((n) => n.textContent).join("");
    }
    set textContent(t) {
      if (this.nodeType === 3) {
        this._t = String(t);
        dirty(this);
      } else this.replaceChildren(String(t ?? ""));
    }
    get innerText() {
      return this.textContent;
    }
    set innerText(t) {
      this.textContent = t;
    }
    get innerHTML() {
      return this.childNodes.map((c) => c.outerHTML).join("");
    }
    get outerHTML() {
      return this.nodeType === 3
        ? this._t
        : "<" + this.tagName + ">" + this.innerHTML + "</" + this.tagName + ">";
    }
    set innerHTML(t) {
      this.replaceChildren();
      let n = this;
      for (const token of String(t).match(/<[^>]*>|[^<]+/g) || []) {
        if (token.startsWith("</")) {
          if (n !== this) n = n.parentNode;
          continue;
        }
        const m = token.match(/^<([\w-]+)/);
        if (m) {
          const child = new Node(m[1]);
          for (const a of token.matchAll(
            /\s([\w-]+)(?:="([^"]*)"|='([^']*)'|=([^\s>]+))?/g,
          ))
            child.setAttribute(a[1], a[2] ?? a[3] ?? a[4] ?? "");
          n.appendChild(child);
          if (
            !/^(BR|HR|IMG|INPUT|META|LINK)$/.test(child.tagName) &&
            !token.endsWith("/>")
          )
            n = child;
        } else if (!token.startsWith("<")) n.append(decode(token));
      }
      dirty(this);
    }
    insertBefore(c, b) {
      if (!(c instanceof Node) || c.contains(this))
        throw TypeError("invalid child");
      c.remove();
      const i = b ? this.childNodes.indexOf(b) : -1;
      if (i < 0) this.childNodes.push(c);
      else this.childNodes.splice(i, 0, c);
      c.parentNode = this;
      dirty(c);
      return c;
    }
    appendChild(c) {
      return this.insertBefore(c, null);
    }
    append(...xs) {
      for (const x of xs)
        this.appendChild(x instanceof Node ? x : new Node("", String(x)));
    }
    removeChild(c) {
      const k = this.childNodes.indexOf(c);
      if (k < 0) throw Error("missing child");
      this.childNodes.splice(k, 1);
      c.parentNode = null;
      return c;
    }
    remove() {
      this.parentNode?.removeChild(this);
    }
    replaceChildren(...xs) {
      for (const c of this.childNodes) c.parentNode = null;
      this.childNodes = [];
      this.append(...xs);
      dirty(this);
    }
    contains(c) {
      for (let n = c; n; n = n.parentNode) if (n === this) return true;
      return false;
    }
    querySelectorAll(sel) {
      const result = [],
        paths = String(sel)
          .split(",")
          .map((p) => p.trim().split(/\s+/));
      const visit = (n) => {
        for (const child of n.children) {
          if (paths.some((path) => chain(child, path))) result.push(child);
          visit(child);
        }
      };
      visit(this);
      return result;
    }
    querySelector(s) {
      return this.querySelectorAll(s)[0] || null;
    }
    getElementsByTagName(s) {
      return this.querySelectorAll(s);
    }
    getElementsByClassName(s) {
      return this.querySelectorAll("." + s);
    }
    getElementById(s) {
      return this.querySelector("#" + s);
    }
  }
  Object.assign(Node.prototype, {
    addEventListener,
    dispatchEvent,
    removeEventListener() {},
  });
  const doc = new Node("document");
  doc.nodeType = 9;
  const index = [doc];
  for (const [parent, tag, attrs, t] of nodes) {
    const n = new Node(tag, t);
    Object.assign(n.attrs, attrs);
    index[parent].appendChild(n);
    index.push(n);
  }
  doc.documentElement = doc.querySelector("html") || doc;
  doc.head =
    doc.querySelector("head") ||
    doc.documentElement.appendChild(new Node("head"));
  doc.body = doc.querySelector("body") || doc.documentElement;
  doc.title = doc.querySelector("title")?.textContent || "";
  const originalTitle = doc.title;
  Object.assign(doc, {
    createElement: (t) => new Node(t),
    createElementNS: (_, t) => new Node(t),
    createTextNode: (t) => new Node("", String(t)),
    createDocumentFragment: () => new Node("fragment"),
    readyState: "loading",
    location: url,
    defaultView: globalThis,
    write(t) {
      const c = new Node("span");
      c.innerHTML = t;
      doc.body.appendChild(c);
    },
    writeln(t) {
      doc.write(t + "\n");
    },
  });
  const schedule = (f, delay, ...args) => {
    if (
      typeof f === "function" &&
      pending.length < 64 &&
      !(Number(delay) > 250)
    )
      pending.push(() => f(...args));
    return pending.length;
  };
  Object.assign(globalThis, {
    window: globalThis,
    self: globalThis,
    document: doc,
    Node,
    Element: Node,
    HTMLElement: Node,
    location: url,
    addEventListener,
    dispatchEvent,
    removeEventListener() {},
    setTimeout: schedule,
    requestAnimationFrame: (f) => schedule(f, 0, 0),
    clearTimeout() {},
    queueMicrotask: (f) => Promise.resolve().then(f),
    console: { log() {}, warn() {}, error() {}, info() {}, debug() {} },
    navigator: { language: "en-US", userAgent: "RelayReader" },
    performance: { now: () => Date.now() },
  });
  active = true;
  const visible = (n) =>
    !blocked.test(n.tagName) &&
    !n.hasAttribute("hidden") &&
    n.getAttribute("aria-hidden") !== "true" &&
    n.style.display !== "none" &&
    !/display\s*:\s*none|visibility\s*:\s*hidden/i.test(
      n.getAttribute("style") || "",
    );
  function text(n, out) {
    if (!visible(n) || out.length >= 2000) return;
    if (n.nodeType === 3) out.push(n.textContent);
    else {
      const label = n.getAttribute("aria-label") || n.getAttribute("alt");
      if (label) out.push(label);
      for (const c of n.childNodes) text(c, out);
    }
  }
  const expose = (name, value) =>
    Object.defineProperty(globalThis, name, { value });
  expose("__ready", () => {
    doc.readyState = "interactive";
    doc.dispatchEvent({ type: "DOMContentLoaded" });
    globalThis.dispatchEvent({ type: "DOMContentLoaded" });
    doc.readyState = "complete";
    globalThis.dispatchEvent({ type: "load" });
  });
  expose("__tick", () => {
    for (const f of pending.splice(0, 32))
      try {
        f();
      } catch {}
  });
  expose("__collect", () => {
    const dom = [],
      state = [];
    let budget = 56000;
    const push = (list, s) => {
      if (
        typeof s === "string" &&
        s.trim() &&
        s.length < 12000 &&
        budget >= s.length
      ) {
        budget -= s.length;
        list.push(s);
      }
    };
    if (doc.title !== originalTitle) push(dom, doc.title);
    outer: for (const n of changed) {
      if (!doc.contains(n)) continue;
      for (let p = n.parentNode; p; p = p.parentNode)
        if (!visible(p) || changed.has(p)) continue outer;
      const out = [];
      text(n, out);
      push(dom, out.join(" "));
    }
    const seen = new Set();
    function visit(v, d = 0) {
      if (
        !v ||
        typeof v !== "object" ||
        d > 22 ||
        seen.size > 7500 ||
        seen.has(v) ||
        budget < 1
      )
        return;
      seen.add(v);
      if (Array.isArray(v)) {
        for (const a of v) visit(a, d + 1);
        return;
      }
      for (const [k, a] of Object.entries(v)) {
        if (
          /auth|session|token|key|tracking|cookie|profile|userData|viewer|config|account|^env$/i.test(
            k,
          )
        )
          continue;
        if (
          /^(children|title|text|caption|aria-label|alt|heading|label|displayName|description|headline|shortDescription|name|buttonText|planName|priceText|simpleText)$/i.test(
            k,
          ) &&
          typeof a === "string" &&
          a.length <= 900 &&
          !/https?:|@|[<>{}]|^\$/.test(a)
        )
          push(state, a);
        else visit(a, d + 1);
      }
    }
    for (const k of [
      "__INITIAL_STATE__",
      "__PRELOADED_STATE__",
      "__NUXT__",
      "__APOLLO_STATE__",
      "ytInitialData",
      "__NEXT_DATA__",
    ])
      visit(globalThis[k]);
    if (Array.isArray(globalThis.__next_f)) {
      const flight = globalThis.__next_f
        .filter((x) => x && x[0] === 1 && typeof x[1] === "string")
        .map((x) => x[1])
        .join("");
      for (const line of flight.split("\n"))
        try {
          visit(JSON.parse(line.slice(line.indexOf(":") + 1)));
        } catch {}
    }
    return JSON.stringify({ dom, state });
  });
})();
