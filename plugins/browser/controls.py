"""一页上能按、能填的东西：找出来、认名字、填进去的几段脚本，和写给她看的那一行。

LIST_JS 按页面顺序列出看得见的按钮、输入框、勾选框、下拉框、拖动条。每一个记在页面自己的一张表里（window.__dfyHeld），
k 是它在表里的位置：两次调用之间页面不换，第 k 个一直是同一个元素；换了页，这张表跟着没了。
不用 button 写、只靠脚本接点击的（div 之类），按鼠标放上去是不是手形认。
密码、银行卡的框标成 secret，只告诉她有，不填。
"""

import json

LABEL_CHARS = 60
VALUE_CHARS = 40
MAX_OPTIONS = 12

# 一段判断：el 是不是密码、银行卡的框
SECRET_JS = r"""((el) => (el.type || '').toString().toLowerCase() === 'password' ||
  /\bcc-/.test(el.getAttribute('autocomplete') || '') ||
  /card.?(num|no\b)|cvv|cvc/i.test(`${el.name || ''} ${el.id || ''}`))"""

_KINDS = {"press": "按钮", "check": "勾选框", "fill": "输入框", "set": "输入框", "pick": "下拉框", "slide": "拖动条",
          "secret": "密码、银行卡，不能填"}

LIST_JS = r"""(() => {
  if (!window.__dfyHeld) Object.defineProperty(window, '__dfyHeld', {value: []});
  const held = window.__dfyHeld, out = [], inside = new WeakSet();
  const CHECK = 'input[type=checkbox], input[type=radio], [role=checkbox], [role=radio], [role=switch], ' +
    '[role=menuitemcheckbox], [role=menuitemradio]';
  const FIELD = 'input, textarea, select, [contenteditable=""], [contenteditable=true], [role=textbox]';
  const BUTTON = 'button, summary, a[href="#"], a[href^="javascript:"], [role=button], [role=tab], [role=menuitem], ' +
    '[role=option], [role=combobox]';
  const ANY = [CHECK, FIELD, BUTTON, 'a[href]'].join(', ');
  const clean = (s, n) => {
    const t = (s || '').replace(/\s+/g, ' ').trim();
    return t.length > n ? t.slice(0, n) + '…' : t;
  };
  const cursor = (el) => getComputedStyle(el).cursor;
  // 框的名字：写给它的标签，没有就看紧挨在前面的那句话（里面有别的按钮、框的不算）。
  // 框里自己有提示的，前面那句要是个 label 才算：别的多半是不相干的字
  const beside = (el) => {
    if (el.labels && el.labels.length) return el.labels[0].innerText;
    const by = el.getAttribute('aria-labelledby');
    if (by) return by.split(/\s+/).map((id) => document.getElementById(id)?.innerText || '').join(' ');
    for (const at of [el, el.parentElement]) {
      const before = at && at.previousElementSibling;
      if (before && before.getClientRects().length && !before.matches(ANY) && !before.querySelector(ANY) &&
          (!el.placeholder || before.tagName === 'LABEL')) {
        const t = (before.innerText || '').trim();
        if (t && t.length <= 40) return t;
      }
    }
    return '';
  };
  for (const el of document.querySelectorAll('body *')) {
    if (out.length >= 200) break;
    if (inside.has(el.parentElement)) { inside.add(el); continue; }
    const type = (el.type || '').toString().toLowerCase();
    let kind = '';
    if (el.matches(CHECK)) kind = 'check';
    else if (el.matches(FIELD)) {
      if (type === 'hidden' || type === 'file') continue;
      if (el.tagName === 'SELECT') kind = 'pick';
      else if (['submit', 'button', 'reset', 'image'].includes(type)) kind = 'press';
      else if (type === 'range') kind = 'slide';
      else if (['date', 'time', 'month', 'week', 'datetime-local', 'color'].includes(type)) kind = 'set';
      else kind = 'fill';
      if (SECRET_JS(el)) kind = 'secret';
    } else if (el.matches(BUTTON)) kind = 'press';
    else if (cursor(el) === 'pointer' && cursor(el.parentElement) !== 'pointer' && !el.closest('a[href]') &&
             !el.querySelector(ANY)) kind = 'press';
    if (!kind) continue;
    const box = el.getBoundingClientRect();
    if (box.width < 1 || box.height < 1 || getComputedStyle(el).visibility === 'hidden') continue;
    inside.add(el);
    const button = kind === 'press';
    const label = clean(el.getAttribute('aria-label') || (button || kind === 'check' ? el.innerText : '') ||
      (button && el.value) || (button ? '' : beside(el)) || el.title || el.alt || el.querySelector('img')?.alt ||
      (button ? '' : el.placeholder || el.name || el.id), LABEL_CHARS);
    if (!label && button) continue;
    const hint = clean(el.placeholder, LABEL_CHARS);
    const item = {kind, label, hint: hint === label ? '' : hint};
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.off = true;
    if (kind === 'check') item.on = el.checked ?? el.getAttribute('aria-checked') === 'true';
    if (button) item.on = ['aria-selected', 'aria-pressed'].some((a) => el.getAttribute(a) === 'true');
    if (['fill', 'set', 'slide'].includes(kind)) item.value = clean(el.value ?? el.innerText, VALUE_CHARS);
    if (kind === 'fill') item.lines = el.tagName !== 'INPUT';
    if (kind === 'slide') item.range = [el.min || '0', el.max || '100'];
    if (kind === 'pick') {
      item.value = clean(el.selectedOptions[0]?.text, VALUE_CHARS);
      item.options = [...el.options].slice(0, MAX_OPTIONS).map((o) => clean(o.text, VALUE_CHARS));
    }
    let k = held.indexOf(el);
    if (k < 0) k = held.push(el) - 1;
    out.push({k, ...item});
  }
  return out;
})()""".replace("LABEL_CHARS", str(LABEL_CHARS)).replace("VALUE_CHARS", str(VALUE_CHARS)).replace(
    "MAX_OPTIONS", str(MAX_OPTIONS)).replace("SECRET_JS", SECRET_JS)

# 光标现在在哪：field 是能写字的框，secret 是密码、银行卡的框，frame 是别的网站嵌进来的一块（里面看不到），空的是都不在
FOCUS_JS = """(() => {
  let el = document.activeElement;
  while (el) {
    if (el.shadowRoot && el.shadowRoot.activeElement) { el = el.shadowRoot.activeElement; continue; }
    if (el.tagName !== 'IFRAME') break;
    let inner = null;
    try { inner = el.contentDocument; } catch (e) { /* 别的网站的，读不到 */ }
    if (!inner) return 'frame';
    el = inner.activeElement;
  }
  if (!el) return '';
  if (el.matches('input, textarea, select') && SECRET_JS(el)) return 'secret';
  return el.isContentEditable || el.matches('input, textarea') ? 'field' : '';
})()""".replace("SECRET_JS", SECRET_JS)


def held(k: int) -> str:
    """一段脚本：记着的第 k 个元素（没有是 undefined）。"""
    return f"(window.__dfyHeld || [])[{int(k)}]"


def select_js(k: int) -> str:
    """把框里原来的字全选上：接着打字就是换掉。"""
    return """((el) => {
  el.focus();
  if (el.select) el.select();
  else getSelection().selectAllChildren(el);
})(THE_ELEMENT)""".replace("THE_ELEMENT", held(k))


def set_js(k: int, text: str) -> str:
    """下拉框、拖动条、日期这些不靠打字的：直接设成那个值，再告诉页面变了。下拉框里没有这一项的交回能选的几项。
    值经原型上的 setter 设：React 这类框架在元素自己身上盖了一层，直接赋值它当没变。"""
    return """((el, want) => {
  let value = want;
  if (el.tagName === 'SELECT') {
    const all = [...el.options], text = (o) => o.text.replace(/\\s+/g, ' ').trim();
    const hit = all.find((o) => text(o) === want.trim()) || all.find((o) => o.value === want.trim());
    if (!hit) return {options: all.slice(0, MAX_OPTIONS).map(text)};
    value = hit.value;
  }
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, value);
  for (const kind of ['input', 'change']) el.dispatchEvent(new Event(kind, {bubbles: true}));
  return null;
})(THE_ELEMENT, THE_TEXT)""".replace("MAX_OPTIONS", str(MAX_OPTIONS)).replace(
        "THE_ELEMENT", held(k)).replace("THE_TEXT", json.dumps(text))


def value_js(k: int) -> str:
    """框里现在是什么；下拉框是选着的那一项写的字。"""
    return ("((el) => !el ? '' : el.selectedOptions ? (el.selectedOptions[0]?.text || '') : "
            f"el.value ?? el.innerText)({held(k)})")


def name(item: dict) -> str:
    """它叫什么：标签上的字，没有就用框里的提示。"""
    return str(item.get("label") or item.get("hint") or "没写名字")


def line(item: dict) -> str:
    """名单里的一行：是什么、叫什么、现在是什么样。"""
    kind, value, hint = item.get("kind"), str(item.get("value") or ""), str(item.get("hint") or "")
    said = f"[{_KINDS.get(str(kind), '按钮')}] {name(item)}"
    if hint and hint != name(item):
        said += f"（{hint}）"
    if kind == "check":
        said += "，勾着" if item.get("on") else "，没勾"
    elif item.get("on"):
        said += "，选着"
    if kind == "slide":
        low, high = (item.get("range") or ["0", "100"])[:2]
        said += f"，现在 {value}，{low} 到 {high}"
    elif kind == "pick":
        said += f"，现在「{value}」，能选：{'、'.join(map(str, item.get('options') or []))}"
    elif value:
        said += f"，填着「{value}」"
    return said + ("，现在用不了" if item.get("off") else "")
