const token=location.hash.slice(1)||sessionStorage.getItem('play-token');
if(location.hash){sessionStorage.setItem('play-token',token);history.replaceState(history.state,'',location.pathname+location.search)}
const el=id=>document.getElementById(id),files=new Map();
const day=at=>new Date(at*1000).toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric'});
const month=at=>new Date(at*1000).toLocaleDateString('zh-CN',{year:'numeric',month:'long'});
const monthKey=at=>{const date=new Date(at*1000);return date.getFullYear()+'-'+String(date.getMonth()+1).padStart(2,'0')};
const firstLine=text=>text.split('\n')[0],searchText=text=>text.normalize('NFKC').toLocaleLowerCase();
const params=()=>new URLSearchParams(location.search);
function node(tag,className='',text=''){const n=document.createElement(tag);n.className=className;n.textContent=text;return n}
function report(error){el('error').textContent=error.message}
async function get(path,options={}){const response=await fetch(path,{...options,headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'}});
  if(response.status===401)throw Error('请从客户端重新打开。');if(!response.ok)throw Error('没读到，刷新一下再试。');return response}
function file(path){if(!files.has(path))files.set(path,get(path).then(r=>r.blob()).then(URL.createObjectURL));return files.get(path)}
const visible=new IntersectionObserver(items=>{for(const item of items)if(item.isIntersecting){visible.unobserve(item.target);item.target.load()}},{rootMargin:'160px'});
function lazyImage(target,path,alt){const img=node('img');img.alt=alt;img.decoding='async';target.append(img);target.load=()=>file(path).then(url=>img.src=url).catch(report);visible.observe(target)}
function group(rows,target,className,render){let last='',list;target.replaceChildren();for(const row of rows){const label=month(row.at);
  if(label!==last){last=label;const section=node('section','month');section.append(node('h2','',label));list=node('div',className);section.append(list);target.append(section)}list.append(render(row))}}
function updateURL(changes,{replace=false,state=null}={}){const url=new URL(location.href);for(const [key,value] of Object.entries(changes)){if(value)url.searchParams.set(key,value);else url.searchParams.delete(key)}history[replace?'replaceState':'pushState'](replace?history.state:state,'',url)}
function navigation(current,counts={}){el('navigation').replaceChildren();for(const [key,title] of Object.entries({images:'画',sounds:'声音',sites:'网页',walk:'走过的街'})){
  const link=node('a','',title);link.id=key+'-tab';const query=params(),url=new URL(key==='walk'?'/walk':'/works?tab='+key,location.origin);
  for(const name of ['q','month'])if(query.get(name))url.searchParams.set(name,query.get(name));link.href=url.pathname+url.search;
  if(key===current)link.setAttribute('aria-current','page');if(key in counts){const count=node('span','',counts[key]);count.id=key+'-count';link.append(count)}el('navigation').append(link)}}
function syncFilters(){const query=params();for(const id of ['q','month','country','prefecture'])if(el(id))el(id).value=query.get(id)||'';if(el('kept'))el('kept').checked=query.has('kept')}
function options(select,all,rows){select.replaceChildren(new Option(all,''),...rows.map(([value,label])=>new Option(label,value)))}
function setupFilters(rows,render){const months=[...new Map(rows.map(row=>[monthKey(row.at),month(row.at)])).entries()].sort((a,b)=>b[0].localeCompare(a[0]));options(el('month'),'全部年月',months);
  el('q').oninput=()=>{history.replaceState(null,'',location.href);updateURL({q:el('q').value},{replace:true});render()};el('month').onchange=()=>{updateURL({month:el('month').value});render()};
  el('clear').onclick=()=>{updateURL({q:null,month:null,country:null,prefecture:null,kept:null,trip:null,visit:null});syncFilters();render()};
  addEventListener('popstate',()=>{syncFilters();render()});syncFilters()}
function matches(row,text){const query=params();return (!query.get('q')||searchText(text).includes(searchText(query.get('q'))))&&(!query.get('month')||monthKey(row.at)===query.get('month'))}
