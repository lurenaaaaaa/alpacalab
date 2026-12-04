const $ = id => document.getElementById(id);
const node = (tag, value, parent) => {
  const element = document.createElement(tag);
  if (value != null) element.textContent = value;
  if (parent) parent.append(element);
  return element;
};
const pages = ['总览','持仓','行情','下单','当前委托','历史订单','成交与流水','操作记录'];
let page = 0, generation = 0, symbols = [], market = '', selectedOrder = '', filters = {};
const time = value => {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(+date)) return value;
  const format = zone => new Intl.DateTimeFormat('sv-SE', {
    timeZone:zone, year:'numeric',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'
  }).format(date);
  return format('UTC')+' UTC / '+format('Asia/Shanghai')+' 北京';
};
const usd = value => value == null || !Number.isFinite(Number(value)) ? '—'
  : new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(value);
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  });
  const data = await res.json();
  if (res.status === 401 && path !== '/login') showLogin();
  if (!res.ok) throw new Error('HTTP '+(data.http_status || res.status)+' · '+data.error);
  return data;
}
function showLogin() {
  generation++;
  $('login').hidden = false;
  $('desk').hidden = true;
}
async function openDesk(config) {
  symbols = config.symbols;
  market = symbols[0];
  $('signin').reset();
  $('login-error').textContent = '';
  $('login').hidden = true;
  $('desk').hidden = false;
  go(0);
}
$('signin').onsubmit = async event => {
  event.preventDefault();
  const button = event.target.querySelector('button');
  button.disabled = true;
  try {
    await api('/login',Object.fromEntries(new FormData(event.target)));
    await openDesk(await api('/api/config'));
  } catch (error) { $('login-error').textContent = error.message; }
  finally {button.disabled = false;}
};
$('logout').onclick = async () => {
  try {await api('/logout',{});showLogin();}
  catch (error) {$('message').textContent = error.message;}
};
function button(parent, label, action) {
  const element = node('button',label,parent);
  element.type = 'button';
  element.onclick = async () => {
    element.disabled = true;
    try {await action();}
    catch (error) {$('message').textContent = error.message;}
    finally {element.disabled = false;}
  };
  return element;
}
pages.forEach((name,index) => button($('nav'),name,() => go(index)));
function input(parent,label,name,type='text',values=null) {
  const wrapper = node('label',label,parent);
  const field = node(values ? 'select':'input',null,wrapper);
  field.name = name;
  if (values) values.forEach(([value,text]) => {node('option',text,field).value=value;});
  else field.type=type;
  return field;
}
function table(parent, rows, columns, action) {
  if (!rows.length) {node('p','暂无记录',parent);return;}
  const table = node('table',null,node('div',null,parent));
  table.parentNode.className='tablewrap';
  const head=node('tr',null,node('thead',null,table));
  columns.forEach(([name])=>node('th',name,head));
  if (action) node('th','操作',head);
  const body=node('tbody',null,table);
  rows.forEach(row=>{
    const tr=node('tr',null,body);
    columns.forEach(([,key,format])=>{
      const value=typeof key==='function'?key(row):row[key];
      node('td',(format?format(value):value)??'—',tr);
    });
    if (action) action(node('td',null,tr),row);
  });
}
function cards(parent, entries) {
  const grid=node('div',null,parent);
  grid.className='cards';
  for(const [label,value] of entries){
    const card=node('div',label,grid);
    card.className='card';
    node('strong',value,card);
  }
}
function chart(parent,title,points){
  const panel=node('section',null,parent);panel.className='panel';
  node('h2',title,panel);
  points=points.filter(([t,v])=>t&&v!=null&&Number.isFinite(Number(v)));
  if(!points.length){node('p','暂无可绘制数据',panel);return;}
  const canvas=node('canvas',null,panel);canvas.width=900;canvas.height=235;
  canvas.setAttribute('aria-label',title);
  const ctx=canvas.getContext('2d'), values=points.map(([,v])=>Number(v));
  const lo=Math.min(...values),hi=Math.max(...values),span=hi-lo||1;
  ctx.font='14px system-ui';ctx.fillStyle='#52657d';
  for(let i=0;i<4;i++){
    const y=24+i*54;ctx.fillText(usd(hi-i*(hi-lo)/3),5,y);
    ctx.strokeStyle='#dbe5ee';ctx.beginPath();ctx.moveTo(130,y);ctx.lineTo(890,y);ctx.stroke();
  }
  ctx.strokeStyle='#187963';ctx.lineWidth=2;ctx.beginPath();
  values.forEach((v,i)=>{
    const x=values.length===1?510:130+i*760/(values.length-1),y=186-(v-lo)*162/span;
    if(i===0){ctx.moveTo(x,y);}
    else ctx.lineTo(x,y);
    if(values.length===1){ctx.arc(x,y,4,0,2*Math.PI);}
  });
  ctx.stroke();
  node('small',time(points[0][0])+' → '+time(points.at(-1)[0]),panel);
}
const side = value => ({buy:'买入',sell:'卖出'})[value]||value;
const orders = [['提交时间','submitted_at',time],['代码','symbol'],['方向','side',side],
  ['数量','qty'],['限价','limit_price',usd],['成交数量','filled_qty'],['状态','status'],['订单号','id']];
const position = [['代码','symbol'],['数量','qty'],['成本价','avg_entry_price',usd],
  ['最新价','current_price',usd],['市值','market_value',usd],['浮动盈亏','unrealized_pl',usd],
  ['权益占比','weight']];
function go(next,initial={}){
  generation++;page=next;filters=initial;
  $('title').textContent=pages[page];
  $('message').textContent='';
  $('controls').replaceChildren();
  $('content').replaceChildren();
  Array.from($('nav').children).forEach((b,i)=>b.setAttribute('aria-current',i===page?'page':'false'));
  if(page===2){
    const form=node('form',null,$('controls'));form.onsubmit=e=>e.preventDefault();
    const field=input(form,'查看代码','symbol','text',symbols.map(x=>[x,x]));
    field.value=market;
    field.onchange=()=>{market=field.value;refresh();};
    for (const remove of [false,true]) button(form,remove?'移除自选':'加入自选',async()=>{
      await api('/api/watchlist',{symbol:market,remove});await refresh();
    });
  }
  if(page===3) ticket();
  if(page===5||page===6){
    const form=node('form',null,$('controls'));
    input(form,'代码','symbol','text',[['','全部'],...symbols.map(x=>[x,x])]).value=filters.symbol||'';
    if(page===5){
      input(form,'方向','side','text',[['','全部'],['buy','买入'],['sell','卖出']]);
      input(form,'状态','state','text',[['','全部'],...['filled','canceled','expired','rejected','replaced','done_for_day'].map(x=>[x,x])]);
    }
    const start=input(form,'起始日期（UTC）','from','date');
    const end=input(form,'结束日期（UTC）','to','date');
    node('button','筛选',form).type='submit';
    button(form,'清除筛选',()=>{
      for(const field of form.querySelectorAll('input,select'))field.value='';
      filters={};
      $('message').textContent='';
      return refresh();
    });
    form.oninput=()=>$('message').textContent='';
    form.onsubmit=e=>{
      e.preventDefault();
      if(start.value && end.value && start.value>end.value){
        $('message').textContent='起始日期不能晚于结束日期（UTC）';
        end.focus();
        return;
      }
      $('message').textContent='';
      filters=Object.fromEntries(new FormData(form));
      refresh();
    };
  }
  refresh();
}
async function preview(body,path,parent){
  const data=await api(path+'/preview',body);
  parent.replaceChildren();
  parent.className='panel';
  node('h2',path==='/api/orders'?'风控通过 · 等待确认':'撤单预览 · 等待确认',parent);
  const o=data.order;
  node('p',[o.symbol,side(o.side),o.qty,usd(o.limit_price),data.notional&&('名义金额 '+usd(data.notional)),o.id].filter(Boolean).join(' · '),parent);
  node('small','预览两分钟内有效。',parent);
  button(parent,'确认提交',async()=>{
    const result=await api(path,{confirm:true,preview_id:data.preview_id});
    selectedOrder=result.id;
    go(path==='/api/orders'?4:5);
    $('message').textContent='Alpaca 已受理 · '+result.id;
  });
}
function ticket(){
  const controls=$('controls');
  node('p','美股常规时段为美东 09:30 至 16:00。北京时间冬令时为 22:30 至次日 05:00，夏令时提前一小时。',controls);
  const form=node('form',null,controls);
  input(form,'代码','symbol','text',symbols.map(x=>[x,x]));
  input(form,'方向','side','text',[['buy','买入'],['sell','卖出']]);
  for(const [name,label] of [['qty','数量'],['limit_price','限价（USD）']]){
    const field=input(form,label,name,'number');field.step='any';field.required=true;
  }
  const submit=node('button','预览限价单',form);submit.type='submit';
  const box=node('section',null,controls);
  form.oninput=()=>box.replaceChildren();
  form.onsubmit=async e=>{
    e.preventDefault();box.replaceChildren();submit.disabled=true;$('message').textContent='';
    const body=Object.fromEntries(new FormData(form));
    try{await preview(body,'/api/orders',box);}
    catch(error){$('message').textContent=error.message;}
    finally{submit.disabled=false;}
  };
}
async function render(target,current){
  const q=new URLSearchParams(Object.entries(filters).filter(([,v])=>v)).toString();
  if(current===0){
    const [a,p,o,h,s]=await Promise.all(['/api/overview','/api/positions','/api/orders?status=open','/api/history','/api/strategies'].map(x=>api(x)));
    cards(target,[['权益',usd(a.equity)],['现金',usd(a.cash)],['购买力',usd(a.buying_power)],
      ['持仓市值',usd(a.long_market_value)],['当日盈亏',a.last_equity==null?'—':usd(Number(a.equity)-Number(a.last_equity))],
      ['未完成订单',o.length]]);
    node('p','最近快照 '+time(h[0]?.time)+(h[0]?.error?' · '+h[0].error:''),target);
    chart(target,'权益曲线',h.slice(0,500).reverse().map(x=>[x.time,x.equity]));
    node('h2','持仓摘要',target);table(target,weighted(p,a),position);
    const paper=s.mode==='alpaca_paper';
    node('h2',paper?'BTC / ETH · Alpaca Paper 策略':'BTC / ETH 模拟策略',target);
    const state=s.state, market=state.market||{}, wallet=state.portfolio||{};
    node('p',state.status?.error|| (state.status?'行情采样正常':'等待行情') ,target);
    if(state.status)node('small',time(state.status.time),target);
    if(!paper&&state.portfolio)cards(target,[['模拟现金',usd(wallet.cash)],['BTC 数量',Number(wallet['BTC/USD']).toFixed(8)],
      ['ETH 数量',Number(wallet['ETH/USD']).toFixed(8)],['BTC 小时开盘',usd(market.open)],['BTC 小时最高',usd(market.high)],
      ['BTC 最新',usd(market.btc)],['模拟权益',usd(Number(wallet.cash)+wallet['BTC/USD']*market.btc+wallet['ETH/USD']*market.eth)]]);
    if(paper) table(target,s.orders,[['时间','time',time],['代码','symbol'],['方向','side',side],
      ['委托编号','client_id'],['Alpaca 订单号','order_id'],['状态','status'],['成交数量','filled_qty'],
      ['成交金额','filled_notional',usd],['未对冲金额','unhedged',usd],['错误','error']]);
    else table(target,s.trades,[['时间','time',time],['代码','symbol'],['方向','side',side],['数量','qty'],
      ['价格','price',usd],['名义金额','notional',usd],['规则','source']]);
  }else if(current===1){
    const [p,a]=await Promise.all([api('/api/positions'),api('/api/overview')]);
    table(target,weighted(p,a),position,(cell,row)=>button(cell,'查看成交',()=>go(6,{symbol:row.symbol})));
  }else if(current===2){
    const chosen=market;
    const [watch,s,bars]=await Promise.all([api('/api/watchlist'),api('/api/quotes/'+chosen),api('/api/bars/'+chosen)]);
    const group=node('p','自选 · ',target);
    watch.forEach(row=>button(group,row.symbol,()=>{
      market=row.symbol;$('controls').querySelector('select').value=market;refresh();
    }));
    if(!watch.length)node('span','暂无',group);
    const quote=s.latestQuote||{}, daily=s.dailyBar||{};
    cards(target,[['买价',usd(quote.bp)],['卖价',usd(quote.ap)],
      ['价差',quote.ap&&quote.bp?usd(quote.ap-quote.bp):'—'],
      ...[['开','o'],['高','h'],['低','l'],['收','c']].map(([label,key])=>['当日'+label,usd(daily[key])])]);
    node('p','行情时间 '+time(quote.t),target);
    chart(target,'最近 30 个交易日收盘价',bars.map(b=>[b.t,b.c]));
  }else if(current===4||current===5){
    const rows=await api('/api/orders?status='+(current===4?'open':'closed')+'&'+q);
    if(current===4 && selectedOrder){
      const selected=rows.find(x=>x.id===selectedOrder);
      if(selected){node('h2','刚提交的订单',target);table(target,[selected],orders);}
      else node('p','最近受理订单 '+selectedOrder+'。可在历史订单中查询。',target);
    }
    table(target,rows,orders,current===4?(cell,row)=>button(cell,'预览撤单',async()=>{
      const stable=node('section',null,$('controls'));
      $('controls').replaceChildren(stable);
      await preview({},'/api/orders/'+row.id+'/cancel',stable);
    }):null);
  }else if(current===6){
    const range=new URLSearchParams(Object.entries(filters).filter(([k,v])=>k!=='symbol'&&v));
    const [f,h]=await Promise.all([api('/api/fills?'+q),api('/api/history?'+range)]);
    node('h2','成交明细',target);
    table(target,f,[['时间','transaction_time',time],['代码','symbol'],['方向','side',side],
      ['数量','qty'],['价格','price',usd]]);
    node('h2','账户流水',target);
    table(target,h,[['时间','time',time],['权益','equity',usd],['现金','cash',usd],
      ['购买力','buying_power',usd],['持仓市值','market_value',usd],['错误','error']]);
  }else if(current===7){
    const rows=await api('/api/audit');
    table(target,rows,[['时间','time',time],['动作','action'],['代码','symbol'],['方向','side',side],
      ['数量','qty'],['限价','limit_price',usd],['已发请求','submitted',x=>x?'是':'否'],
      ['HTTP','http_status'],['订单号','order_id'],['错误','error']]);
  }
}
function weighted(positions,account){
  return positions.filter(p=>Number(p.qty)!==0).map(p=>({...p,
    weight:Number(account.equity)?(100*p.market_value/account.equity).toFixed(2)+'%':'—'}));
}
async function refresh(){
  if($('desk').hidden)return;
  const id=++generation,current=page,target=document.createDocumentFragment();
  api('/api/health').then(h=>{
    if(id===generation)$('health').textContent='密钥尾号 '+h.key_suffix+' · '+(h.connected?'连接正常':'连接失败 · '+h.http_status+' '+h.error);
  }).catch(error=>{if(id===generation)$('health').textContent=error.message;});
  try{
    await render(target,current);
    if(id===generation)$('content').replaceChildren(target);
  }catch(error){
    if(id===generation)$('content').replaceChildren(node('p',error.message));
  }
}
setInterval(refresh,15000);
setInterval(()=>$('clock').textContent=time(new Date()),1000);
api('/api/config').then(openDesk).catch(()=>showLogin());
