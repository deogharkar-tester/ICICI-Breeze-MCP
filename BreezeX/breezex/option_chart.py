"""Self-contained interactive HTML for a resolved expiry payoff."""
from html import escape
import json
import os
from pathlib import Path

from .exceptions import ValidationError


def _value(amount):
    return "Unlimited" if amount.is_infinite() else f"₹{amount:,.2f}"


def _level(value):
    return "∞" if value.is_infinite() else f"{value:,.6f}".rstrip("0").rstrip(".")


def dashboard(report, symbol, title=None):
    if title is None:
        title = report["name"]
    if not isinstance(title, str) or not title.strip():
        raise ValidationError("Supply a nonempty chart title.")
    title = escape(title.strip())
    roots, labels = [], []
    for root in report["breakevens"]:
        bounds = root if isinstance(root, tuple) else (root,)
        labels.append(" – ".join(map(_level, bounds)))
        roots.extend(float(x) for x in bounds if x.is_finite())
    legs, rows = [], []
    for name, leg in report["legs"].items():
        stock = leg["instrument"] == "EQ"
        entry = leg["entry_price"] if stock else leg["premium"]
        legs.append(dict(k=None if stock else float(leg["strike"]), units=leg["units"],
                         call=leg["instrument"] == "CE", price=float(entry)))
        rows.append(f'<tr><th><span id="key{len(rows)}"></span>{escape(name)}</th><td>{escape(leg["symbol"])}</td>'
                    f'<td>{leg["direction"]}</td><td>{abs(leg["units"])}</td>'
                    f'<td>{_value(entry)}</td><td id="leg{len(rows)}"></td></tr>')
    data = json.dumps(dict(legs=legs, roots=roots, costs=float(report["total_costs"]),
                           tail=report["tail_slope"]), allow_nan=False)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} | BreezeX</title><style>{_CSS}</style></head>
<body><main>
<header><b>BreezeX &nbsp; / &nbsp; OPTIONS</b><span>Expiry &nbsp; {report['expiry']}</span></header>
<h1>{title}</h1><p>{escape(symbol)} · Expiry payoff · Fixed contracts and entry prices</p>
<section>
<div>Maximum profit<strong class="gain">{_value(report['max_profit'])}</strong></div>
<div>Maximum loss<strong class="loss">{_value(report['max_loss'])}</strong></div>
<div>Breakeven prices<strong>{' · '.join(labels) or 'None'}</strong></div>
<div>Net premium<strong>{_value(report['net_premium'])}</strong></div>
</section>
<article>
<div class="tools"><label>Expiry price (₹) <input id="price" type="number" min="0" step="any"></label>
<div>Net P&amp;L <strong id="pnl" aria-live="polite"></strong></div>
<button id="reset">Reset view</button><button id="wide">Wider range</button></div>
<noscript>Enable JavaScript to explore the chart and scenario table.</noscript>
<svg id="plot" role="img" aria-label="Expiry profit and loss in rupees by underlying price"></svg>
<input aria-label="Underlying price at expiry" id="slider" type="range" step="any">
<div class="tools"><span class="gain">● Profit</span><span class="loss">● Loss</span>
<span>◆ Breakeven</span><label><input type="checkbox" id="show"> Show individual legs</label></div>
<p>Move across the chart, drag the slider or enter a price. The visible range is finite.
{'Profit continues upward beyond the last strike.' if report['tail_slope'] > 0 else
 'Loss continues to grow beyond the last strike.' if report['tail_slope'] < 0 else
 'Net P&L is flat above the last strike.'}</p>
</article>
<h2>At the selected price</h2>
<article class="table"><table><thead><tr><th>Leg</th><th>Contract</th><th>Side</th><th>Units</th>
<th>Entry</th><th>Leg P&amp;L</th></tr></thead><tbody>{''.join(rows)}</tbody></table></article>
<p>Leg amounts exclude costs. Net P&amp;L deducts {_value(report['total_costs'])} once.
Positive net premium means a credit. This offline snapshot assumes all legs are held to expiry.</p>
</main><script id="data" type="application/json">{data}</script><script>{_JS}</script></body></html>"""


def export(page, path):
    target = Path(path)
    with open(target, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as output:
        output.write(page)
    return target


_CSS = """
*{box-sizing:border-box}body{margin:0;background:#f2f5f9;color:#172e46;font:15px/1.5 system-ui,sans-serif}
main{max-width:1160px;margin:auto;padding:26px 4%}header,.tools{display:flex;gap:18px;align-items:center;flex-wrap:wrap}
header{justify-content:space-between;border-bottom:1px solid #ccd6df;padding-bottom:16px}
header b{letter-spacing:1px;color:#006a64}h1{margin:20px 0 0;overflow-wrap:anywhere}h2{font-size:19px}
p{color:#51667b;margin:6px 0 18px}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:16px}
section div,article{background:white;border:1px solid #dde5ee;border-radius:14px;padding:18px}
strong{display:block;font-size:21px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.gain{color:#007562}.loss{color:#b32d48}button,input[type=number]{font:inherit;color:inherit;border:1px solid #c5d2df;border-radius:8px;padding:8px;background:white}
button{cursor:pointer}button:hover{background:#edf4fa}input[type=number]{width:135px}input{accent-color:#11665f}
#reset{margin-left:auto}svg{display:block;width:100%;height:340px;cursor:crosshair;touch-action:pan-y}
#slider{display:block;margin:0 16px 16px 78px;width:calc(100% - 94px)}
article p{margin:14px 0 0;font-size:13px}.table{overflow:auto;padding:0}table{width:100%;border-collapse:collapse;white-space:nowrap}
td,th{text-align:left;padding:12px;font-variant-numeric:tabular-nums}thead{background:#17354d;color:white}td:last-child,th:last-child{text-align:right}
@media(max-width:580px){section{grid-template-columns:1fr 1fr}strong{font-size:16px}article,section div{padding:10px}.tools{gap:10px}#reset{margin-left:0}}
"""

_JS = """
const el=id=>document.getElementById(id), plot=el('plot'), slider=el('slider'), price=el('price');
const {legs,roots,costs}=JSON.parse(el('data').textContent);
const gain='#007562',loss='#b32d48',ink='#193750',grid='#dce5ed';
const number=new Intl.NumberFormat('en-IN',{maximumFractionDigits:6});
const money=new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'});
const legPnl=(l,s)=>l.units*((l.k===null?s:Math.max(0,l.call?s-l.k:l.k-s))-l.price);
const net=s=>legs.reduce((v,l)=>v+legPnl(l,s),-costs);
const strikes=[...new Set(legs.filter(l=>l.k!==null).map(l=>l.k))].sort((a,b)=>a-b);
const levels=[...strikes,...roots], left=Math.min(...levels),right=Math.max(...levels);
const mid=(strikes[0]+strikes[strikes.length-1])/2, pad=Math.max((right-left)*0.45,mid*0.002,0.01);
let lo,hi,x,y,guide,dot,current=mid;
function node(tag,attrs,text){
 const n=document.createElementNS('http://www.w3.org/2000/svg',tag);
 for(const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
 if(text!==undefined)n.textContent=text;
 plot.appendChild(n);return n;
}
function line(x1,y1,x2,y2,stroke,dash=''){
 return node('line',{x1,y1,x2,y2,stroke,'stroke-dasharray':dash});
}
function label(x,y,text,anchor='middle'){
 node('text',{x,y,'text-anchor':anchor,'font-size':11,fill:ink},text);
}
function draw(){
 plot.replaceChildren();
 const w=plot.clientWidth||900, r=w-16, steps=Math.max(2,Math.floor((w-94)/110));
 const points=[...new Set([lo,...levels,hi])].sort((a,b)=>a-b);
 const show=el('show').checked,values=points.map(net);
 const colorFor=i=>'hsl('+((210+i*137)%360)+' 55% 46%)';
 legs.forEach((l,i)=>{
  const key=el('key'+i);key.style.color=colorFor(i);key.textContent=show?'━ ':'';
 });
 if(show)for(const l of legs)for(const s of points)values.push(legPnl(l,s));
 const bottom=Math.min(0,...values),top=Math.max(0,...values),space=(top-bottom)*0.1||1;
 x=s=>78+(s-lo)/(hi-lo)*(r-78);
 y=v=>288-(v-bottom+space)/(top-bottom+2*space)*254;
 for(let i=0;i<=4;i++){
  const v=bottom-space+(top-bottom+2*space)*i/4;
  line(78,y(v),r,y(v),grid);label(70,y(v)+4,number.format(Math.round(v*100)/100),'end');
 }
 label(78,16,'P&L (₹)','start');
 for(let i=0;i<=steps;i++){
  const s=lo+(hi-lo)*i/steps;
  label(x(s),308,number.format(s),i===0?'start':i===steps?'end':'middle');
 }
 label((78+r)/2,333,'Underlying at expiry (₹)');
 for(const k of strikes)line(x(k),28,x(k),288,grid,'4 4');
 line(78,y(0),r,y(0),ink);
 for(let i=1;i<points.length;i++){
  const a=points[i-1],b=points[i],v=net(a),t=net(b),m=(v+t)/2;
  const color=Math.abs(m)<1e-8?ink:m>0?gain:loss;
  node('polygon',{points:[[x(a),y(0)],[x(a),y(v)],[x(b),y(t)],[x(b),y(0)]].join(' '),fill:color,opacity:0.1});
  line(x(a),y(v),x(b),y(t),color).setAttribute('stroke-width',3);
 }
 if(show)legs.forEach((l,i)=>node('polyline',{points:points.map(s=>[x(s),y(legPnl(l,s))]).join(' '),
  stroke:colorFor(i),fill:'none','stroke-dasharray':'5 4','stroke-width':2}));
 for(const s of roots)node('rect',{x:x(s)-4,y:y(0)-4,width:8,height:8,fill:ink,transform:'rotate(45 '+x(s)+' '+y(0)+')'});
 guide=line(0,25,0,288,ink,'3 3');dot=node('circle',{r:5,stroke:'white','stroke-width':2});
 slider.min=lo;slider.max=hi;update(current);
}
function amount(id,value){
 const n=el(id),v=Math.abs(value)<0.005?0:value;
 n.textContent=money.format(v);n.className=v>0?'gain':v<0?'loss':'';
}
function update(s){
 if(!Number.isFinite(s)||s<0)return;
 current=s;
 if(s<lo||s>hi){lo=Math.min(lo,s);hi=Math.max(hi,s);draw();return}
 const v=net(s);
 price.value=Number(s.toFixed(6));slider.value=s;
 guide.setAttribute('x1',x(s));guide.setAttribute('x2',x(s));
 dot.setAttribute('cx',x(s));dot.setAttribute('cy',y(v));dot.setAttribute('fill',v>=0?gain:loss);
 amount('pnl',v);legs.forEach((l,i)=>amount('leg'+i,legPnl(l,s)));
}
function reset(){lo=Math.max(0,left-pad);hi=right+pad;current=mid;draw()}
plot.onpointermove=plot.onpointerdown=e=>{
 const box=plot.getBoundingClientRect();
 const fraction=Math.max(0,Math.min(1,(e.clientX-box.left-78)/(box.width-94)));
 update(lo+fraction*(hi-lo));
};
slider.oninput=()=>update(Number(slider.value));
price.onchange=()=>update(price.valueAsNumber>=0?price.valueAsNumber:current);
price.onkeydown=e=>{if(e.key==='Enter')price.blur()};
el('show').onchange=draw;el('reset').onclick=reset;
el('wide').onclick=()=>{const extra=(hi-lo)/2;lo=Math.max(0,lo-extra);hi+=extra;draw()};
window.addEventListener('resize',draw);reset();
"""
