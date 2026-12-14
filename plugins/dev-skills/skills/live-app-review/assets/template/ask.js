/* Ask panel. The proxy serves this file only when review.json has an ask block.
   Model text is untrusted. md() escapes it before it adds tags. linkify() parses only that escaped HTML.
   deep-chat renders the answer. remarkable.html stays off. */
(function () {
  var cfg = {};
  try { cfg = JSON.parse(document.getElementById('cmt-config').textContent); } catch (e) { cfg = {}; }
  if (!cfg.ask) return;

  var chatId = '';
  var ctrl = null;
  var picked = null;
  var epoch = 0;
  var chat = null;
  var FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';

  function el(tag, attrs, parent) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') node.textContent = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    if (parent) parent.appendChild(node);
    return node;
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function inline(escaped) {
    var parts = escaped.split('`');
    var out = '';
    for (var i = 0; i < parts.length; i++) {
      if (i % 2 === 1 && i !== parts.length - 1) out += '<code>' + parts[i] + '</code>';
      else out += parts[i].replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    }
    return out;
  }

  function md(text) {
    var lines = String(text || '').split('\n');
    var html = '';
    var para = [];
    var list = [];
    function flushPara() {
      if (!para.length) return;
      html += '<p>' + inline(esc(para.join('\n')).replace(/\n/g, '<br>')) + '</p>';
      para = [];
    }
    function flushList() {
      if (!list.length) return;
      html += '<ul>' + list.map(function (item) {
        return '<li>' + inline(esc(item)) + '</li>';
      }).join('') + '</ul>';
      list = [];
    }
    lines.forEach(function (line) {
      if (line.trim() === '') { flushPara(); flushList(); return; }
      if (line.indexOf('- ') === 0) { flushPara(); list.push(line.slice(2)); return; }
      flushList();
      para.push(line);
    });
    flushPara();
    flushList();
    return html;
  }

  function linkHits(text, rules) {
    var hits = [];
    rules.forEach(function (rule, n) {
      if (!rule || typeof rule.match !== 'string' || typeof rule.url !== 'string' || rule.url.indexOf('https://') !== 0) return;
      var re;
      try { re = new RegExp(rule.match, 'g'); } catch (e) { return; }
      var m;
      while ((m = re.exec(text)) !== null) {
        if (m[1] == null || m[0] === '') { re.lastIndex += 1; continue; }
        hits.push({ i: m.index, j: m.index + m[0].length, n: n, text: m[0], url: rule.url.replace('$1', encodeURIComponent(m[1])) });
        if (m.index === re.lastIndex) re.lastIndex += 1;
      }
    });
    hits.sort(function (a, b) { return a.i - b.i || a.n - b.n; });
    var out = [];
    var end = 0;
    hits.forEach(function (h) {
      if (h.i < end) return;
      out.push(h);
      end = h.j;
    });
    return out;
  }

  // html is the escaped Markdown render, not the model text.
  function linkify(html) {
    var rules = cfg.ask && cfg.ask.links;
    if (!rules || !rules.length) return html;
    var root = document.createElement('div');
    root.innerHTML = html;
    var skip = { CODE: 1, PRE: 1, A: 1 };
    function walk(node) {
      if (node.nodeType === 1) {
        if (skip[node.tagName]) return;
        var kids = [];
        for (var i = 0; i < node.childNodes.length; i++) kids.push(node.childNodes[i]);
        kids.forEach(walk);
        return;
      }
      if (node.nodeType !== 3 || !node.parentNode) return;
      var hits = linkHits(node.nodeValue, rules);
      if (!hits.length) return;
      var frag = document.createDocumentFragment();
      var at = 0;
      var value = node.nodeValue;
      hits.forEach(function (h) {
        if (h.i > at) frag.appendChild(document.createTextNode(value.slice(at, h.i)));
        var a = document.createElement('a');
        a.setAttribute('href', h.url);
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
        a.textContent = h.text;
        frag.appendChild(a);
        at = h.j;
      });
      if (at < value.length) frag.appendChild(document.createTextNode(value.slice(at)));
      node.parentNode.replaceChild(frag, node);
    }
    walk(root);
    return root.innerHTML;
  }

  function view(state) {
    var html = '';
    var n = state.steps.length;
    if (n) {
      var title = n === 1 ? '1 step' : n + ' steps';
      var items = state.steps.map(function (label) {
        return '<li>' + esc(label) + '</li>';
      }).join('');
      var now = state.running ? '<p class="ask-step-now">' + esc(state.steps[n - 1]) + '</p>' : '';
      html += '<div class="ask-steps"><details><summary>' + esc(title) + '</summary><ol>' + items + '</ol></details>' + now + '</div>';
    }
    if (state.segment) html += '<div class="ask-answer">' + linkify(md(state.segment)) + '</div>';
    if (state.error) html += '<p class="ask-error">' + esc(state.error) + '</p>';
    return html || '<div class="ask-answer"></div>';
  }

  function errorText(message) {
    if (message === 'The agent timed out.') return message;
    if (message === 'The agent failed.' || message === 'The agent stopped.') return 'The agent could not answer.';
    return 'Could not get the answer.';
  }

  function currentScreen() {
    var frame = document.getElementById('cmt-frame');
    try {
      var loc = frame && frame.contentWindow && frame.contentWindow.location;
      if (loc && loc.protocol !== 'about:') {
        var path = loc.pathname + (/^#\//.test(loc.hash) ? loc.hash : '');
        return ('path:' + path).slice(0, 64);
      }
    } catch (e) { /* the iframe is not readable yet */ }
    var hash = /[#&]screen=([^&]+)/.exec(location.hash || '');
    if (hash) return decodeURIComponent(hash[1]).slice(0, 300);
    var screens = cfg.frame && cfg.frame.screens;
    return screens && screens.length ? String(screens[0].id) : 'main';
  }

  var openBtn = el('button', { type: 'button', class: 'cmt-btn ask-btn', text: 'Ask' });
  openBtn.setAttribute('aria-expanded', 'false');
  var panel = el('aside', { class: 'ask-panel' });
  // deep-chat types inside a shadow root, so the review layer sees the host as the key target
  // and reads a typed "c" as its Comment shortcut. Keys typed in the panel stay in the panel.
  ['keydown', 'keyup', 'keypress'].forEach(function (type) {
    panel.addEventListener(type, function (e) { e.stopPropagation(); });
  });
  panel.setAttribute('aria-label', 'Ask');
  var head = el('div', { class: 'ask-head' }, panel);
  el('h2', { text: 'Ask' }, head);
  var tools = el('div', { class: 'ask-tools' }, head);
  var fresh = el('button', { type: 'button', text: 'New chat' }, tools);
  var close = el('button', { type: 'button', text: 'Close' }, tools);
  var context = el('div', { class: 'ask-context' }, panel);
  var pickBtn = el('button', { type: 'button', class: 'ask-pick' }, context);
  var ns = 'http://www.w3.org/2000/svg';
  var icon = document.createElementNS(ns, 'svg');
  icon.setAttribute('viewBox', '0 0 24 24');
  icon.setAttribute('width', '16');
  icon.setAttribute('height', '16');
  icon.setAttribute('aria-hidden', 'true');
  var ring = document.createElementNS(ns, 'circle');
  ring.setAttribute('cx', '12');
  ring.setAttribute('cy', '12');
  ring.setAttribute('r', '6.5');
  ring.setAttribute('fill', 'none');
  ring.setAttribute('stroke', 'currentColor');
  ring.setAttribute('stroke-width', '1.6');
  var hair = document.createElementNS(ns, 'path');
  hair.setAttribute('d', 'M12 2.5v4.2M12 17.3v4.2M2.5 12h4.2M17.3 12h4.2');
  hair.setAttribute('fill', 'none');
  hair.setAttribute('stroke', 'currentColor');
  hair.setAttribute('stroke-width', '1.6');
  hair.setAttribute('stroke-linecap', 'round');
  icon.appendChild(ring);
  icon.appendChild(hair);
  pickBtn.appendChild(icon);
  pickBtn.appendChild(document.createTextNode('Select element'));
  var chip = el('div', { class: 'ask-chip' }, context);
  chip.hidden = true;
  var chipText = el('span', {}, chip);
  var chipX = el('button', { type: 'button', class: 'ask-chip-x', text: '\u00d7' }, chip);
  chipX.setAttribute('aria-label', 'Remove element');
  var chatHost = el('div', { class: 'ask-chat' }, panel);
  document.body.appendChild(panel);

  function mountButton() {
    if (openBtn.isConnected) return true;
    var bar = document.querySelector('.cmt-bar');
    if (!bar) return false;
    var pageBtn = null;
    var nodes = bar.querySelectorAll('button');
    for (var i = 0; i < nodes.length; i++) {
      if ((nodes[i].textContent || '').trim() === 'Page comment' && nodes[i].parentNode === bar) {
        pageBtn = nodes[i];
        break;
      }
    }
    if (!pageBtn) return false;
    bar.insertBefore(openBtn, pageBtn.nextSibling);
    return true;
  }

  function watchButton() {
    if (mountButton()) return;
    var obs = new MutationObserver(function () {
      if (mountButton()) obs.disconnect();
    });
    obs.observe(document.body, { childList: true, subtree: true });
  }

  function placePanel() {
    var tabs = document.querySelector('cmt-tabs') || document.querySelector('.cmt-tabs');
    var bar = document.querySelector('.cmt-bar');
    var top = 0;
    var bottom = 0;
    if (tabs) top = Math.ceil(tabs.getBoundingClientRect().bottom);
    if (bar) bottom = Math.ceil(window.innerHeight - bar.getBoundingClientRect().top);
    if (top < 0) top = 0;
    if (bottom < 0) bottom = 0;
    panel.style.top = top + 'px';
    panel.style.bottom = bottom + 'px';
  }

  function setOpen(on) {
    if (on) placePanel();
    panel.classList.toggle('ask-on', on);
    openBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
  }

  watchButton();
  placePanel();
  window.addEventListener('resize', placePanel);

  openBtn.addEventListener('click', function () { setOpen(!panel.classList.contains('ask-on')); });
  close.addEventListener('click', function () { setOpen(false); });

  function showChip(ctx) {
    ctx.screen = currentScreen();
    // The proxy rejects an element over 2000 JSON characters. The long text fields get shorter first.
    while (JSON.stringify(ctx).length > 1900 && (ctx.nearby || ctx.text)) {
      if (ctx.nearby) ctx.nearby = ctx.nearby.slice(0, Math.floor(ctx.nearby.length / 2));
      else ctx.text = ctx.text.slice(0, Math.floor(ctx.text.length / 2));
    }
    picked = ctx;
    chipText.textContent = ctx.tag + ' "' + ctx.name + '"';
    chip.hidden = false;
  }

  function clearChip() {
    picked = null;
    chipText.textContent = '';
    chip.hidden = true;
  }

  pickBtn.addEventListener('click', function () {
    if (!window.ReviewAskPick) return;
    window.ReviewAskPick.start({ onPick: showChip, onCancel: function () {} });
  });
  chipX.addEventListener('click', function () { clearChip(); });

  function reviewerName() {
    try {
      var raw = localStorage.getItem('cmt:' + cfg.project + ':prefs');
      var prefs = raw ? JSON.parse(raw) : null;
      var name = prefs && prefs.name;
      return typeof name === 'string' ? name : '';
    } catch (e) {
      return '';
    }
  }

  function lastQuestion(body) {
    var list = body && body.messages;
    if (!list || !list.length) return '';
    var last = list[list.length - 1];
    return last && typeof last.text === 'string' ? last.text.trim() : '';
  }

  // deep-chat 2.5.1 throws in onResponse({ error }) when nothing has streamed yet, and then shows nothing.
  // The error goes into the answer bubble as normal HTML instead.
  function fail(signals, text, state) {
    state = state || { steps: [], segment: '' };
    state.running = false;
    state.error = text;
    var close = function () { signals.onClose(); };
    return signals.onResponse({ html: view(state), overwrite: true }).then(close, close);
  }

  function readEvents(reader, signals, state, mine) {
    var dec = new TextDecoder();
    var buf = '';
    function take(block) {
      if (mine !== epoch) return;
      var name = 'message';
      var data = '';
      block.split('\n').forEach(function (line) {
        if (line.indexOf('event:') === 0) name = line.slice(6).trim();
        else if (line.indexOf('data:') === 0) data += line.slice(5).trim();
      });
      if (!data) return;
      var payload = {};
      try { payload = JSON.parse(data); } catch (e) { return; }
      if (name === 'delta' && typeof payload.text === 'string') {
        state.segment += payload.text;
        state.running = false;
        return signals.onResponse({ html: view(state), overwrite: true });
      }
      if (name === 'step' && typeof payload.label === 'string') {
        state.steps.push(payload.label);
        state.segment = '';
        state.running = true;
        return signals.onResponse({ html: view(state), overwrite: true });
      }
      if (name === 'done' && typeof payload.chatId === 'string') {
        chatId = payload.chatId;
        state.running = false;
        if (!state.segment) return fail(signals, 'The agent returned no answer. Try again.', state);
        return signals.onResponse({ html: view(state), overwrite: true }).then(function () {
          if (mine === epoch) signals.onClose();
        });
      }
      if (name === 'error') {
        return fail(signals, errorText(payload.message), state);
      }
    }
    function pump() {
      return reader.read().then(function (r) {
        if (r.done || mine !== epoch) return;
        buf += dec.decode(r.value, { stream: true });
        var parts = buf.split('\n\n');
        buf = parts.pop();
        var chain = Promise.resolve();
        parts.forEach(function (block) {
          chain = chain.then(function () { return take(block); });
        });
        return chain.then(pump);
      });
    }
    return pump();
  }

  function handler(body, signals) {
    var question = lastQuestion(body);
    var mine = epoch;
    if (!question) {
      fail(signals, 'Type a question.');
      return;
    }
    var payload = { question: question, screen: currentScreen() };
    var author = reviewerName();
    if (author) payload.author = author;
    if (chatId) payload.chatId = chatId;
    if (picked) payload.element = picked;
    clearChip();
    var state = { steps: [], segment: '', running: false };
    ctrl = new AbortController();
    var signal = ctrl.signal;
    signals.stopClicked.listener = function () { ctrl.abort(); };
    fetch('./ask', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: signal
    }).then(function (res) {
      if (mine !== epoch || signal.aborted) return null;
      if (res.status === 429) {
        fail(signals, 'The agent is answering another question. Try again in a few seconds.');
        return null;
      }
      if (!res.ok || !res.body) {
        fail(signals, 'Could not send the question.');
        return null;
      }
      signals.onOpen();
      return readEvents(res.body.getReader(), signals, state, mine);
    }).catch(function (err) {
      if (mine !== epoch) return;
      if (err && err.name === 'AbortError') {
        signals.onClose();
        return;
      }
      fail(signals, 'Could not send the question.');
    });
  }

  function mountChat() {
    chat = document.createElement('deep-chat');
    chat.style.fontFamily = FONT;
    chat.style.width = '100%';
    chat.style.height = '100%';
    chat.style.border = 'none';
    chat.style.background = '#fff';
    chat.style.boxShadow = 'none';
    chat.introMessage = { text: 'Ask about this app: its screens, code, tickets, or pull requests. The agent answers in the language of your question.' };
    chat.textInput = {
      placeholder: { text: 'Ask about this screen or an element…', style: { color: '#71717a' } },
      styles: {
        container: { borderRadius: '12px', border: '1px solid #d4d4d8', boxShadow: 'none', width: '100%', backgroundColor: '#ffffff' },
        text: { color: '#18181b', fontSize: '14px' },
        focus: { border: '1px solid #155dfc' }
      }
    };
    chat.inputAreaStyle = { backgroundColor: '#ffffff', borderTop: '1px solid #e4e4e7' };
    chat.messageStyles = {
      default: {
        user: { bubble: { backgroundColor: '#e8efff', color: '#18181b', borderRadius: '12px' } }
      },
      html: {
        ai: { bubble: { backgroundColor: 'transparent', width: '100%', maxWidth: '100%', lineHeight: '1.5', padding: '2px 0' } }
      },
      intro: { bubble: { backgroundColor: 'transparent', color: '#3f3f46', maxWidth: '100%', width: '100%', lineHeight: '1.45' } }
    };
    chat.errorMessages = { displayServiceErrorMessages: true };
    chat.auxiliaryStyle = [
      '#text-input-container{width:calc(100% - 16px);border-radius:12px;border:1px solid #d4d4d8;box-shadow:none}',
      '.inside-end{inset-inline-end:8px;inset-block-end:7px}',
      '.input-button{background:#155dfc;border-radius:8px}','.input-button svg{filter:brightness(0) invert(1)}','#stop-icon{background:#fff}',
      '.user-message-text{background-color:#e8efff;color:#18181b}',
      '.html-message{width:100%;max-width:100%;background:transparent;line-height:1.5;padding:4px 2px}',
      '.html-message code,.ask-answer code{white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,monospace;font-size:13px;background:#f4f4f5;padding:0 4px;border-radius:4px}',
      '.ask-answer a{color:#1447e6;text-decoration:none}',
      '.ask-answer a:hover{text-decoration:underline}',
      '.ask-answer p{margin:0 0 .75em}',
      '.ask-answer ul{margin:0 0 .75em;padding-left:1.2em}',
      '.ask-steps{font-size:13px;color:#3f3f46;margin:0 0 8px}',
      '.ask-steps summary{cursor:pointer;color:#1447e6}',
      '.ask-steps ol{margin:6px 0 0;padding-left:1.2em}',
      '.ask-step-now{margin:4px 0 0;color:#1447e6}',
      '.ask-error{margin:0;color:#b91c1c}'
    ].join('');
    chat.connect = { stream: true, handler: handler };
    chatHost.appendChild(chat);
  }

  fresh.addEventListener('click', function () {
    epoch += 1;
    if (ctrl) ctrl.abort();
    ctrl = null;
    chatId = '';
    if (chat && chat.clearMessages) chat.clearMessages();
  });

  import('./vendor/deep-chat-2.5.1.js').then(mountChat).catch(function () {
    el('p', { class: 'ask-status', text: 'Could not load the chat.' }, chatHost);
  });
})();
