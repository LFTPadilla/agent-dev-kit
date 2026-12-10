/* Element picker for Ask. The proxy serves this file only when review.json has an ask block.
   The outline label is text. This file never assigns model text or page text to innerHTML. */
(function () {
  var active = false;
  var pickCb = null;
  var cancelCb = null;
  var hooks = null;
  var last = null;
  var modeObs = new MutationObserver(function () {
    if (active && commentOn()) cancel();
  });

  var box = document.createElement('div');
  box.className = 'ask-pick-box';
  box.setAttribute('aria-hidden', 'true');
  box.style.cssText = 'display:none;position:fixed;z-index:2147481000;pointer-events:none;box-sizing:border-box;border:2px solid #2563eb;background:rgba(37,99,235,.12)';
  var label = document.createElement('div');
  label.style.cssText = 'position:absolute;left:0;top:0;transform:translateY(-100%);max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:2px 6px;background:#1e3a8a;color:#fff;font:12px system-ui,sans-serif';
  box.appendChild(label);
  document.documentElement.appendChild(box);

  function clip(text, max) {
    var s = String(text || '').replace(/\s+/g, ' ').trim();
    return s.length > max ? s.slice(0, max) : s;
  }

  function frameEl() {
    return document.getElementById('cmt-frame');
  }

  function frameDoc() {
    var frame = frameEl();
    try { return frame && frame.contentDocument; } catch (e) { return null; }
  }

  function commentOn() {
    if (document.documentElement.classList.contains('cmt-on')) return true;
    var doc = frameDoc();
    return !!(doc && doc.documentElement && doc.documentElement.classList.contains('cmt-on'));
  }

  function isPassword(el) {
    return !!(el && el.nodeType === 1 && el.tagName === 'INPUT' && (el.getAttribute('type') || '').toLowerCase() === 'password');
  }

  function plain(el) {
    if (!el || el.nodeType !== 1) return '';
    if (isPassword(el)) return '';
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return el.value || '';
    return el.innerText || el.textContent || '';
  }

  function cssIdent(s) {
    if (window.CSS && CSS.escape) return CSS.escape(s);
    return /^[A-Za-z][\w-]*$/.test(s) ? s : '';
  }

  function quoteAttr(s) {
    return String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  }

  function shortSel(el) {
    var id = el.id && cssIdent(el.id);
    if (id) return '#' + id;
    var tested = el.getAttribute('data-testid');
    if (tested) return '[data-testid="' + quoteAttr(tested) + '"]';
    var named = el.getAttribute('aria-label');
    if (named && named.trim()) return el.tagName.toLowerCase() + '[aria-label="' + quoteAttr(named.trim()) + '"]';
    return '';
  }

  function selectorOf(el) {
    var own = shortSel(el);
    if (own) return own.slice(0, 300);
    var parts = [];
    var node = el;
    var doc = el.ownerDocument;
    for (var i = 0; node && node.nodeType === 1 && node !== doc.body && i < 5; i++) {
      var bit = shortSel(node);
      if (bit.charAt(0) === '#') {
        parts.unshift(bit);
        break;
      }
      var tag = node.tagName.toLowerCase();
      var parent = node.parentElement;
      if (parent) {
        var count = 0;
        var index = 0;
        for (var child = parent.firstElementChild; child; child = child.nextElementSibling) {
          if (child.tagName === node.tagName) {
            count += 1;
            if (child === node) index = count;
          }
        }
        if (count > 1) tag += ':nth-of-type(' + index + ')';
      }
      parts.unshift(tag);
      node = node.parentElement;
    }
    return parts.join(' > ').slice(0, 300);
  }

  function accName(el) {
    var doc = el.ownerDocument;
    var by = el.getAttribute('aria-labelledby');
    if (by) {
      var bits = [];
      by.split(/\s+/).forEach(function (id) {
        if (!id) return;
        var node = doc.getElementById(id);
        if (node) bits.push(plain(node));
      });
      var joined = clip(bits.join(' '), 300);
      if (joined) return joined;
    }
    var aria = el.getAttribute('aria-label');
    if (aria && aria.trim()) return clip(aria, 300);
    if (el.id) {
      var ident = cssIdent(el.id);
      if (ident) {
        var lab = null;
        try { lab = doc.querySelector('label[for="' + ident + '"]'); } catch (e) { lab = null; }
        if (lab) return clip(plain(lab), 300);
      }
    }
    if (!isPassword(el) && el.labels && el.labels.length) return clip(plain(el.labels[0]), 300);
    var alt = el.getAttribute('alt');
    if (alt && alt.trim()) return clip(alt, 300);
    if (!isPassword(el)) {
      var vis = clip(plain(el), 300);
      if (vis) return vis;
    }
    var title = el.getAttribute('title');
    return title && title.trim() ? clip(title, 300) : '';
  }

  function roleOf(el) {
    var role = el.getAttribute('role');
    if (role && role.trim()) return clip(role, 80);
    var tag = el.tagName.toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'input') {
      var kind = (el.getAttribute('type') || 'text').toLowerCase();
      if (kind === 'checkbox' || kind === 'radio' || kind === 'password') return kind;
      return 'textbox';
    }
    if (/^h[1-6]$/.test(tag)) return 'heading';
    return '';
  }

  function isHeading(el) {
    return /^H[1-6]$/.test(el.tagName) || el.getAttribute('role') === 'heading';
  }

  function isRow(el) {
    return el.tagName === 'TR' || el.getAttribute('role') === 'row';
  }

  function isCard(el) {
    if (el.tagName === 'ARTICLE' || el.getAttribute('role') === 'article') return true;
    var cls = el.getAttribute('class') || '';
    return /(^|\s)[\w-]*card[\w-]*(\s|$)/i.test(cls);
  }

  function nearbyOf(el) {
    var node = el.parentElement;
    while (node && node.nodeType === 1 && node.tagName !== 'BODY') {
      if (isHeading(node) || isRow(node) || isCard(node)) return clip(plain(node), 300);
      if (node.tagName === 'SECTION' || node.getAttribute('role') === 'region') {
        for (var i = 0; i < node.children.length; i++) {
          if (isHeading(node.children[i])) return clip(plain(node.children[i]), 300);
        }
      }
      node = node.parentElement;
    }
    return '';
  }

  function screenOf() {
    var frame = frameEl();
    try {
      var loc = frame && frame.contentWindow && frame.contentWindow.location;
      if (loc && loc.protocol !== 'about:') {
        var path = loc.pathname + (/^#\//.test(loc.hash) ? loc.hash : '');
        return ('path:' + path).slice(0, 300);
      }
    } catch (e) { /* the iframe is not readable yet */ }
    var hash = /[#&]screen=([^&]+)/.exec(location.hash || '');
    if (hash) return decodeURIComponent(hash[1]).slice(0, 300);
    return 'main';
  }

  function contextOf(el) {
    var name = accName(el);
    return {
      screen: screenOf(),
      selector: selectorOf(el),
      tag: el.tagName.toLowerCase(),
      role: roleOf(el),
      name: name,
      text: clip(plain(el), 300),
      nearby: nearbyOf(el)
    };
  }

  function hide() {
    last = null;
    box.style.display = 'none';
    label.textContent = '';
  }

  function draw(el) {
    var frame = frameEl();
    if (!frame || !el || !el.getBoundingClientRect) return hide();
    var fr = frame.getBoundingClientRect();
    var r = el.getBoundingClientRect();
    var name = accName(el);
    last = el;
    label.textContent = el.tagName.toLowerCase() + ' "' + name + '"';
    box.style.display = 'block';
    box.style.left = (fr.left + r.left) + 'px';
    box.style.top = (fr.top + r.top) + 'px';
    box.style.width = Math.max(0, r.width) + 'px';
    box.style.height = Math.max(0, r.height) + 'px';
  }

  function eventEl(t) {
    if (!t) return null;
    if (t.nodeType === 1) return t;
    return t.parentElement;
  }

  function onMove(e) {
    if (!active) return;
    var el = eventEl(e.target);
    if (!el) return hide();
    draw(el);
  }

  function onScroll() {
    if (!active) return;
    if (last && last.isConnected) draw(last);
    else hide();
  }

  function blockPress(e) {
    if (!active) return;
    e.preventDefault();
    e.stopPropagation();
    e.stopImmediatePropagation();
  }

  function onClick(e) {
    if (!active) return;
    if (commentOn()) return cancel();
    var el = eventEl(e.target);
    if (!el) return;
    blockPress(e);
    var ctx = contextOf(el);
    var fn = pickCb;
    stop();
    if (fn) fn(ctx);
  }

  function onPointerUp(e) {
    if (!active) return;
    blockPress(e);
    if (commentOn()) return cancel();
    var el = eventEl(e.target);
    if (!el) return;
    var ctx = contextOf(el);
    var fn = pickCb;
    var win = hooks && hooks.win;
    function swallow(ev) {
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      if (win) win.removeEventListener('click', swallow, true);
    }
    if (win) win.addEventListener('click', swallow, true);
    stop();
    if (fn) fn(ctx);
  }

  function onKey(e) {
    if (!active || e.key !== 'Escape') return;
    cancel();
  }

  function detachFrame() {
    if (!hooks) return;
    hooks.win.removeEventListener('pointerdown', blockPress, true);
    hooks.win.removeEventListener('mousedown', blockPress, true);
    hooks.win.removeEventListener('mouseup', blockPress, true);
    hooks.win.removeEventListener('pointerup', onPointerUp, true);
    hooks.win.removeEventListener('mousemove', onMove, true);
    hooks.win.removeEventListener('click', onClick, true);
    hooks.win.removeEventListener('keydown', onKey, true);
    hooks.win.removeEventListener('scroll', onScroll, true);
    try { hooks.doc.documentElement.classList.remove('ask-pick'); } catch (e) { /* the document is gone */ }
    if (hooks.style && hooks.style.parentNode) hooks.style.parentNode.removeChild(hooks.style);
    hooks = null;
  }

  function attach(doc) {
    detachFrame();
    var win = doc.defaultView;
    if (!win || !doc.documentElement) return;
    var style = doc.createElement('style');
    style.textContent = 'html.ask-pick, html.ask-pick * { cursor: crosshair !important; }';
    (doc.head || doc.documentElement).appendChild(style);
    doc.documentElement.classList.add('ask-pick');
    win.addEventListener('pointerdown', blockPress, true);
    win.addEventListener('mousedown', blockPress, true);
    win.addEventListener('mouseup', blockPress, true);
    win.addEventListener('pointerup', onPointerUp, true);
    win.addEventListener('mousemove', onMove, true);
    win.addEventListener('click', onClick, true);
    win.addEventListener('keydown', onKey, true);
    win.addEventListener('scroll', onScroll, true);
    hooks = { win: win, doc: doc, style: style };
  }

  function onFrameLoad() {
    if (!active) return;
    if (commentOn()) return cancel();
    var doc = frameDoc();
    if (doc) attach(doc);
  }

  function stop() {
    active = false;
    pickCb = null;
    cancelCb = null;
    hide();
    detachFrame();
    modeObs.disconnect();
    window.removeEventListener('keydown', onKey, true);
    var frame = frameEl();
    if (frame) frame.removeEventListener('load', onFrameLoad);
  }

  function cancel() {
    var fn = cancelCb;
    stop();
    if (fn) fn();
  }

  function start(opts) {
    opts = opts || {};
    if (commentOn()) {
      if (typeof opts.onCancel === 'function') opts.onCancel();
      return;
    }
    stop();
    var doc = frameDoc();
    if (!doc || !doc.documentElement) {
      if (typeof opts.onCancel === 'function') opts.onCancel();
      return;
    }
    active = true;
    pickCb = typeof opts.onPick === 'function' ? opts.onPick : null;
    cancelCb = typeof opts.onCancel === 'function' ? opts.onCancel : null;
    attach(doc);
    modeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    window.addEventListener('keydown', onKey, true);
    var frame = frameEl();
    if (frame) frame.addEventListener('load', onFrameLoad);
  }

  window.ReviewAskPick = { start: start, stop: stop };
})();
