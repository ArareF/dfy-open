const $ = id => document.getElementById(id);
const DAY = 86400;
const mobile = matchMedia('(max-width:640px)');
const jobNames = {queued:'排着',running:'在做',done:'做好了',failed:'没做好',uncertain:'待核对',question:'等她回答',cancelled:'已取消'};
const modes = {'睡着了':'sleep','歇着':'rest','在聊天':'chat','在逛逛':'walk','在做东西':'make','没有记录':'missing'};
const nightScenes = new Set(['idle','rest','phone','desk','studio','draw','chess']);
var data, cursor = null;
let selected = null, zone = 0, requestId = 0, timer;
let plot = 'levels', group = 'days', offset = 0, span = DAY;
const vitals = [
  ['stamina','体力','heart',['很累','有点累','够用','充沛']],
  ['energy','精力','bolt',['很困','有点困','清醒']],
  ['clutter','脑子','bulb',['很乱','有点乱','清楚']]
];
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const level = (values, key) => clamp(key === 'clutter' ? 100-values[key] : values[key], 0, 100);
const time = at => new Date((at + zone * 3600) * 1000).toISOString().slice(11,16);
const date = at => new Date((at + zone * 3600) * 1000).toISOString().slice(0,10);
const stamp = at => `${date(at)} ${time(at)}`;
const dayAt = value => Date.parse(value + 'T00:00:00Z') / 1000 - zone * 3600;
const money = value => '$' + value.toFixed(4);
function duration(seconds) {
  const minutes = Math.round(seconds / 60), hours = Math.floor(minutes / 60), rest = minutes % 60;
  return hours ? `${hours} 小时${rest ? ` ${rest} 分钟` : ''}` : `${minutes} 分钟`;
}
const endTime = at => at === data.selected + DAY ? '24:00' : time(at);

function node(tag, text = '', cls = '') {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
}
function svgNode(tag, attrs) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}

const paths = {
  heart:'<path d="M12 21 3.5 12.4C-2 5.6 6.2-.8 12 5.9c5.8-6.7 14 0 8.5 6.5Z"/>',
  bolt:'<path d="M13 1 3 14h7l-1 9L21 9h-8Z"/>',
  bulb:'<path d="M8 16c0-4-4-4-4-8a8 7 0 0 1 16 0c0 4-4 4-4 8ZM9 19h6m-5 3h4M10 9l2 2 2-2m-2 2v5"/>',
  moon:'<path d="M20 15A10 10 0 0 1 9 3a9.5 9.5 0 1 0 11 12Z"/><path d="m17 2 1 3 3 1-3 1-1 3-1-3-3-1 3-1Z" stroke-width="1.2"/>',
  sun:'<circle cx="12" cy="12" r="5.6"/><path d="M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"/>',
};
const icon = key => `<svg class="ico ${key}" viewBox="0 0 24 24" aria-hidden="true">${paths[key]}</svg>`;
const pad = n=>String(n).padStart(2,'0');
const clockText = m => `${pad(Math.floor(m/60))}:${pad(m%60)}`;

function showIssues(items) {
  $('alert').hidden = $('issue-dot').hidden = !items.length;
  $('issue-summary').textContent = `${items.length} 条提醒`;
  $('issues').hidden = !items.length || $('alert').ariaExpanded !== 'true';
  $('issues').replaceChildren(...items.map(text => node('li',text)));
}

function nightHours(night) {
  const [start,end] = night.map(h => Math.round(h*60)%1440);
  $('night-hours').textContent = `夜间 ${clockText(start)} – ${clockText(end)}`;
}

function scenery(isNight){
  const puffs=`<path d="M0 40q-1-14 19-16C21 0 53-10 68 16q24-7 27 13 16-1 18 11Z"/>`;
  if(!isNight)return `<svg class="sky" viewBox="0 0 1200 360" preserveAspectRatio="xMidYMin slice">
    <g fill="#fffefa" opacity=".78"><g transform="translate(20 26) scale(1.6)">${puffs}</g><g transform="translate(460 72) scale(.85)">${puffs}</g><g transform="translate(980 22) scale(1.35)">${puffs}</g></g></svg>`;
  const stars=`<div class="stars">${Array.from({length:22},(_,i)=>`<i style="left:${(i*43+6)%94}%;top:${(i*19+8)%62}%;width:${i%5?3:10}px"></i>`).join('')}</div>`;
  return stars;
}
function showHero() {
  const {state, now, stale, delta} = data;
  const minutes = Math.floor((now-data.today)/60);
  const night = minutes < 360 || minutes >= 1080;
  const hero = document.querySelector('.hero');
  document.body.classList.toggle('night', night);
  hero.classList.toggle('night',night);
  hero.classList.toggle('stale',stale);
  $('scenery').innerHTML = scenery(night);
  $('updated').textContent = state.at ? `${time(state.at)} 更新` : '暂无记录';
  $('hero-time').textContent = time(now);
  $('doing').textContent = stale ? '停住了' : state.doing;
  $('feeling').textContent = stale ? '没有新的记录' : state.feeling;
  const portrait = $('portrait'), scene = state.scene || 'idle';
  const asset = scene === 'asleep' ? (night ? 'asleep' : 'asleep_day')
    : night && nightScenes.has(scene) ? `${scene}_night` : scene;
  const source = `/static/assets/${encodeURIComponent(asset)}.webp`;
  portrait.onerror = () => {
    portrait.onerror = null;
    portrait.src = night ? '/static/assets/idle_night.webp' : '/static/assets/idle.webp';
  };
  if (portrait.getAttribute('src') !== source) portrait.src = source;
  portrait.alt = `dfy · ${$('doing').textContent}`;
  $('rhythm').hidden = !state.night;
  if (state.night) nightHours(state.night);

  $('vitals').replaceChildren(...(state.levels ? vitals.map(([key,label,symbol,words]) => {
    const value = Math.round(level(state.levels,key));
    const grade = words[value < 30 ? 0 : value < 60 ? 1 : value >= 80 ? words.length-1 : 2];
    const change = delta === null ? null : delta[key] * (key === 'clutter' ? -1 : 1);
    const diff = change === null ? '—' : change > 0 ? `↑${change}` : change < 0 ? `↓${-change}` : '持平';
    const button = node('button','',`reading ${key}`);
    button.dataset.focus = key;
    button.title = change === null ? '一小时前没有记录' : '与一小时前相比';
    button.innerHTML = `${icon(symbol)}<span>${label}</span><b>${value}</b>
      <span class="rail"><i style="width:${value}%"></i></span><small>${grade}</small><small>${diff}</small>`;
    button.onclick = () => {
      document.querySelector('[data-plot="levels"]').click();
      $('changes').scrollIntoView({behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
    };
    return button;
  }) : [node('p','暂无身体记录')]));

  const jobs = state.jobs || [];
  $('job-count').textContent = `${jobs.length} 件`;
  $('jobs').replaceChildren(...jobs.map(job => {
    const row = node('div','','job');
    row.append(node('em',jobNames[job.state],job.state),node('span',job.want),node('small',time(job.at)));
    return row;
  }));
  if (!jobs.length) $('jobs').append(node('p','现在空闲','empty'));
}

// 同一窗口投影到时间带的百分比和 SVG 的 1000 个单位。
const startAt = () => data.selected + offset;
const percent = at => (at-startAt()) / span * 100;
const x = at => percent(at)*10;
const weekday = at => '周'+'日一二三四五六'[new Date(date(at)).getUTCDay()];
const spent = () => data.bill.details.reduce((sum,row) => sum+row.cost,0);
const counts = row => `他 ${row.him} 条 · 她 ${row.her} 条`;
function label(text,color) {
  const item = node('span',text), dot = node('i');
  dot.style.background = color;
  item.prepend(dot);
  return item;
}
function showDay() {
  const {today,selected:day,earliest,days,messages} = data;
  const [,month,d] = date(day).split('-');
  $('day-title').textContent = day===today ? '今天' : `${month}月${d}日 ${weekday(day)}`;
  $('previous-day').disabled = day===earliest;
  $('next-day').disabled = $('back-today').disabled = day===today;
  const picker = $('day-picker');
  picker.min = date(earliest);
  picker.max = date(today);
  picker.value = date(day);
  $('week-toggle').hidden = days.length < 2;
  $('week').replaceChildren(...days.slice(1).map(item => {
    const button = node('button',weekday(item.start),'week-day'), thin = node('span','','thin');
    button.dataset.focus = `day-${item.start}`;
    button.setAttribute('aria-label',`查看 ${date(item.start)}`);
    button.setAttribute('aria-pressed',String(item.start===day));
    for (const part of item.timeline) {
      const bar = node('i','',modes[part.doing]);
      bar.style.width = `${(part.end-part.start)/DAY*100}%`;
      thin.append(bar);
    }
    button.append(thin);
    button.onclick = () => chooseDay(item.start);
    return button;
  }));
  const totals = new Map();
  for (const part of data.timeline) totals.set(part.doing,(totals.get(part.doing)||0)+part.end-part.start);
  $('day-details').replaceChildren(...Array.from(totals,([name,seconds]) =>
    label(`${name} ${duration(seconds)}`,`var(--${modes[name]})`)));
  $('day-total').textContent = `${messages ? counts(messages) : '暂无消息记录'} · 花了 ${money(spent())}`;
}
function detail(part) {
  const stamina = part.stamina_start===null ? '' : ` · 体力 ${Math.round(part.stamina_start)} → ${Math.round(part.stamina_end)}`;
  return `${time(part.start)}–${endTime(part.end)} · ${part.doing} · ${duration(part.end-part.start)}${stamina}`;
}
function showWindow() {
  const start = startAt(), end = start+span;
  const visible = data.timeline.filter(part => part.end>start && part.start<end);
  $('segments').replaceChildren(...visible.map(part => {
    const button = node('button','',`segment ${modes[part.doing]}`);
    const from = Math.max(start,part.start), to = Math.min(end,part.end);
    button.style.left = `${percent(from)}%`;
    button.style.width = `${(to-from)/span*100}%`;
    button.dataset.focus = `span-${part.start}`;
    button.setAttribute('aria-label',detail(part));
    button.onfocus = () => setCursor(from);
    button.onclick = event => { if (!event.detail) setCursor(from); };
    return button;
  }));
  $('needle').hidden = data.now<start || data.now>end;
  $('needle').style.left = `${percent(data.now)}%`;
  for (const axis of document.querySelectorAll('.hours')) {
    axis.replaceChildren(...Array.from({length:5},(_,i) => node('span',endTime(start+span*i/4))));
  }
  $('zoom-out').disabled = span===DAY;
  $('zoom-in').disabled = span===3600;
  for (const track of tracks) track.classList.toggle('zoomed',span<DAY);
  showChart();
}

const step = () => mobile.matches ? 1200 : 600;
const bucket = at => data.selected + Math.floor((at-data.selected)/step())*step();
const messageColors = {him:'var(--make)',her:'var(--chat)'};
let bins, providers;
const companyColor = name => `var(--provider-${providers.indexOf(name)%6})`;
function showChart() {
  const svg = $('chart').querySelector('svg'), summary = $('chart-summary');
  svg.replaceChildren();
  $('provider-legend').replaceChildren();
  let scale;
  if (plot==='levels') {
    scale = [100,50,0];
    summary.replaceChildren(...vitals.map(([key,name]) => label(name,`var(--${key})`)));
    for (const [key] of vitals) {
      const color = `var(--${key})`;
      let points = [], previous;
      function draw() {
        if (!points.length) return;
        svg.append(svgNode('polyline',{points:points.join(' '),stroke:color}));
        const [cx,cy] = points.at(-1).split(',');
        svg.append(svgNode('circle',{cx,cy,r:3,fill:color}));
        points = [];
      }
      for (const row of data.charts) {
        if (row.level_at-previous>600) draw();
        points.push(`${x(row.level_at)},${135-level(row.levels,key)*1.3}`);
        previous = row.level_at;
      }
      draw();
    }
  } else if (plot==='messages') {
    bins = new Map();
    for (const row of data.charts) {
      if (!row.messages) continue;
      const at = bucket(row.at);
      if (!bins.has(at)) bins.set(at,{him:0,her:0});
      const bin = bins.get(at);
      bin.him += row.messages.him;
      bin.her += row.messages.her;
    }
    summary.replaceChildren(...(data.messages ? [
      label(`他 ${data.messages.him} 条`,messageColors.him),
      label(`她 ${data.messages.her} 条`,messageColors.her),
      node('small',`每 ${step()/60} 分钟`)
    ] : [node('span','暂无消息记录')]));
    const max = Math.max(1,...Array.from(bins.values(),row => Math.max(row.him,row.her)));
    scale = [max,0];
    const width = step()/span*1000;
    for (const [at,row] of bins) {
      for (const who of ['him','her']) {
        const height = row[who]/max*130;
        svg.append(svgNode('rect',{x:x(at)+width*(who==='him' ? .06 : .51),y:135-height,
          width:width*.43,height,fill:messageColors[who]}));
      }
    }
  } else {
    summary.textContent = `合计 ${money(spent())}`;
    const names = providers.filter(name => data.hourly.some(row => name in row.providers));
    $('provider-legend').replaceChildren(...names.map(name => label(name,companyColor(name))));
    const max = Math.max(.0001,...data.hourly.map(row => Object.values(row.providers).reduce((a,b)=>a+b,0)));
    scale = [money(max),0];
    const width = 3600/span*1000;
    for (const row of data.hourly) {
      let y = 135;
      for (const name of names) {
        if (!(name in row.providers)) continue;
        const height = row.providers[name]/max*130;
        y -= height;
        svg.append(svgNode('rect',{x:x(row.at)+width*.06,y,width:width*.88,height,fill:companyColor(name)}));
      }
    }
  }
  $('scale').replaceChildren(...scale.map(value => node('span',value)));
  setCursor(cursor);
}

function setCursor(at) {
  cursor = clamp(at,startAt(),startAt()+span-1);
  for (const line of document.querySelectorAll('.cursor')) line.style.left = `${percent(cursor)}%`;
  const part = data.timeline.find(row => cursor>=row.start && cursor<row.end);
  $('segment-detail').textContent = part ? detail(part) : `${time(cursor)} · 还没到`;
  let reading;
  if (plot==='levels') {
    const row = data.charts.findLast(r => r.level_at<=cursor && cursor-r.level_at<600);
    const values = row ? vitals.map(([key,name]) => `${name} ${Math.round(level(row.levels,key))}`).join(' · ') : '暂无身体记录';
    reading = `${time(cursor)} · ${values}`;
  } else if (plot==='messages') {
    const start = bucket(cursor), bin = bins.get(start);
    reading = `${time(start)}–${endTime(start+step())} · ${bin ? counts(bin) : '没有记录'}`;
  } else {
    const hour = data.selected+Math.floor((cursor-data.selected)/3600)*3600;
    const row = data.hourly.find(r => r.at===hour);
    const amounts = row ? Object.entries(row.providers).map(([name,value]) => `${name} ${money(value)}`).join(' · ') : '没有花费';
    reading = `${time(hour)}–${endTime(hour+3600)} · ${amounts}`;
  }
  $('chart-value').textContent = reading;
}

function setWindow(left,width) {
  span = width;
  offset = clamp(Math.round(left/60)*60,0,DAY-span);
  showWindow();
}
function zoom(factor,anchor) {
  const width = clamp(span*factor,3600,DAY);
  setWindow(anchor-data.selected-(anchor-startAt())*width/span,width);
}
$('zoom-in').onclick = () => zoom(.5,cursor);
$('zoom-out').onclick = () => zoom(2,cursor);
const tracks = document.querySelectorAll('.track');
for (const track of tracks) {
  let drag;
  const atPointer = event => {
    const bounds = track.getBoundingClientRect();
    return startAt()+(event.clientX-bounds.left)/bounds.width*span;
  };
  track.addEventListener('wheel',event => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    const at = atPointer(event);
    setCursor(at);
    zoom(event.deltaY<0 ? .5 : 2,at);
  },{passive:false});
  track.onpointerdown = event => {
    if (event.button!==0) return;
    event.preventDefault();
    setCursor(atPointer(event));
    if (span<DAY) {
      drag = {x:event.clientX,left:offset};
      track.setPointerCapture(event.pointerId);
    }
  };
  track.onpointermove = event => {
    if (drag) setWindow(drag.left-(event.clientX-drag.x)/track.clientWidth*span,span);
    setCursor(atPointer(event));
  };
  track.onlostpointercapture = () => { drag = null; };
}
$('chart').onkeydown = event => {
  if (!['ArrowLeft','ArrowRight'].includes(event.key)) return;
  event.preventDefault();
  const interval = plot==='messages' ? step() : plot==='cost' ? 3600 : 600;
  setCursor(cursor + (event.key==='ArrowLeft' ? -interval : interval));
};

const opened = new Set(), historyBills = new Map();
let initialized = false;
function billDetails(content,details) {
  if (!details.length) {
    content.replaceChildren(node('p','这一天没有调用记录','empty'));
    return;
  }
  const share = node('div','','share'), amounts = new Map();
  const rows = details.map(row => {
    amounts.set(row.provider,(amounts.get(row.provider)||0)+row.cost);
    const item = node('div','','bill-item');
    const name = label(`${row.provider} · ${row.purpose}`,companyColor(row.provider));
    const calls = node('span',`${row.calls} 次 · 失败 ${row.failed} 次`,row.failed ? 'bad' : '');
    name.append(node('small',row.model || '型号未记录'));
    calls.append(node('small',`输入 ${row.read} · 输出 ${row.written} token`));
    item.append(name,calls,node('b',money(row.cost)));
    return item;
  });
  const total = details.reduce((sum,row) => sum+row.cost,0);
  for (const [name,cost] of amounts) {
    const bar = node('i');
    bar.style.width = total ? `${cost/total*100}%` : '0';
    bar.style.background = companyColor(name);
    bar.title = `${name} ${money(cost)}`;
    share.append(bar);
  }
  content.replaceChildren(share,...rows);
}
async function loadBill(day,content) {
  if (day===date(data.selected)) return billDetails(content,data.bill.details);
  if (historyBills.has(day)) {
    billDetails(content,historyBills.get(day));
    if (day!==date(data.today)) return;
  } else content.textContent = '读取中';
  let bill;
  try {
    const response = await fetch(`/api/bill?day=${dayAt(day)}`,{cache:'no-store'});
    if (!response.ok) throw Error('账目读不到');
    bill = await response.json();
  } catch {
    content.textContent = '账目读不到，重新展开再试';
    return;
  }
  historyBills.set(day,bill.details);
  billDetails(content,bill.details);
}

function showCosts() {
  const daily = group==='days', rows = [...data.bill[group]];
  rows.sort(daily ? (a,b)=>b.name.localeCompare(a.name) : (a,b)=>b.cost-a.cost);
  if (daily && rows.length && !initialized) {
    opened.add(rows[0].name);
    initialized = true;
  }
  $('costs').replaceChildren(...rows.map(({name,cost}) => {
    const row = node(daily?'summary':'div','','cost'), bar = node('div','','bar'), fill = node('i');
    const ratio = data.bill.total ? cost/data.bill.total*100 : 0;
    fill.style.width = `${ratio}%`;
    if (group==='providers') fill.style.background = companyColor(name);
    bar.append(fill);
    row.append(node('span',name),bar,node('small',`${ratio.toFixed(1)}%`),node('b',money(cost)));
    if (!daily) return row;
    const box = node('details','','cost-day'), content = node('div','','bill-details');
    row.dataset.focus = `bill-${name}`;
    box.append(row,content);
    box.open = opened.has(name);
    if (box.open) loadBill(name,content);
    box.ontoggle = () => {
      if (!box.isConnected) return;
      if (box.open && !opened.has(name)) {
        opened.add(name);
        loadBill(name,content);
      } else if (!box.open) opened.delete(name);
    };
    return box;
  }));
  if (!rows.length) $('costs').append(node('p','暂无调用记录','empty'));
}
function showMachine() {
  $('total').textContent = money(data.bill.total);
  const currencies = {USD:'$',CNY:'¥'};
  $('balances').replaceChildren(...Object.entries(data.state.balances || {}).map(([name,balance]) => {
    const box = node('div','','balance');
    const values = balance.amounts.map(([amount,unit]) => `${currencies[unit] || unit+' '}${amount.toFixed(2)}`);
    box.append(node('strong',name),node('b',values.join(' · ')));
    if (balance.at!==null) box.append(node('small',`${balance.error?'旧余额 · ':''}${stamp(balance.at)} 查到`));
    if (balance.error) box.append(node('p',`${stamp(balance.checked)} 查询失败 · ${balance.error}`,'bad'));
    return box;
  }));
  if (!$('balances').children.length) $('balances').append(node('p','暂无余额记录','empty'));
  const asks = data.state.asks || [], troubles = data.state.troubles || [];
  const categories = [
    ['QQ',asks.filter(text=>/QQ/i.test(text))],['Discord',asks.filter(text=>/Discord/i.test(text))],
    ['网站',asks.filter(text=>!/QQ|Discord/i.test(text))],['模型',data.bill.failing.map(name=>`${name} 没叫通`)],
    ['没发出去的',troubles.map(([at,text])=>`${time(at)} ${text}`)],['她的连接',data.stale?['没有新的记录']:data.state.online?[]:['暂时连不上']]
  ];
  $('services').replaceChildren(...categories.map(([title,items])=>{const box=node('div','','service'+(items.length?' bad':''));box.append(node('h3',title),node('p',items.join('；') || '正常'));return box;}));
  $('cpu').textContent = `处理器 ${data.host.cpu}%`;
  $('disk').textContent = `硬盘可用 ${(data.host.disk_free/1024**3).toFixed(1)} / ${(data.host.disk_total/1024**3).toFixed(1)} GB`;
  $('memory').textContent = `内存可用 ${(data.host.memory_free/1024**3).toFixed(1)} / ${(data.host.memory_total/1024**3).toFixed(1)} GB`;
  const runtime=data.state.runtime;
  $('runtime').textContent = runtime ? `本次启动 ${stamp(runtime.started)} · 版本 ${runtime.version} · ${runtime.unexpected===null?'上次停机没有记录':runtime.unexpected?'上次意外停止':'上次正常停止'}` : '还没有启动记录';
  showCosts();
}
function render(next) {
  const focus = document.activeElement.dataset.focus, scroll = window.scrollY;
  const previous = cursor===null ? null : cursor-data.selected;
  data = next;
  zone = data.timezone;
  providers = data.bill.providers.map(row => row.name).sort();
  historyBills.set(date(data.selected),data.bill.details);
  const at = previous===null ? Math.min(data.now-1,data.selected+DAY-1) : data.selected+previous;
  cursor = at;
  showIssues(data.issues);
  showHero();
  showDay();
  showWindow();
  showMachine();
  if (focus) document.querySelector(`[data-focus="${focus}"]`)?.focus({preventScroll:true});
  setCursor(at);
  window.scrollTo(0,scroll);
}
function chooseDay(day) {
  if (day===data.selected) return;
  selected = day===data.today ? null : day;
  refresh();
}
function tabs(selector, activate) {
  const buttons = [...document.querySelectorAll(selector)];
  for (const button of buttons) {
    button.onclick = () => {buttons.forEach(b=>{b.setAttribute('aria-selected',String(b===button));b.tabIndex=b===button?0:-1;});activate(button);};
    button.onkeydown = event => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const index = event.key==='Home'?0:event.key==='End'?buttons.length-1:(buttons.indexOf(button)+(event.key==='ArrowRight'?1:-1)+buttons.length)%buttons.length;
      buttons[index].focus();buttons[index].click();
    };
  }
}
tabs('[data-page]',button=>{for(const name of ['her','machine'])$(name).hidden=button.dataset.page!==name;});
tabs('[data-group]',button=>{group=button.dataset.group;if(data)showCosts();});
$('previous-day').onclick=()=>chooseDay(data.selected-DAY);
$('next-day').onclick=()=>chooseDay(data.selected+DAY);
$('back-today').onclick=()=>chooseDay(data.today);
$('day-picker').onchange = event => {
  const picker = event.target;
  if (picker.value && picker.validity.valid) chooseDay(dayAt(picker.value));
  else picker.value = date(data.selected);
};
tabs('[data-plot]',button => {
  plot = button.dataset.plot;
  if (data) showChart();
});
$('alert').onclick = () => {
  $('issues').hidden = !$('issues').hidden;
  $('alert').ariaExpanded = String(!$('issues').hidden);
};
$('week-toggle').onclick = () => {
  $('week').hidden = !$('week').hidden;
  $('week-toggle').ariaExpanded = String(!$('week').hidden);
  $('week-toggle').textContent = $('week').hidden ? '看一周 ▾' : '收起 ▴';
};
mobile.addEventListener('change',() => { if (data) showChart(); });

async function refresh() {
  clearTimeout(timer);
  const id = ++requestId;
  let next;
  try {
    let response = await fetch(`/api/status${selected===null?'':`?day=${selected}`}`,{cache:'no-store'});
    if (id!==requestId) return;
    if (response.status===401) {location.replace('/');return;}
    if (response.status===400 && selected!==null) {selected=null;cursor=null;response=await fetch('/api/status',{cache:'no-store'});}
    if (!response.ok) throw Error('状态读不到');
    next = await response.json();
  } catch(error) {
    if (id===requestId) {showIssues(['状态读不到，看看服务还在不在。']);$('updated').textContent='连接已中断';document.querySelector('.hero').classList.add('stale');}
    return;
  } finally {
    if (id===requestId) timer=setTimeout(refresh,30000);
  }
  if (id===requestId) render(next);
}
refresh();
