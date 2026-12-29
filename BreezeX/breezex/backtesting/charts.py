"""Standalone SVG charts for the executed backtest report."""
from html import escape
import json

from ..exceptions import ValidationError


def _number(value):
    return f"{value:,.2f}"


def _chart(values, dates, name, *, baseline=0, bars=False, percent=False):
    low, high = min(min(values), baseline), max(max(values), baseline)
    if low == high:
        padding = max(1, abs(low) * .0001)
        low -= padding
        if not percent:
            high += padding
    height = 220 if name == "Equity" else 128
    width = 880
    n = len(values)

    def y(value):
        return 14 + height * (high - value) / (high - low)

    def x(i):
        return 112 + width * ((i + .5) / n if bars or n == 1 else i / (n - 1))

    base = y(baseline)
    color = "#c14c38" if percent else "#007965"
    parts = [f'<svg viewBox="0 0 1020 {height + 58}" role="img" aria-label="{name}">',
             f'<defs><linearGradient id="g{name}" x2="0" y2="1">'
             f'<stop stop-color="{color}" stop-opacity=".19"/><stop offset="1" '
             f'stop-color="{color}" stop-opacity=".02"/></linearGradient></defs>']
    for i in range(5 if height == 220 else 3):
        value = high - (high - low) * i / (4 if height == 220 else 2)
        pos = y(value)
        label = f"{value:,.2f}" if abs(value) < 1e8 else f"{value:.2e}"
        parts.append(f'<path d="M112 {pos:.2f}h880" stroke="#dfe7ea"/>'
                     f'<text x="100" y="{pos+5:.2f}" text-anchor="end">{label}{"%" if percent else ""}</text>')
    parts.append(f'<path d="M112 {base:.2f}h880" stroke="#8397a2" stroke-dasharray="5 4"/>')
    if bars:
        bar_width = min(65, width / n * .78)
        for i, value in enumerate(values):
            fill = "#007965" if value >= 0 else "#c14c38"
            parts.append(f'<rect x="{x(i)-bar_width/2:.2f}" y="{min(base,y(value)):.2f}" '
                         f'width="{bar_width:.4f}" height="{abs(y(value)-base):.2f}" fill="{fill}">'
                         f'<title>{dates[i]} · ₹{_number(value)}</title></rect>')
    else:
        points = " ".join(f"{x(i):.3f},{y(v):.3f}" for i, v in enumerate(values))
        floor = base if percent else y(low)
        parts.append(f'<polygon points="{x(0)},{floor} {points} {x(n-1)},{floor}" fill="url(#g{name})"/>'
                     f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2.6" '
                     f'stroke-linejoin="round"/><circle cx="{x(n-1)}" cy="{y(values[-1])}" r="4" fill="{color}"/>'
                     f'<path class="cursor" d="M0 14v{height}" stroke="#31475e" stroke-dasharray="3 3" '
                     f'transform="translate({x(n-1)} 0)"/>')
    count = min(5, n)
    for j in range(count):
        i = round(j * (n - 1) / max(1, count - 1))
        anchor = "middle" if count == 1 else "start" if j == 0 else "end" if j == count-1 else "middle"
        parts.append(f'<text x="{x(i)}" y="{height+43}" text-anchor="{anchor}">{dates[i]}</text>')
    return "".join(parts) + "</svg>"


def dashboard(report, title):
    if not isinstance(title, str) or not title.strip():
        raise ValidationError("Use a nonempty dashboard title.")
    title = escape(title)
    s, eq, daily = report["summary"], report["equity"], report["daily"]
    dates = [t.strftime("%d %b %H:%M") for t in eq.candle_end]
    points = [[t.strftime("%Y-%m-%d %H:%M"), _number(v), _number(d), _number(p)]
              for t, v, d, p in zip(eq.candle_end, eq.equity, eq.drawdown, eq.drawdown_pct)]
    cards = [("Closing equity", "₹" + _number(s["closing_equity"])),
             ("Total return", _number(s["return_pct"]) + "%"),
             ("Max drawdown", _number(s["max_drawdown_pct"]) + "%"),
             ("Closed trades", s["closed_trades"])]
    tiles = "".join(f"<div>{k}<strong>{v}</strong></div>" for k, v in cards)
    curve = _chart(list(map(float, eq.equity)), dates, "Equity", baseline=float(s["initial_capital"]))
    depth = _chart([-float(v) if v else 0 for v in eq.drawdown_pct], dates, "Drawdown", percent=True)
    changes = _chart(list(map(float, daily.equity_change)), [str(d) for d in daily.date], "Daily", bars=True)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{_STYLE}</style><main>
<header>BREEZEX &nbsp; / &nbsp; BACKTEST &nbsp; · &nbsp; {escape(s["mode"])}</header>
<h1>{title}</h1><p>{escape(s["strategy"])} &nbsp; · &nbsp; {points[0][0]} — {points[-1][0]} IST
 &nbsp; · &nbsp; {len(points):,} candles</p>
<section class="tiles">{tiles}</section>
<section><h2>Equity curve <small>INR · dashed line at initial capital ₹{_number(s["initial_capital"])}</small></h2>
<div class="track">{curve}</div>
<h2>Drawdown <small>Below the running equity peak</small></h2>
<div class="track">{depth}</div>
<div id="inspect" hidden><output id="readout"></output>
<input aria-label="Inspect candle" type="range" min="0" max="{len(points)-1}" value="{len(points)-1}"></div>
</section><section><h2>Daily equity change <small>INR · includes open positions</small></h2>
{changes}</section><p>Candle-close equity includes open P&amp;L and charges. Candles are equally spaced.
 &nbsp; · &nbsp; Open trades {s["open_trades"]} &nbsp; · &nbsp; Charges ₹{_number(s["total_charges"])}</p>
</main><script>const points={json.dumps(points, separators=(',', ':'))};
{_SCRIPT}</script></html>"""


_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f1f5f6;color:#162f44;font:15px system-ui,sans-serif}
main{max-width:1110px;padding:32px 24px;margin:auto}header{color:#007965;letter-spacing:2px;font:bold 12px system-ui}
h1{margin:10px 0 4px;font-size:clamp(25px,4vw,38px);letter-spacing:-1px;overflow-wrap:anywhere}
p,small,.tiles{color:#536877}p{margin:6px 0 18px;overflow-wrap:anywhere}small{font-size:13px;font-weight:400;margin-left:10px}
section{background:white;border:1px solid #dbe4e9;border-radius:14px;margin-bottom:16px;padding:18px 22px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;font-size:13px}
strong{display:block;color:#162f44;font-size:clamp(18px,2.2vw,26px);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
h2{font-size:18px;margin:4px 0 10px}svg{display:block;width:100%;fill:#506775;font:14px system-ui}
.track{cursor:crosshair}#inspect{padding:12px;background:#eef6f5;border-radius:8px;font-variant-numeric:tabular-nums}
input{width:100%;accent-color:#007965;margin:10px 0 0}
@media(max-width:680px){main{padding:16px 8px}.tiles{grid-template-columns:1fr 1fr}section{padding:12px;overflow:auto}
small{display:block;margin:4px 0}svg{min-width:680px}}
@media print{section{break-inside:avoid}#inspect{display:none}}
"""

_SCRIPT = """
const slider=document.querySelector('input'), cursors=document.querySelectorAll('.cursor');
function show(i){
  const [time,value,loss,pct]=points[i], x=points.length===1?552:112+880*i/(points.length-1);
  cursors.forEach(c=>c.setAttribute('transform','translate('+x+' 0)'));
  document.getElementById('readout').textContent=time+' IST   ·   Equity ₹'+value+'   ·   Drawdown ₹'+loss+' ('+pct+'%)';
  slider.value=i;
}
slider.addEventListener('input',()=>show(Number(slider.value)));
document.querySelectorAll('.track svg').forEach(svg=>svg.addEventListener('pointermove',e=>{
  const r=svg.getBoundingClientRect(), x=(e.clientX-r.left)*1020/r.width;
  show(Math.round(Math.max(0,Math.min(1,(x-112)/880))*(points.length-1)));
}));
document.getElementById('inspect').hidden=false;
show(points.length-1);
"""
