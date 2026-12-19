import json, html, datetime as dt, sys
S='snap/'
L=lambda n: json.load(open(S+n,encoding='utf-8'))
st=L('m_state.json'); eq=L('m_equity.json'); dec=L('cio_decay.json'); tri=L('cio_triage.json')
th=L('cio_thesis.json'); al=L('cio_allocation.json')
fix=lambda s: html.escape(str(s).replace('Â·','·').replace('Â','')) if s is not None else ''
ist=dt.timezone(dt.timedelta(hours=5,minutes=30))
asof=dt.datetime.fromtimestamp(st['ts'],ist).strftime('%d %b %Y, %H:%M IST')
p=st['pnl']; inr=lambda v:'₹{:,.0f}'.format(v)
pts=[(a,b) for a,b,_ in eq['points']]
# thin the curve
step=max(1,len(pts)//400); pts=pts[::step]+[pts[-1]]
lo=min(b for _,b in pts); hi=max(b for _,b in pts); t0=pts[0][0]; t1=pts[-1][0]
W,H=860,220
xy=' '.join('%.1f,%.1f'%(40+(a-t0)/(t1-t0)*(W-60), 10+(hi-b)/(hi-lo+1e-9)*(H-40)) for a,b in pts)
curve=f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Paper fund value over time"><polyline fill="none" stroke="#0b6bcb" stroke-width="2" points="{xy}"/><text x="40" y="{H-8}" font-size="11" fill="#555">{dt.datetime.fromtimestamp(t0/1000,ist):%d %b}</text><text x="{W-60}" y="{H-8}" font-size="11" fill="#555">{dt.datetime.fromtimestamp(t1/1000,ist):%d %b}</text><text x="2" y="18" font-size="11" fill="#555">{inr(hi)}</text><text x="2" y="{H-30}" font-size="11" fill="#555">{inr(lo)}</text></svg>'
# primary (NAV) book only: never pool it with the shadow research book (audit H-01). Old snapshots lack 'books'.
books=dec.get('books') or {}
tot=books.get('live') or dec['total']
pooled='books' not in dec
# largest fall from a running peak of the NAV path (audit M-09): dd_pct is the drawdown NOW, not the largest
peak=float(p['corpus']); mdd=0.0
for _t,b,_x in eq['points']:
    peak=max(peak,b); mdd=max(mdd,1-b/peak)
mdd=max(mdd*100,float(p.get('max_dd_pct') or 0.0))
def verdict(t):
    s_,e_,c_,n_=t.get('signal_r'),t.get('exec_r'),t.get('charges_r'),t.get('net_r')
    if None in (s_,e_,c_,n_): return 'Not enough closed trades to split the result.'
    if n_>=0: return 'Net positive over this window; with this few sessions that is not evidence of an edge.'
    if s_>0: return 'The signals gained %.2f R a trade; execution (%.2f R) and charges (%.2f R) removed more than that.'%(s_,e_,c_)
    return 'The signals themselves lost %.2f R a trade before costs; execution and charges added to the loss.'%(-s_)
def r(x): return '%+.2f R'%x
dec_rows=''.join(f"<tr><td>{fix(a.get('agent'))}{'' if a.get('book','live')=='live' else ' (shadow)'}</td><td>{a.get('n','')}</td><td>{r(a['signal_r']) if a.get('signal_r') is not None else 'n/a'}</td><td>{r(a['exec_r']) if a.get('exec_r') is not None else 'n/a'}</td><td>{r(a['net_r']) if a.get('net_r') is not None else 'n/a'}</td></tr>" for a in dec['agents'])
tri_rows=''.join(f"<tr><td>{x['n']}</td><td>{fix(x['name'])}</td><td><span class='v {x['verdict']}'>{x['verdict'].replace('_',' ')}</span></td><td>{fix(x['reason'])}</td></tr>" for x in tri['rows'])
cards=''.join(f"<tr><td>{fix(c['sym'])}</td><td>{fix(c['agent'])}</td><td>{fix(c['structure'])}</td><td>{inr(c['net'])}</td><td><span class='v {c['status']}'>{c['status']}</span></td><td>{fix(c['thesis'])}</td></tr>" for c in th['cards'])
cl=al['risk']['clusters'][0] if al['risk']['clusters'] else None
cn=th['book']['counts']
html_doc=f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nexus Alpha: public paper-fund dashboard</title>
<style>body{{font:15px/1.5 system-ui,Segoe UI,sans-serif;margin:0;color:#1b1f24;background:#f6f8fa}}main{{max-width:980px;margin:0 auto;padding:20px}}
h1{{margin:.2em 0}}h2{{margin-top:1.8em;border-bottom:1px solid #d0d7de;padding-bottom:4px}}.note{{background:#fff8c5;border:1px solid #d4a72c;padding:10px 14px;border-radius:6px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}}.card{{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:10px 12px}}.card b{{display:block;font-size:20px}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:13px}}th,td{{border:1px solid #d0d7de;padding:5px 8px;text-align:left;vertical-align:top}}th{{background:#eef1f4}}
.v{{padding:1px 6px;border-radius:10px;font-size:11px;background:#eef1f4}}.REJECTED,.BROKEN{{background:#ffd8d3}}.BUILT_NOW,.INTACT{{background:#d2f4d3}}.DEFERRED,.WATCH{{background:#fff1c2}}svg{{width:100%;height:auto;background:#fff;border:1px solid #d0d7de;border-radius:8px}}.pos{{color:#1a7f37}}.neg{{color:#cf222e}}footer{{margin:2em 0;color:#555;font-size:13px}}</style></head><body><main>
<h1>Nexus Alpha: public paper-fund dashboard</h1>
<p class="note"><b>Delayed snapshot, simulated money.</b> Taken {asof} from the Tangirala Terminal's paper fund (₹50 lakh, no real orders, no real money). It is not live, not investment advice, and it does not show a profitable strategy. It is refreshed by hand after trading sessions. Market data is from NSE via a licensed read-only feed; this page carries derived paper results only, no raw price feed.</p>
<h2>Paper fund</h2><div class="grid">
<div class="card">Value<b>{inr(p['nav'])}</b>started at {inr(p['corpus'])}</div>
<div class="card">Net result<b class="{'neg' if p['net']<0 else 'pos'}">{inr(p['net'])}</b>{p['ret_pct']:.2f}% after charges</div>
<div class="card">Charges paid<b>{inr(p['charges'])}</b>brokerage, taxes, fees</div>
<div class="card">Largest drawdown<b>{mdd:.2f}%</b>now {p['dd_pct']:.2f}% below its high</div>
<div class="card">Open trades<b>{st['open_trades']}</b>99% 1-day VaR {inr(st['var']['var99']) if st.get('var') else 'n/a (no live prices in this snapshot)'}</div></div>
<h2>Value over time</h2>{curve}
<h2>Where the money goes (signal vs execution vs charges)</h2>
<p>Last {dec['days']} days, {tot.get('n', dec['trades'])} closed trades in the {'live and shadow books pooled (older snapshot)' if pooled else 'primary paper book (the one that moves the fund value; shadow research trades are excluded)'}, average per trade, in units of risked amount (R). Signal: {r(tot['signal_r']) if tot.get('signal_r') is not None else 'n/a'}. Execution: {r(tot['exec_r']) if tot.get('exec_r') is not None else 'n/a'}. Charges: {r(tot['charges_r']) if tot.get('charges_r') is not None else 'n/a'}. <b>Net: {r(tot['net_r']) if tot.get('net_r') is not None else 'n/a'}.</b> {verdict(tot)}</p>
<table><tr><th>Strategy</th><th>Trades</th><th>Signal</th><th>Execution</th><th>Net</th></tr>{dec_rows}</table>
<h2>Same-bet check</h2><p>{'Cluster ' + ', '.join(cl['members']) + ' carries %.0f%% of book risk.' % (cl['share']*100) if cl else 'No clusters.'} Effective independent bets: {al['risk']['eff_bets']} of {len(al['risk']['rows'])} positions. Allocator mode: <b>{fix(al['mode'])}</b> (records verdicts only, changes no trade).</p>
<h2>Thesis book ({cn['INTACT']} intact, {cn['WATCH']} watch, {cn['BROKEN']} broken)</h2>
<table><tr><th>Stock</th><th>Strategy</th><th>Type</th><th>Result</th><th>Status</th><th>Why it was bought</th></tr>{cards}</table>
<h2>48 ideas, triaged</h2><p>Each idea from the Chief Investment Officer review was accepted or rejected with a reason.</p>
<table><tr><th>#</th><th>Idea</th><th>Verdict</th><th>Reason</th></tr>{tri_rows}</table>
<footer>Source: <a href="https://github.com/harshatangirala/nexus-alpha-production-version">github.com/harshatangirala/nexus-alpha-production-version</a>. Prototype built on the Indian market (NSE); US and other emerging markets planned. Arabic version planned.</footer></main></body></html>"""
open(sys.argv[1],'w',encoding='utf-8').write(html_doc); print(len(html_doc))
