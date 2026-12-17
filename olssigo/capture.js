(async () => {
const __o = __OLSSIGO_OPTIONS__;
const __g = { MAX_NODES: __o.max_nodes, MAX_HIDDEN_NODES: __o.max_hidden_nodes, SENSITIVE_QUERY: __o.sensitive_query };
const __off = [];
const __on = (type, listener) => { window.addEventListener(type, listener); __off.push([type, listener]); };
try {
(() => {
  'use strict';
  const MAX_TEXT = 300;

  function ownText(el) {
    let text = '';
    for (const child of el.childNodes) {
      if (child.nodeType === Node.TEXT_NODE) text += child.textContent + ' ';
    }
    return clipOwnText(text.replace(/\s+/g, ' ').trim());
  }

  function clipOwnText(text) {
    const whole = typeof text.toWellFormed === 'function' ? text.toWellFormed() : text;
    if (whole.length <= MAX_TEXT) return whole;
    const last = whole.charCodeAt(MAX_TEXT - 1);
    return whole.slice(0, last >= 0xD800 && last <= 0xDBFF ? MAX_TEXT - 1 : MAX_TEXT);
  }

  __g.OWN_TEXT = ownText;
})();
(() => {
  'use strict';
  const HREF = 1;
  const SRC = 2;
  const TEXT = 4;
  const PRESCAN_BYTES = 1024;
  const FNV_OFFSET = 0x811C9DC5;
  const FNV_PRIME = 0x01000193;
  const LOW16 = 0xFFFF;
  const DATA_URI = /^data:([^,;]*)/i;

  function fingerprint(text) {
    let h = FNV_OFFSET;
    for (let i = 0; i < text.length; i++) {
      h ^= text.charCodeAt(i);
      h = Math.imul(h, FNV_PRIME) >>> 0;
    }
    return ((h >>> 16) ^ (h & LOW16)) & LOW16;
  }

  function srcText(value) {
    const inline = DATA_URI.exec(value);
    return inline ? `data:${inline[1]}` : value;
  }

  const CHARSET_IN = /charset\s*=\s*["']?([^"';\s>]+)/i;
  const META_CHARSET = /<meta[^>]+charset\s*=\s*["']?([^"';\s/>]+)/i;

  function decoderFor(label) {
    if (!label) return null;
    try {
      return new TextDecoder(String(label).trim().toLowerCase());
    } catch (_) {
      return null;
    }
  }

  function decode(bytes, contentType) {
    const fromHeader = CHARSET_IN.exec(String(contentType || ''));
    let decoder = decoderFor(fromHeader && fromHeader[1]);
    if (!decoder) {
      const head = new TextDecoder('windows-1252').decode(bytes.subarray(0, PRESCAN_BYTES));
      const fromMeta = META_CHARSET.exec(head);
      decoder = decoderFor(fromMeta && fromMeta[1]);
      if (decoder && decoder.encoding.startsWith('utf-16')) decoder = null;
    }
    if (!decoder) decoder = new TextDecoder('utf-8');
    return { text: decoder.decode(bytes), charset: decoder.encoding };
  }

  function steps(text, shape) {
    const norm = String(text || '').replace(/\s+/g, ' ').trim();
    if (!norm || !shape) return null;
    const marks = [...norm].filter((c) => !/\s/u.test(c));
    const share = marks.filter((c) => /\p{Nd}/u.test(c)).length / marks.length;
    const digits = share === 0 ? 0 : share >= shape.digits_most_min ? 2 : 1;
    const size = marks.length <= shape.length_short_max ? 0 : marks.length <= shape.length_mid_max ? 1 : 2;
    return digits * 3 + size;
  }

  const typedIn = (el) => el.localName === 'textarea' || el.hasAttribute('contenteditable');

  function walkFrom(root, index, { maxElements = Infinity, shape }) {
    const own = __g.OWN_TEXT;
    const rows = [];
    let over = false;
    const walk = (el, parent, index) => {
      if (rows.length >= maxElements) { over = true; return; }
      const id = rows.length;
      const src = el.getAttribute('src');
      const text = typedIn(el) ? '' : own(el);
      let mark = 0;
      if (el.hasAttribute('href')) mark |= HREF;
      if (src) mark |= SRC;
      if (text) mark |= TEXT;
      rows.push([el.localName, el.getAttribute('class') || '', parent, index, mark,
                 text ? steps(text, shape) : null, src ? fingerprint(srcText(src)) : null]);
      const kids = el.children;
      for (let i = 0; i < kids.length && !over; i++) walk(kids[i], id, i);
    };
    walk(root, null, index);
    return over ? null : rows;
  }

  const placeOf = (el) => (el.parentElement ? Array.prototype.indexOf.call(el.parentElement.children, el) : 0);

  function walkDocument(doc, opts) {
    const body = doc.body || (doc.querySelector && doc.querySelector('body'));
    return body ? walkFrom(body, placeOf(body), opts) : [];
  }

  function walkRoot(el, opts) {
    return walkFrom(el, placeOf(el), opts);
  }

  function readRaw(bytes, contentType, { maxBytes = Infinity, maxElements = Infinity, shape } = {}) {
    const { text, charset } = decode(bytes, contentType);
    if (bytes.length > maxBytes) return { skeleton: null, oversize: true, bytes: bytes.length, charset, text, doc: null };
    const doc = new DOMParser().parseFromString(text, 'text/html');
    const skeleton = walkDocument(doc, { maxElements, shape });
    return { skeleton, oversize: skeleton === null, bytes: bytes.length, charset, text, doc };
  }

  __g.RAW_SKELETON = { readRaw, decode, walkDocument, walkRoot, fingerprint, steps };
})();
(() => {
  'use strict';

  const QUIET_MS = 500;

  const prev = __g.SETTLE;
  if (prev && prev.version === 2) {
    return prev.read();
  }

  let observer = null;
  let installedAt = 0;
  let lastChangeAt = 0;
  let mutations = 0;
  let churn = 0;

  function onMutations(records) {
    let moved = 0;
    for (const m of records) {
      const added = [...m.addedNodes].filter((n) => n.nodeType === 1);
      const removed = [...m.removedNodes].filter((n) => n.nodeType === 1);
      if (!added.length && !removed.length) continue;
      moved += added.length + removed.length;
    }
    if (!moved) return;
    mutations++;
    churn += moved;
    lastChangeAt = Date.now();
  }

  function reset() {
    if (observer) observer.disconnect();
    installedAt = lastChangeAt = Date.now();
    mutations = churn = 0;
    observer = new MutationObserver(onMutations);
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }

  function runningAnimations() {
    if (typeof document.getAnimations !== 'function') return 0;
    let n = 0;
    try {
      for (const a of document.getAnimations()) {
        if (a.playState !== 'running') continue;
        const t = a.effect && a.effect.getTiming ? a.effect.getTiming() : null;
        if (t && t.iterations === Infinity) continue;
        n++;
      }
    } catch { return 0; }
    return n;
  }

  function read() {
    const now = Date.now();
    const ready = document.readyState === 'complete';
    const fonts = !document.fonts || document.fonts.status === 'loaded';
    const anims = runningAnimations();
    const quietFor = now - lastChangeAt;
    return {
      ready, fonts, anims,
      quietFor,
      quietNeeded: QUIET_MS,
      mutations, churn,
      elements: document.getElementsByTagName('*').length,
      waited: now - installedAt,
      settled: ready && fonts && anims === 0 && quietFor >= QUIET_MS
    };
  }

  let stopped = false;

  function stop() {
    stopped = true;
    if (observer) observer.disconnect();
    observer = null;
  }

  __on('pagehide', stop);
  __on('pageshow', () => {
    if (stopped) { stopped = false; reset(); }
  });

  __g.SETTLE = { version: 2, reset, read, stop };
  reset();
  return read();
})();
const __t0 = Date.now();
let __settle = __g.SETTLE ? __g.SETTLE.read() : null;
while (__settle && !__settle.settled && Date.now() - __t0 < __o.wait_ms) {
  await new Promise((done) => setTimeout(done, __o.poll_ms));
  __settle = __g.SETTLE.read();
}
const __collect = () => (() => {
  'use strict';

  const MAX_NODES = Number.isInteger(__g.MAX_NODES) && __g.MAX_NODES > 0
    ? __g.MAX_NODES : 0;
  const MAX_HIDDEN_NODES = __g.MAX_HIDDEN_NODES || 10000;
  const SENSITIVE_QUERY = Array.isArray(__g.SENSITIVE_QUERY) ? __g.SENSITIVE_QUERY : [];
  const MAX_TEXT = 300;
  const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'META',
                             'LINK', 'HEAD', 'IFRAME']);
  const DATA_URI = /^data:([^,;]*)/i;

  const IMPLICIT_ROLE = {
    A: 'link', BUTTON: 'button', NAV: 'navigation', MAIN: 'main',
    HEADER: 'banner', FOOTER: 'contentinfo', ASIDE: 'complementary',
    ARTICLE: 'article', SECTION: 'region', UL: 'list', OL: 'list', LI: 'listitem',
    TABLE: 'table', IMG: 'img', H1: 'heading', H2: 'heading', H3: 'heading',
    H4: 'heading', H5: 'heading', H6: 'heading',
    FIGURE: 'figure',
  };

  const STYLE_INITIAL = {
    background_color: 'rgba(0, 0, 0, 0)', border_width_px: 0, line_height_px: null, text_align: 'start',
    font_style: 'normal', has_bg_image: false, z_index: 0, opacity: 1,
  };

  const nodes = [];
  let nextId = 0;
  let truncated = false;
  const hidden = [];
  const nodeIds = new WeakMap();
  const hiddenEls = [];
  const relNextShown = [];
  const relNextHidden = [];
  const isRelNext = (el) => el.tagName === 'A'
    && String(el.getAttribute('rel') || '').toLowerCase().split(/[\t\n\f\r ]+/).includes('next');

  const scrollX = window.scrollX || 0;
  const scrollY = window.scrollY || 0;

  const BOXLESS_OK = new Set(['IMG', 'PICTURE', 'SVG', 'VIDEO', 'IFRAME',
                              'INPUT', 'BUTTON', 'SELECT', 'TEXTAREA', 'CANVAS']);

  function isVisible(rect, cs, el) {
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    if (parseFloat(cs.opacity) === 0) return false;
    if (rect.width > 1 && rect.height > 1) return true;
    if (BOXLESS_OK.has(el.tagName)) return true;
    const bg = cs.backgroundImage;
    if (bg && bg !== 'none' && bg.indexOf('url(') !== -1) return true;
    return (el.textContent || '').trim().length > 0
        || Array.prototype.some.call(el.children, (c) => !SKIP_TAGS.has(c.tagName));
  }

  function ownText(el) {
    let text = '';
    for (const child of el.childNodes) {
      if (child.nodeType === Node.TEXT_NODE) text += child.textContent + ' ';
    }
    return clipOwnText(text.replace(/\s+/g, ' ').trim());
  }

  function clipOwnText(text) {
    const whole = typeof text.toWellFormed === 'function' ? text.toWellFormed() : text;
    if (whole.length <= MAX_TEXT) return whole;
    const last = whole.charCodeAt(MAX_TEXT - 1);
    return whole.slice(0, last >= 0xD800 && last <= 0xDBFF ? MAX_TEXT - 1 : MAX_TEXT);
  }

  function attr(el, name) {
    const value = el.getAttribute(name);
    return value === null || value === '' ? null : value;
  }

  function sensitiveName(name) {
    const lower = String(name || '').toLowerCase();
    return SENSITIVE_QUERY.includes(lower) || lower.split(/[^a-z0-9]+/).some((part) => SENSITIVE_QUERY.includes(part));
  }

  function quietParams(text) {
    const params = [...new URLSearchParams(text)];
    const kept = params.filter(([name]) => !sensitiveName(name));
    return kept.length === params.length ? null : new URLSearchParams(kept).toString();
  }

  function quietUrl(value) {
    if (!value || !SENSITIVE_QUERY.length) return value;
    const hashAt = value.indexOf('#');
    let head = hashAt === -1 ? value : value.slice(0, hashAt);
    let hash = hashAt === -1 ? null : value.slice(hashAt + 1);
    const queryAt = head.indexOf('?');
    let changed = false;
    if (queryAt !== -1) {
      const query = quietParams(head.slice(queryAt + 1));
      if (query !== null) {
        head = head.slice(0, queryAt) + (query ? `?${query}` : '');
        changed = true;
      }
    }
    if (hash !== null && hash.includes('=')) {
      const frag = quietParams(hash);
      if (frag !== null) {
        hash = frag;
        changed = true;
      }
    }
    if (!changed) return value;
    return hash ? `${head}#${hash}` : head;
  }

  function srcOf(el) {
    const value = attr(el, 'src');
    const inline = value && DATA_URI.exec(value);
    return inline ? `data:${inline[1]}` : quietUrl(value);
  }

  function typedIn(el) {
    return el.tagName === 'TEXTAREA' || el.isContentEditable === true;
  }

  function styleOf(cs) {
    const style = {
      font_size_px: parseFloat(cs.fontSize) || null,
      font_weight: cs.fontWeight || null,
      position: cs.position || null,
      cursor: cs.cursor || null,
      overflow_x: cs.overflowX || null,
      overflow_y: cs.overflowY || null,
      border_radius_px: parseFloat(cs.borderRadius) || null,
      box_shadow: cs.boxShadow && cs.boxShadow !== 'none' ? cs.boxShadow : null,
      text_decoration_line: cs.textDecorationLine || null,
      color: cs.color || null,
    };
    const bg = cs.backgroundImage;
    const opacity = parseFloat(cs.opacity);
    const more = {
      background_color: cs.backgroundColor,
      border_width_px: parseFloat(cs.borderWidth) || 0,
      line_height_px: cs.lineHeight === 'normal' ? null : (parseFloat(cs.lineHeight) || null),
      text_align: cs.textAlign,
      font_style: cs.fontStyle,
      has_bg_image: !!bg && bg !== 'none' && bg.indexOf('url(') !== -1,
      z_index: cs.zIndex === 'auto' ? 0 : (parseInt(cs.zIndex, 10) || 0),
      opacity: Number.isFinite(opacity) ? opacity : 1,
    };
    for (const key of Object.keys(more)) {
      const value = more[key];
      if (value !== undefined && value !== '' && value !== STYLE_INITIAL[key]) style[key] = value;
    }
    return style;
  }

  function collect(el, parentId, childIndex, siblingCount) {
    if (nodes.length >= MAX_NODES) { truncated = true; return; }
    if (SKIP_TAGS.has(el.tagName)) return;

    const rect = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (!isVisible(rect, cs, el)) {
      if (parentId !== null) stub(el, { visible: parentId }, childIndex, siblingCount);
      return;
    }

    const id = nextId++;
    nodeIds.set(el, id);
    if (isRelNext(el)) relNextShown.push(id);

    nodes.push({
      id,
      tag: el.tagName.toLowerCase(),
      parent_id: parentId,
      class_list: Array.from(el.classList).slice(0, 12),
      text: typedIn(el) ? '' : ownText(el),

      dom_child_index: childIndex,
      dom_sibling_count: siblingCount,

      x: Math.round(rect.x + scrollX),
      y: Math.round(rect.y + scrollY),
      w: Math.round(rect.width),
      h: Math.round(rect.height),

      href: el.tagName === 'A' ? quietUrl(attr(el, 'href')) : null,
      src: srcOf(el),
      alt: attr(el, 'alt'),
      placeholder: attr(el, 'placeholder'),
      datetime: attr(el, 'datetime'),
      title: attr(el, 'title'),
      value: null,
      has_value: el.value != null && el.value !== '',

      role: attr(el, 'role') || IMPLICIT_ROLE[el.tagName] || null,
      aria_label: attr(el, 'aria-label'),
      aria_hidden: el.getAttribute('aria-hidden') === 'true',

      clickable: el.tagName === 'A' || el.tagName === 'BUTTON'
              || attr(el, 'onclick') !== null
              || attr(el, 'data-href') !== null
              || attr(el, 'data-url') !== null
              || attr(el, 'data-link') !== null
              || attr(el, 'routerlink') !== null
              || attr(el, 'to') !== null
              || el.getAttribute('role') === 'link'
              || el.getAttribute('role') === 'button',

      style: styleOf(cs),
    });

    const children = el.children;
    const count = children.length;
    for (let i = 0; i < count; i++) {
      collect(children[i], id, i, count);
      if (nodes.length >= MAX_NODES) { truncated = true; break; }
    }
  }

  const VALUE_HREF = 1;
  const VALUE_SRC = 2;
  const VALUE_TEXT = 4;

  function valueFlags(el) {
    return (el.hasAttribute('href') ? VALUE_HREF : 0)
      | (attr(el, 'src') !== null ? VALUE_SRC : 0)
      | (!typedIn(el) && ownText(el) ? VALUE_TEXT : 0);
  }

  function stub(el, parent, childIndex, siblingCount) {
    if (hidden.length >= MAX_HIDDEN_NODES || SKIP_TAGS.has(el.tagName)) return;
    const tmp = hidden.length;
    if (isRelNext(el)) relNextHidden.push(tmp);
    hiddenEls.push(el);
    hidden.push({
      tmp,
      parent,
      tag: el.tagName.toLowerCase(),
      class_list: Array.from(el.classList).slice(0, 12),
      dom_child_index: childIndex,
      dom_sibling_count: siblingCount,
      value_flags: valueFlags(el),
    });
    const children = el.children;
    const count = children.length;
    for (let i = 0; i < count; i++) stub(children[i], { hidden: tmp }, i, count);
  }

  function navigationStatus() {
    try {
      const nav = performance.getEntriesByType('navigation')[0];
      return nav && nav.responseStatus ? nav.responseStatus : null;
    } catch (_) {
      return null;
    }
  }

  const body = document.body;
  collect(body, null, body.parentElement
    ? Array.prototype.indexOf.call(body.parentElement.children, body) : 0,
  body.parentElement ? body.parentElement.children.length : 1);
  hiddenEls.forEach((el, tmp) => nodeIds.set(el, nextId + tmp));
  __g.NODE_IDS = nodeIds;

  return {
    url: location.href,
    title: document.title,
    collected_at: new Date().toISOString(),
    viewport: { width: window.innerWidth, height: window.innerHeight },
    locale: Array.from(navigator.languages || []),
    charset: document.characterSet || null,
    status: navigationStatus(),
    scroll: { x: scrollX, y: scrollY },
    node_count: nodes.length,
    element_count: document.body ? document.body.getElementsByTagName('*').length + 1 : null,
    truncated,
    nodes,
    hidden_nodes: hidden.map((h) => ({
      id: nextId + h.tmp,
      tag: h.tag,
      parent_id: 'visible' in h.parent ? h.parent.visible : nextId + h.parent.hidden,
      class_list: h.class_list,
      dom_child_index: h.dom_child_index,
      dom_sibling_count: h.dom_sibling_count,
      value_flags: h.value_flags,
    })),
    rel_next: [...relNextShown, ...relNextHidden.map((tmp) => nextId + tmp)],
  };
})();
const __c = __collect();
let __raw = null;
if (__o.raw) {
  const __ctl = new AbortController();
  const __timer = setTimeout(() => __ctl.abort(), __o.raw.timeout_ms);
  try {
    const __res = await fetch(location.href, { credentials: 'omit', cache: 'no-store', redirect: 'follow', signal: __ctl.signal });
    const __read = __g.RAW_SKELETON.readRaw(new Uint8Array(await __res.arrayBuffer()), __res.headers.get('content-type'),
      { maxBytes: __o.raw.max_bytes, maxElements: __o.raw.max_elements, shape: __o.raw.shape });
    __raw = { status: __res.status, skeleton: __read.skeleton, oversize: __read.oversize === true };
  } catch (e) {
    __raw = { status: null, skeleton: null, oversize: false };
  } finally {
    clearTimeout(__timer);
  }
}
return {
  version: 2,
  url: location.href,
  status: __c.status === undefined ? null : __c.status,
  viewport: __c.viewport,
  languages: Array.from(navigator.languages || []),
  charset: __c.charset,
  settled: !!(__settle && __settle.settled),
  truncated: __c.truncated,
  node_count: __c.node_count,
  element_count: __c.element_count === undefined ? null : __c.element_count,
  nodes: __c.nodes,
  hidden_nodes: __c.hidden_nodes,
  rel_next: Array.isArray(__c.rel_next) ? __c.rel_next : [],
  scroll: __c.scroll,
  html: '<!doctype html>\n' + document.documentElement.outerHTML,
  raw: __raw,
};
} finally {
  if (__g.SETTLE) __g.SETTLE.stop();
  for (const [type, listener] of __off) window.removeEventListener(type, listener);
}
})()
