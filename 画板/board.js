'use strict';

// 数据与保存
const $ = id => document.getElementById(id);
const palette = {
    yellow: ['#fbf4d9', '#e5d9a2', '#6b5310'],
    blue: ['#eaf4f9', '#c5e0ed', '#1f5570'],
    orange: ['#fbefe2', '#efd2b5', '#7a4a17'],
    green: ['#eaf4e9', '#cce2ca', '#2c5e34'],
    pink: ['#f9edf0', '#ebd0d7', '#7d3a50'],
    purple: ['#f2edf9', '#dcd0ed', '#553b80'],
    teal: ['#e4f4f0', '#badfd6', '#1d5f52'],
    red: ['#fbeae5', '#f1c9bd', '#8a3a24'],
    brown: ['#f4ede3', '#dfd0ba', '#5f4a26'],
    sky: ['#e9eefb', '#c6d2f0', '#34488a'],
    gray: ['#f0f2f1', '#d6dfdd', '#44565c']
};
let board, version, current, parent = null, selected = new Set(), selectedLink = null;
let pan = { x: 110, y: 90 }, zoom = 1, gesture = null, space = false, menuContext = null, clipboard = null;
let undo = [], redo = [], queue = [], saving = false, typingTimer = null, editing = false, pendingEdit = null, color = 'purple';
const copy = x => structuredClone(x);
const node = id => board.nodes.find(n => n.id === id);
// 边打边存的几栏
const typed = ['name', 'text', 'note'];
const effectiveParent = (n, data = board) => n.parent && !data.nodes.some(item => item.id === n.parent) ? null : n.parent;
const visible = () => board.nodes.filter(n => effectiveParent(n) === parent);
const nextId = (items, prefix) => prefix + (Math.max(0, ...items.map(x => new RegExp('^' + prefix + '(\\d+)$').exec(x.id)).filter(Boolean).map(m => +m[1])) + 1);
const svg = tag => document.createElementNS('http://www.w3.org/2000/svg', tag);
// 画面上的那一块：卡片或者框
const shape = id => $('world').querySelector(`[data-id="${CSS.escape(id)}"]`);
const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls)
        e.className = cls;
    if (text !== undefined)
        e.textContent = text;
    return e;
};
function setColor(e, key) {
    const c = palette[key] || palette.gray;
    e.style.setProperty('--color', c[0]);
    e.style.setProperty('--border', c[1]);
    e.style.setProperty('--ink', c[2]);
}
function transform() {
    $('world').style.transform = `translate(${pan.x}px,${pan.y}px) scale(${zoom})`;
    $('canvas').style.backgroundPosition = `${pan.x}px ${pan.y}px`;
    // 缩得很小时点子隔几个画一个，免得糊成一片
    let gap = 24 * zoom;
    while (gap < 14)
        gap *= 2;
    $('canvas').style.backgroundSize = `${gap}px ${gap}px`;
    // 标题和线按它反着放大，缩小了也看得清
    $('world').style.setProperty('--zoom', zoom);
}
function point(e) {
    const r = $('canvas').getBoundingClientRect();
    return { x: (e.clientX - r.left - pan.x) / zoom, y: (e.clientY - r.top - pan.y) / zoom };
}
function snapshot() {
    return copy(board);
}
function perform(fn, record = true) {
    if (pendingEdit && record)
        flushEdit();
    if (record) {
        undo.push(snapshot());
        redo = [];
    }
    fn(board);
    queue.push(fn);
    render();
    save();
}
const boardUrl = () => '/api/board?name=' + encodeURIComponent(current);
async function fetchBoard() {
    const r = await fetch(boardUrl(), { cache: 'no-store' });
    if (!r.ok)
        throw Error('读取失败');
    return r.json();
}
async function save() {
    if (saving || !queue.length)
        return;
    saving = true;
    try {
        while (queue.length) {
            const batch = queue.splice(0), state = copy(board);
            const r = await fetch(boardUrl(), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, board: state }) });
            if (r.status === 409) {
                const latest = await fetchBoard();
                version = latest.version;
                board = latest.board;
                undo = [];
                redo = [];
                queue = [...batch, ...queue].filter(action => !action.history);
                for (const action of queue)
                    action(board);
                tidySelection();
                render();
                continue;
            }
            if (!r.ok)
                throw Error('保存失败');
            version = (await r.json()).version;
        }
    }
    finally {
        saving = false;
    }
}
function busy() {
    return saving || queue.length || gesture || editing;
}
async function poll() {
    if (busy())
        return;
    const before = version, data = await fetchBoard();
    // 等回信的这一会儿他可能又动了手，那这份就是旧的，下一秒再问
    if (busy() || version !== before)
        return;
    if (data.version !== version) {
        version = data.version;
        board = data.board;
        undo = [];
        redo = [];
        tidySelection();
        render();
    }
}
// 几份图
async function openBoard(name) {
    flushEdit();
    // 上一份还没存完就等它存完，不然会存到这一份里
    while (saving || queue.length)
        await new Promise(done => setTimeout(done, 50));
    current = name;
    localStorage.setItem('board', name);
    const data = await fetchBoard();
    if (current !== name)
        return;
    board = data.board;
    version = data.version;
    undo = [];
    redo = [];
    enter(null);
    for (const b of $('boards').children)
        b.classList.toggle('active', b.textContent === name);
}
async function listBoards() {
    const names = await (await fetch('/api/boards', { cache: 'no-store' })).json();
    $('boards').hidden = names.length < 2;
    $('boards').replaceChildren(...names.map(name => {
        const b = el('button', '', name);
        b.onclick = () => openBoard(name);
        return b;
    }));
    const last = localStorage.getItem('board');
    await openBoard(names.includes(last) ? last : names[0]);
    // 刷新之前看到哪，还回到哪
    const place = JSON.parse(sessionStorage.getItem('place'));
    if (place?.current === current) {
        ({ parent, pan, zoom } = place);
        selected = new Set(place.selected);
        tidySelection();
        render();
    }
}
window.addEventListener('pagehide', () => sessionStorage.setItem('place', JSON.stringify({ current, parent, pan, zoom, selected: [...selected] })));
// 画
function renderPalette() {
    const list = $('kinds');
    list.replaceChildren();
    for (const k of board.kinds) {
        const item = el('div', 'kind-item');
        item.draggable = true;
        item.dataset.kind = k.id;
        setColor(item, k.color);
        item.append(el('span', 'swatch'), el('span', 'kind-name', k.name));
        // 只有他自己加的种类能删，编号是 k1、k2……
        if (/^k\d+$/.test(k.id) && !board.nodes.some(n => n.kind === k.id)) {
            const b = el('button', 'remove-kind', '×');
            b.title = '删除种类';
            b.onclick = e => {
                e.stopPropagation();
                perform(b => {
                    if (!b.nodes.some(n => n.kind === k.id))
                        b.kinds = b.kinds.filter(x => x.id !== k.id);
                });
            };
            item.append(b);
        }
        item.addEventListener('dragstart', e => {
            e.dataTransfer.setData('text/plain', k.id);
            e.dataTransfer.effectAllowed = 'copy';
        });
        list.append(item);
    }
}
const kindOf = n => board.kinds.find(k => k.id === n.kind);
const picksOf = n => (kindOf(n)?.fields || []).map(f => n.picks?.[f.id]).filter(Boolean);
// 没起名字，就拿选中的第一样当名字
const titleOf = n => n.name || picksOf(n)[0] || kindOf(n)?.name || n.kind;
function renderCrumbs() {
    const nav = $('crumbs');
    nav.replaceChildren();
    let chain = [], p = parent, seen = new Set();
    while (p && node(p) && !seen.has(p)) {
        seen.add(p);
        chain.unshift(node(p));
        p = effectiveParent(node(p));
    }
    const add = (label, id) => {
        const b = el('button', '', label);
        b.onclick = () => enter(id);
        nav.append(b);
    };
    add('画布', null);
    for (const n of chain) {
        nav.append(el('span', '', '/'));
        add(titleOf(n), n.id);
    }
}
function enter(id) {
    flushEdit();
    parent = id;
    selected.clear();
    selectedLink = null;
    render();
    fit();
}
function editName() {
    $('name').focus();
    $('name').select();
}
// 框垫在线和卡片下面，只有名字和右下角接鼠标，框里的空白照样是画布
function renderFrame(n) {
    const f = el('div', 'frame' + (selected.has(n.id) ? ' selected' : '')), name = el('div', 'frame-name', titleOf(n)), dot = el('span', 'status-dot');
    f.dataset.id = n.id;
    Object.assign(f.style, { left: n.x + 'px', top: n.y + 'px', width: n.w + 'px', height: n.h + 'px' });
    setColor(f, kindOf(n)?.color);
    dot.dataset.status = n.status;
    name.append(dot);
    f.addEventListener('dblclick', editName);
    f.append(name, el('span', 'frame-corner'));
    $('frames').append(f);
}
// 谁在框里只看位置：中心落在框里就算
function framed(id) {
    const f = shape(id).getBoundingClientRect();
    return visible().filter(n => {
        const r = shape(n.id).getBoundingClientRect(), x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;
        return n.id !== id && x >= f.left && x <= f.right && y >= f.top && y <= f.bottom;
    }).map(n => n.id);
}
function renderCards() {
    const cards = $('cards');
    cards.replaceChildren();
    $('frames').replaceChildren();
    for (const n of visible()) {
        if (n.kind === 'frame') {
            renderFrame(n);
            continue;
        }
        const k = kindOf(n), c = el('div', 'card' + (['info', 'title'].includes(n.kind) ? ' ' + n.kind : '') + (selected.has(n.id) ? ' selected' : ''));
        c.dataset.id = n.id;
        c.style.left = n.x + 'px';
        c.style.top = n.y + 'px';
        setColor(c, k?.color);
        c.append(el('div', 'card-kind', k?.name || n.kind), el('div', 'card-name', titleOf(n)));
        const picks = n.name ? picksOf(n) : picksOf(n).slice(1);
        if (picks.length)
            c.append(el('div', 'card-picks', picks.join(' · ')));
        if (n.text)
            c.append(el('div', 'card-text', n.text));
        const dot = el('span', 'status-dot');
        dot.dataset.status = n.status;
        c.append(dot);
        const children = board.nodes.filter(x => x.parent === n.id && !['title', 'frame'].includes(x.kind)).length;
        if (children) {
            c.append(el('div', 'child-count', '里面 ' + children + ' 个'));
        }
        const port = el('span', 'port');
        c.append(port);
        c.addEventListener('dblclick', e => {
            e.stopPropagation();
            // 标题只是一行字，没有里面，双击就改字
            if (n.kind === 'title')
                editName();
            else
                enter(n.id);
        });
        cards.append(c);
    }
    $('empty').hidden = visible().length > 0;
}
function pathFor(a, b) {
    const ac = shape(a.id), bc = shape(b.id);
    if (!ac || !bc)
        return '';
    const x1 = a.x + ac.offsetWidth, y1 = a.y + ac.offsetHeight / 2, x2 = b.x, y2 = b.y + bc.offsetHeight / 2;
    if (x2 >= x1) {
        const d = Math.max(24, (x2 - x1) * .5);
        return `M ${x1} ${y1} C ${x1 + d} ${y1}, ${x2 - d} ${y2}, ${x2} ${y2}`;
    }
    const bottom = Math.max(a.y + ac.offsetHeight, b.y + bc.offsetHeight) + 70;
    return `M ${x1} ${y1} C ${x1 + 70} ${y1}, ${x1 + 70} ${bottom}, ${x1} ${bottom} L ${x2} ${bottom} C ${x2 - 70} ${bottom}, ${x2 - 70} ${y2}, ${x2} ${y2}`;
}
function renderLines() {
    const paths = $('paths');
    paths.replaceChildren();
    for (const l of board.links) {
        const a = node(l.from), b = node(l.to);
        if (!a || !b || effectiveParent(a) !== parent || effectiveParent(b) !== parent)
            continue;
        const d = pathFor(a, b), g = svg('g'), p = svg('path'), hit = svg('path');
        p.setAttribute('d', d);
        p.setAttribute('class', 'link' + (selectedLink?.from === l.from && selectedLink?.to === l.to ? ' selected' : ''));
        g.classList.toggle('colored', Boolean(l.color));
        hit.setAttribute('d', d);
        hit.setAttribute('class', 'link-hit');
        hit.dataset.from = l.from;
        hit.dataset.to = l.to;
        hit.addEventListener('dblclick', e => {
            e.stopPropagation();
            const midpoint = p.getPointAtLength(p.getTotalLength() / 2);
            insertInfo(l, { x: midpoint.x, y: midpoint.y });
        });
        g.append(p, hit);
        paths.append(g);
        if (l.color)
            setColor(g, l.color);
        if (l.text) {
            const middle = p.getPointAtLength(p.getTotalLength() / 2), label = svg('text');
            label.setAttribute('class', 'link-text');
            label.setAttribute('x', middle.x);
            label.setAttribute('y', middle.y);
            label.textContent = l.text;
            g.append(label);
        }
    }
}
function savePick(id, kindId, fieldId, value, isNew = false) {
    perform(b => {
        const n = b.nodes.find(x => x.id === id);
        if (isNew) {
            const options = b.kinds.find(k => k.id === kindId)?.fields.find(f => f.id === fieldId)?.options;
            if (options && !options.some(o => o.items.includes(value))) {
                let mine = options.find(o => o.group === '我加的');
                if (!mine)
                    options.push(mine = { group: '我加的', items: [] });
                mine.items.push(value);
            }
        }
        if (n && n.kind === kindId)
            n.picks = { ...n.picks, [fieldId]: value };
    });
}
function askNewOption(select, n, f) {
    const input = el('input');
    let cancelled = false;
    input.addEventListener('keydown', e => {
        if (e.isComposing)
            return;
        if (e.key === 'Escape')
            cancelled = true;
        if (e.key === 'Escape' || e.key === 'Enter')
            input.blur();
    });
    input.addEventListener('blur', () => {
        const value = input.value.trim();
        if (value && !cancelled)
            savePick(n.id, n.kind, f.id, value, true);
        else
            renderInspector();
    });
    select.replaceWith(input);
    input.focus();
}
function renderFields(n) {
    const box = $('fields');
    // 正在打一个新选项，别把输入框换掉
    if (document.activeElement.matches('#fields input'))
        return;
    box.replaceChildren();
    for (const f of kindOf(n)?.fields || []) {
        const label = el('label', '', f.name), select = el('select'), current = n.picks?.[f.id] || '';
        select.append(new Option('', ''));
        for (const o of f.options) {
            const group = el('optgroup');
            group.label = o.group;
            for (const item of o.items)
                group.append(new Option(item, item));
            select.append(group);
        }
        if (current && !f.options.some(o => o.items.includes(current)))
            select.append(new Option(current, current));
        const add = new Option('＋ 自己加一个', '');
        add.dataset.add = '1';
        select.append(add);
        select.value = current;
        select.addEventListener('change', () => {
            if (select.selectedOptions[0].dataset.add)
                askNewOption(select, n, f);
            else {
                select.blur();
                savePick(n.id, n.kind, f.id, select.value);
            }
        });
        label.append(select);
        box.append(label);
    }
}
const linkIn = (b, l) => b.links.find(x => x.from === l.from && x.to === l.to);
// 空着的那一项不留在文件里
function saveLink(field, value) {
    const at = { ...selectedLink };
    perform(b => {
        const l = linkIn(b, at);
        if (l && value)
            l[field] = value;
        else if (l)
            delete l[field];
    });
}
function renderLinkPane(l) {
    if (document.activeElement !== $('link-text'))
        $('link-text').value = l.text || '';
    for (const b of $('link-colors').children)
        b.classList.toggle('active', b.dataset.color === (l.color || ''));
}
function renderInspector() {
    const n = selected.size === 1 ? node([...selected][0]) : null, l = !selected.size && selectedLink ? linkIn(board, selectedLink) : null;
    $('inspector').hidden = !n && !l;
    $('node-pane').hidden = !n;
    $('link-pane').hidden = !l;
    $('inspector-title').textContent = l ? '线' : '模块';
    if (l)
        renderLinkPane(l);
    if (!n)
        return;
    renderFields(n);
    $('enter').hidden = ['title', 'frame'].includes(n.kind);
    $('name').placeholder = titleOf({ ...n, name: '' });
    for (const field of [...typed, 'status']) {
        const input = $(field);
        if (document.activeElement !== input)
            input.value = n[field] ?? '';
    }
    const s = $('kind');
    s.replaceChildren();
    for (const k of board.kinds) {
        const o = el('option', '', k.name);
        o.value = k.id;
        s.append(o);
    }
    if (!board.kinds.some(k => k.id === n.kind)) {
        const o = el('option', '', n.kind);
        o.value = n.kind;
        s.append(o);
    }
    s.value = n.kind;
}
function render() {
    if (!board)
        return;
    renderPalette();
    renderCrumbs();
    renderCards();
    renderLines();
    renderInspector();
    transform();
}
function cardHeight(kind, name) {
    const card = el('div', 'card' + (kind === 'info' ? ' info' : ''));
    card.style.visibility = 'hidden';
    card.append(el('div', 'card-kind', name), el('div', 'card-name', name));
    $('cards').append(card);
    const height = card.offsetHeight;
    card.remove();
    return height;
}
function addNode(kind, pos, from = null, link = null) {
    const id = nextId(board.nodes, 'n'), k = board.kinds.find(x => x.id === kind);
    if (!k)
        return;
    const size = kind === 'frame' ? { w: 480, h: 300 } : {};
    const width = size.w || (kind === 'info' ? 170 : 200), height = size.h || cardHeight(kind, k.name);
    const n = { id, kind, picks: {}, name: '', text: '', note: '', status: '没定', parent, x: Math.round(pos.x - (from ? 0 : width / 2)), y: Math.round(pos.y - height / 2), ...size };
    let shift = 0, threshold = 0;
    if (link) {
        const a = node(link.from), z = node(link.to);
        const ac = shape(a.id), zc = shape(z.id);
        const right = a.x + ac.offsetWidth, middleY = (a.y + ac.offsetHeight / 2 + z.y + zc.offsetHeight / 2) / 2;
        if (z.x >= right) {
            shift = Math.max(0, 170 + 120 - (z.x - right));
            threshold = z.x;
            n.x = Math.round((right + z.x + shift) / 2 - width / 2);
            n.y = Math.round(middleY - height / 2);
        }
    }
    perform(b => {
        if ((n.parent && !b.nodes.some(x => x.id === n.parent)) || (from && !b.nodes.some(x => x.id === from)) || (link && !b.links.some(x => x.from === link.from && x.to === link.to)))
            return;
        if (b.nodes.some(x => x.id === id))
            n.id = nextId(b.nodes, 'n');
        if (link && shift)
            for (const item of b.nodes)
                if (effectiveParent(item, b) === n.parent && item.x >= threshold)
                    item.x += shift;
        b.nodes.push(copy(n));
        if (link) {
            const i = b.links.findIndex(x => x.from === link.from && x.to === link.to);
            if (i >= 0)
                b.links.splice(i, 1, { ...b.links[i], to: n.id }, { from: n.id, to: link.to });
        } else if (from && b.nodes.some(x => x.id === from))
            b.links.push({ from, to: n.id });
        selected = new Set([n.id]);
        selectedLink = null;
    });
}
function frameSelection() {
    const boxes = [...selected].map(id => {
        const r = shape(id).getBoundingClientRect(), a = point({ clientX: r.left, clientY: r.top }), z = point({ clientX: r.right, clientY: r.bottom });
        return { x: a.x, y: a.y, r: z.x, b: z.y };
    });
    if (!boxes.length)
        return;
    const x = Math.round(Math.min(...boxes.map(b => b.x)) - 36), y = Math.round(Math.min(...boxes.map(b => b.y)) - 36);
    const w = Math.round(Math.max(...boxes.map(b => b.r)) + 36 - x), h = Math.round(Math.max(...boxes.map(b => b.b)) + 36 - y);
    const n = { id: nextId(board.nodes, 'n'), kind: 'frame', picks: {}, name: '', text: '', note: '', status: '没定', parent, x, y, w, h };
    perform(b => {
        n.id = nextId(b.nodes, 'n');
        b.nodes.push(copy(n));
        selected = new Set([n.id]);
        selectedLink = null;
    });
    editName();
}
function insertInfo(l, pos) {
    addNode('info', pos, null, l);
}
function showMenu(e, pos, from = null) {
    menuContext = { pos, from };
    const m = $('menu');
    m.replaceChildren();
    for (const k of board.kinds) {
        // 框不接线
        if (from && k.id === 'frame')
            continue;
        const b = el('button', 'menu-item');
        setColor(b, k.color);
        b.append(el('span', 'swatch'), el('span', '', k.name));
        b.onclick = () => {
            addNode(k.id, menuContext.pos, menuContext.from);
            m.hidden = true;
        };
        m.append(b);
    }
    m.hidden = false;
    m.style.left = Math.min(e.clientX, innerWidth - m.offsetWidth - 10) + 'px';
    m.style.top = Math.min(e.clientY, innerHeight - m.offsetHeight - 10) + 'px';
}
// 手势
function startMove(e, id) {
    const wasSelected = selected.has(id), collapse = !e.shiftKey && wasSelected && selected.size > 1;
    if (e.shiftKey) {
        if (wasSelected)
            selected.delete(id);
        else
            selected.add(id);
    } else if (!wasSelected)
        selected = new Set([id]);
    selectedLink = null;
    document.querySelectorAll('.card, .frame').forEach(c => c.classList.toggle('selected', selected.has(c.dataset.id)));
    document.querySelectorAll('.link.selected').forEach(c => c.classList.remove('selected'));
    renderInspector();
    if (!selected.has(id))
        return;
    const moving = new Set([...selected].flatMap(i => node(i).kind === 'frame' ? [i, ...framed(i)] : [i]));
    const start = point(e), positions = Object.fromEntries([...moving].map(i => [i, { x: node(i).x, y: node(i).y }]));
    gesture = { type: 'move', id, start, clientX: e.clientX, clientY: e.clientY, positions, moved: false, collapse };
}
function startResize(e, id) {
    const { w, h } = node(id);
    gesture = { type: 'resize', id, start: point(e), from: { w, h } };
}
function startWire(id) {
    const n = node(id), c = shape(id);
    gesture = { type: 'wire', id, start: { x: n.x + c.offsetWidth, y: n.y + c.offsetHeight / 2 } };
}
function selectLink(hit) {
    selected.clear();
    selectedLink = { from: hit.dataset.from, to: hit.dataset.to };
    document.querySelectorAll('.card.selected, .frame.selected, .link.selected').forEach(c => c.classList.remove('selected'));
    // 按下时可能刚提交过打的字、重画过，手上这根已经不在画面里，按两头重新找
    for (const line of document.querySelectorAll('.link-hit'))
        if (line.dataset.from === selectedLink.from && line.dataset.to === selectedLink.to)
            line.previousElementSibling.classList.add('selected');
    renderInspector();
}
$('canvas').addEventListener('pointerdown', e => {
    if (document.activeElement.matches('input,textarea,select'))
        document.activeElement.blur();
    flushEdit();
    $('menu').hidden = true;
    $('kind-dialog').hidden = true;
    const card = e.target.closest('.card, .frame'), hit = e.target.closest('.link-hit');
    if (e.button === 1 || e.button === 2 || (e.button === 0 && space)) {
        e.preventDefault();
        gesture = { type: 'pan', x: e.clientX, y: e.clientY, pan: { ...pan } };
    } else if (e.button === 0) {
        if (e.target.closest('.port'))
            startWire(card.dataset.id);
        else if (e.target.closest('.frame-corner'))
            startResize(e, card.dataset.id);
        else if (card)
            startMove(e, card.dataset.id);
        else if (hit)
            selectLink(hit);
        else {
            if (!e.shiftKey)
                selected.clear();
            selectedLink = null;
            gesture = { type: 'select', x: e.clientX, y: e.clientY, base: new Set(selected) };
            render();
        }
    }
    if (gesture) {
        const capture = gesture.type === 'move' ? shape(gesture.id) : $('canvas');
        capture.setPointerCapture(e.pointerId);
    }
});
$('canvas').addEventListener('pointermove', e => {
    if (!gesture)
        return;
    const g = gesture;
    if (g.type === 'pan') {
        pan.x = g.pan.x + e.clientX - g.x;
        pan.y = g.pan.y + e.clientY - g.y;
        transform();
    } else if (g.type === 'move') {
        const p = point(e), dx = p.x - g.start.x, dy = p.y - g.start.y;
        g.moved ||= Math.hypot(e.clientX - g.clientX, e.clientY - g.clientY) >= 3;
        if (!g.moved)
            return;
        for (const [id, pos] of Object.entries(g.positions)) {
            const n = node(id);
            if (n) {
                n.x = pos.x + dx;
                n.y = pos.y + dy;
                const card = shape(id);
                card.style.left = n.x + 'px';
                card.style.top = n.y + 'px';
            }
        }
        renderLines();
    } else if (g.type === 'resize') {
        const p = point(e), n = node(g.id), f = shape(g.id);
        n.w = Math.max(160, Math.round(g.from.w + p.x - g.start.x));
        n.h = Math.max(100, Math.round(g.from.h + p.y - g.start.y));
        f.style.width = n.w + 'px';
        f.style.height = n.h + 'px';
    } else if (g.type === 'wire') {
        const p = point(e);
        $('wire').setAttribute('d', `M ${g.start.x} ${g.start.y} L ${p.x} ${p.y}`);
    } else if (g.type === 'select') {
        const r = $('canvas').getBoundingClientRect();
        const x = Math.min(g.x, e.clientX), y = Math.min(g.y, e.clientY);
        const w = Math.abs(e.clientX - g.x), h = Math.abs(e.clientY - g.y);
        const box = $('selection-box');
        Object.assign(box.style, { display: 'block', left: (x - r.left) + 'px', top: (y - r.top) + 'px', width: w + 'px', height: h + 'px' });
        selected = new Set(g.base);
        for (const c of $('cards').children) {
            const cr = c.getBoundingClientRect();
            if (cr.right >= x && cr.left <= x + w && cr.bottom >= y && cr.top <= y + h)
                selected.add(c.dataset.id);
        }
        // 框要整个圈住才算，不然在框里圈几张卡片也会带上它
        for (const f of $('frames').children) {
            const fr = f.getBoundingClientRect();
            if (fr.left >= x && fr.right <= x + w && fr.top >= y && fr.bottom <= y + h)
                selected.add(f.dataset.id);
        }
        renderCards();
        renderLines();
        renderInspector();
    }
});
$('canvas').addEventListener('pointerup', e => {
    if (!gesture)
        return;
    const g = gesture;
    gesture = null;
    if (g.type === 'move' && g.moved) {
        const positions = Object.fromEntries(Object.keys(g.positions).filter(id => node(id)).map(id => [id, { x: Math.round(node(id).x), y: Math.round(node(id).y) }]));
        for (const [id, p] of Object.entries(g.positions))
            if (node(id))
                Object.assign(node(id), p);
        perform(b => {
            for (const [id, p] of Object.entries(positions)) {
                const n = b.nodes.find(x => x.id === id);
                if (n)
                    Object.assign(n, p);
            }
        });
    } else if (g.type === 'resize') {
        const { w, h } = node(g.id);
        Object.assign(node(g.id), g.from);
        if (w !== g.from.w || h !== g.from.h)
            perform(b => {
                const n = b.nodes.find(x => x.id === g.id);
                if (n)
                    Object.assign(n, { w, h });
            });
    } else if (g.type === 'move' && g.collapse) {
        selected = new Set([g.id]);
        render();
    } else if (g.type === 'wire') {
        $('wire').removeAttribute('d');
        const target = document.elementFromPoint(e.clientX, e.clientY)?.closest('.card')?.dataset.id;
        if (target && target !== g.id) {
            perform(b => {
                const a = b.nodes.find(n => n.id === g.id), z = b.nodes.find(n => n.id === target);
                if (a && z && effectiveParent(a, b) === effectiveParent(z, b) && !b.links.some(l => l.from === g.id && l.to === target))
                    b.links.push({ from: g.id, to: target });
            });
        } else if (!target && document.elementFromPoint(e.clientX, e.clientY)?.closest('#canvas'))
            showMenu(e, point(e), g.id);
    } else if (g.type === 'select')
        $('selection-box').style.display = 'none';
});
$('canvas').addEventListener('contextmenu', e => e.preventDefault());
$('canvas').addEventListener('dblclick', e => {
    if (!e.target.closest('.card, .frame') && !e.target.classList.contains('link-hit'))
        showMenu(e, point(e));
});
$('canvas').addEventListener('dragover', e => e.preventDefault());
$('canvas').addEventListener('drop', e => {
    e.preventDefault();
    const kind = e.dataTransfer.getData('text/plain'), hit = document.elementFromPoint(e.clientX, e.clientY);
    const link = kind === 'info' && hit?.classList.contains('link-hit') ? { from: hit.dataset.from, to: hit.dataset.to } : null;
    const path = link && hit.previousElementSibling;
    const pos = path ? path.getPointAtLength(path.getTotalLength() / 2) : point(e);
    addNode(kind, pos, null, link);
});
$('canvas').addEventListener('wheel', e => {
    e.preventDefault();
    const p = point(e), r = $('canvas').getBoundingClientRect();
    zoom = Math.min(2.5, Math.max(.08, zoom * Math.exp(-e.deltaY * .001)));
    pan.x = e.clientX - r.left - p.x * zoom;
    pan.y = e.clientY - r.top - p.y * zoom;
    transform();
}, { passive: false });
function fit() {
    const ns = visible();
    if (!ns.length) {
        pan = { x: 110, y: 90 };
        zoom = 1;
        transform();
        return;
    }
    const boxes = ns.map(n => {
        const c = shape(n.id);
        return { x: n.x, y: n.y, r: n.x + c.offsetWidth, b: n.y + c.offsetHeight };
    });
    // 往回连的线会从卡片下面绕，也要看得到
    const wires = $('paths').getBBox();
    if (wires.width)
        boxes.push({ x: wires.x, y: wires.y, r: wires.x + wires.width, b: wires.y + wires.height });
    const left = Math.min(...boxes.map(b => b.x));
    const top = Math.min(...boxes.map(b => b.y));
    const right = Math.max(...boxes.map(b => b.r));
    const bottom = Math.max(...boxes.map(b => b.b));
    const w = $('canvas').clientWidth - ($('inspector').hidden ? 0 : 290);
    const h = $('canvas').clientHeight;
    zoom = Math.min(1, Math.max(.08, Math.min((w - 120) / (right - left), (h - 120) / (bottom - top))));
    pan = { x: (w - (right - left) * zoom) / 2 - left * zoom, y: (h - (bottom - top) * zoom) / 2 - top * zoom };
    transform();
}
$('fit').onclick = fit;
$('close-inspector').onclick = () => {
    selected.clear();
    selectedLink = null;
    render();
};
$('enter').onclick = () => enter([...selected][0]);
function flushEdit() {
    if (!pendingEdit)
        return;
    clearTimeout(typingTimer);
    const { id, field, value } = pendingEdit;
    pendingEdit = null;
    editing = false;
    perform(b => {
        const n = b.nodes.find(x => x.id === id);
        if (n)
            n[field] = value;
    }, false);
}
for (const field of [...typed, 'kind', 'status']) {
    $(field).addEventListener(typed.includes(field) ? 'input' : 'change', e => {
        const id = [...selected][0], value = e.target.value;
        if (typed.includes(field)) {
            if (pendingEdit && (pendingEdit.id !== id || pendingEdit.field !== field))
                flushEdit();
            if (!editing) {
                undo.push(snapshot());
                redo = [];
            }
            editing = true;
            const n = node(id);
            if (n)
                n[field] = value;
            renderCards();
            renderLines();
            pendingEdit = { id, field, value };
            clearTimeout(typingTimer);
            typingTimer = setTimeout(flushEdit, 500);
        } else {
            flushEdit();
            e.target.blur();
            perform(b => {
                const n = b.nodes.find(x => x.id === id);
                if (!n)
                    return;
                n[field] = value;
                if (field === 'kind')
                    n.picks = {};
                if (value === 'frame')
                    Object.assign(n, { w: 480, h: 300 });
            });
        }
    });
}
for (const field of typed)
    $(field).addEventListener('blur', flushEdit);
// 打中文时回车是在选字，不算
for (const field of ['name', 'link-text'])
    $(field).addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.isComposing)
            e.target.blur();
    });
$('link-text').addEventListener('change', e => saveLink('text', e.target.value.trim()));
for (const key of ['', 'green', 'orange', 'red', 'blue', 'purple']) {
    const b = el('button', 'color-choice');
    setColor(b, key);
    b.dataset.color = key;
    b.onclick = () => saveLink('color', key);
    $('link-colors').append(b);
}
$('kind-name').addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing)
        $('create-kind').click();
});
// 快捷键
function descendants(ids, b = board) {
    const all = new Set(ids);
    let size;
    do {
        size = all.size;
        for (const n of b.nodes)
            if (all.has(n.parent))
                all.add(n.id);
    }
    while (all.size !== size);
    return all;
}
function removeSelection() {
    const ids = [...selected], link = selectedLink && { ...selectedLink };
    if (!ids.length && !link)
        return;
    perform(b => {
        const all = descendants(ids, b);
        b.nodes = b.nodes.filter(n => !all.has(n.id));
        b.links = b.links.filter(l => !all.has(l.from) && !all.has(l.to) && !(link && l.from === link.from && l.to === link.to));
    });
    selected.clear();
    selectedLink = null;
    render();
}
function copySelection() {
    const roots = [...selected];
    if (!roots.length)
        return;
    const all = descendants(roots);
    clipboard = { parent, roots, nodes: copy(board.nodes.filter(n => all.has(n.id))), links: copy(board.links.filter(l => all.has(l.from) && all.has(l.to))) };
}
// 同一层里错开一点贴在旁边，换了一层就贴在画面中间
function pasteOffset(data) {
    if (data.parent === parent)
        return { x: 30, y: 30 };
    const roots = data.nodes.filter(n => data.roots.includes(n.id));
    const xs = roots.map(n => n.x), ys = roots.map(n => n.y);
    const r = $('canvas').getBoundingClientRect();
    const middle = point({ clientX: r.left + (r.width - 290) / 2, clientY: r.top + r.height / 2 });
    return {
        x: Math.round(middle.x - 100 - (Math.min(...xs) + Math.max(...xs)) / 2),
        y: Math.round(middle.y - 40 - (Math.min(...ys) + Math.max(...ys)) / 2)
    };
}
function paste() {
    if (!clipboard)
        return;
    const data = copy(clipboard), target = parent, offset = pasteOffset(data);
    perform(b => {
        const map = {}, created = [];
        let number = Number(nextId(b.nodes, 'n').slice(1));
        for (const n of data.nodes)
            map[n.id] = 'n' + number++;
        for (const n of data.nodes) {
            const id = map[n.id];
            if (data.roots.includes(n.id)) {
                b.nodes.push({ ...n, id, parent: target, x: n.x + offset.x, y: n.y + offset.y });
                created.push(id);
            } else
                b.nodes.push({ ...n, id, parent: map[n.parent] });
        }
        for (const l of data.links)
            b.links.push({ ...l, from: map[l.from], to: map[l.to] });
        selected = new Set(created);
        selectedLink = null;
    });
}
function tidySelection() {
    selected = new Set([...selected].filter(id => node(id)));
    if (parent && !node(parent))
        parent = null;
    if (selectedLink && !board.links.some(l => l.from === selectedLink.from && l.to === selectedLink.to))
        selectedLink = null;
}
function history(from, to) {
    flushEdit();
    if (!from.length)
        return;
    const target = from.pop();
    to.push(snapshot());
    const action = b => {
        b.kinds = copy(target.kinds);
        b.nodes = copy(target.nodes);
        b.links = copy(target.links);
    };
    action.history = true;
    perform(action, false);
    tidySelection();
    render();
}
document.addEventListener('keydown', e => {
    if (e.target.matches('input,textarea,select'))
        return;
    if (e.code === 'Space') {
        space = true;
        e.preventDefault();
    }
    if (e.key === 'Escape') {
        $('menu').hidden = true;
        $('kind-dialog').hidden = true;
    }
    if (e.key === 'Delete')
        removeSelection();
    if (e.key.toLowerCase() === 'f' && !e.ctrlKey)
        fit();
    if (e.ctrlKey) {
        const k = e.key.toLowerCase();
        if (k === 'c')
            copySelection();
        if (k === 'x') {
            copySelection();
            removeSelection();
        }
        if (k === 'v')
            paste();
        if (k === 'g')
            frameSelection();
        if (k === 'z')
            history(undo, redo);
        if (k === 'y')
            history(redo, undo);
        if (['c', 'x', 'v', 'g', 'z', 'y'].includes(k))
            e.preventDefault();
    }
});
document.addEventListener('keyup', e => {
    if (e.code === 'Space')
        space = false;
});
$('add-kind').onclick = () => {
    $('kind-dialog').hidden = !$('kind-dialog').hidden;
    $('kind-name').focus();
};
for (const key of Object.keys(palette)) {
    const b = el('button', 'color-choice' + (key === color ? ' active' : ''));
    setColor(b, key);
    b.title = key;
    b.onclick = () => {
        color = key;
        document.querySelectorAll('.color-choice').forEach(x => x.classList.remove('active'));
        b.classList.add('active');
    };
    $('colors').append(b);
}
$('create-kind').onclick = () => {
    const name = $('kind-name').value.trim();
    if (!name)
        return;
    const id = nextId(board.kinds, 'k');
    perform(b => {
        b.kinds.push({ id: b.kinds.some(k => k.id === id) ? nextId(b.kinds, 'k') : id, name, color, fields: [{ id: 'what', name: '是什么', options: [] }] });
    });
    $('kind-name').value = '';
    $('kind-dialog').hidden = true;
};
document.addEventListener('pointerdown', e => {
    if (!e.target.closest('#menu'))
        $('menu').hidden = true;
});
listBoards().then(() => setInterval(poll, 1000));
