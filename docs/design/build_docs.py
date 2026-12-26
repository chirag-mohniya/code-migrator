"""Build architecture.html from HLD.md, LLD.md and DATABASE.md.

Usage: python3 build_docs.py <node_modules folder containing marked and mermaid>
Then open http://localhost:8799 once. The page draws the diagrams and sends the finished
HTML back; it is saved as architecture.html, which needs no libraries or internet.
"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).parent
MODS = Path(sys.argv[1])
MARKED = next(p for p in (MODS / "marked/lib/marked.umd.js", MODS / "marked/marked.min.js") if p.exists())
LIBS = {"/marked.js": MARKED, "/mermaid.js": MODS / "mermaid/dist/mermaid.min.js"}
DOCS = [("hld", "High-level design", "HLD.md"), ("lld", "Low-level design", "LLD.md"),
        ("db", "Database", "DATABASE.md")]
CSS = """
*{box-sizing:border-box;min-width:0}html{scroll-padding-top:84px}
body{margin:0;background:#fff;color:#10201d;font:16px/1.6 Inter,system-ui,sans-serif}
nav{position:sticky;top:0;z-index:2;background:#00463c;display:flex;flex-wrap:wrap;gap:4px 24px;align-items:center;padding:12px max(4vw,16px)}
nav b{color:#fff;font-size:18px;margin-right:auto}nav a{color:#e6f5c8;font-weight:500}
main{max-width:1280px;margin:auto;padding:12px max(4vw,16px) 80px}
section+section{border-top:6px solid #00463c;margin-top:64px;padding-top:12px}
h1{font-size:34px;line-height:1.15;margin:28px 0 8px}h2{font-size:23px;margin:44px 0 10px;line-height:1.25}
p,li{max-width:76ch}a{color:#00604f}details{margin:16px 0}details li{padding:3px 0}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:9px 14px 9px 0;border-bottom:1px solid #dbe3df;vertical-align:top}
th{color:#586762;font-weight:600;font-size:14px}.wide{overflow-x:auto;margin:14px 0}
pre{overflow:auto;background:#10201d;color:#e5efe9;padding:14px;border-radius:7px;font:13px/1.55 ui-monospace,Menlo,monospace}
code{font-family:ui-monospace,Menlo,monospace;font-size:.9em}
.fig{overflow-x:auto;background:#f5f9f4;border-radius:8px;padding:18px;margin:16px 0}.fig svg{display:block;margin:auto}
"""
PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Code Migrator architecture</title><style>%s</style></head><body>
<nav><b>Code Migrator architecture</b>%s</nav><main></main>
<script src="/marked.js"></script><script src="/mermaid.js"></script><script>
const D=%s,main=document.querySelector('main');
(async()=>{try{mermaid.initialize({startOnLoad:false,theme:'base',flowchart:{useMaxWidth:false},sequence:{useMaxWidth:false},er:{useMaxWidth:false},class:{useMaxWidth:false},state:{useMaxWidth:false},
themeVariables:{fontFamily:'Inter,system-ui,sans-serif',primaryColor:'#e6f5c8',primaryBorderColor:'#00463c',primaryTextColor:'#10201d',lineColor:'#3f5a53',secondaryColor:'#ffffff',tertiaryColor:'#ffffff'}});
let n=0;for(const [id,name,file,md] of D){const s=document.createElement('section');s.id=id;s.innerHTML=marked.parse(md);main.append(s);
for(const c of s.querySelectorAll('code.language-mermaid')){const f=document.createElement('div');f.className='fig';f.innerHTML=(await mermaid.render('d'+n++,c.textContent)).svg;const v=f.querySelector('svg'),w=v.viewBox.baseVal.width;v.removeAttribute('height');v.style.cssText=`width:100%%;max-width:${w}px;min-width:${Math.round(w*.6)}px;height:auto`;c.parentElement.replaceWith(f)}
s.querySelectorAll('table').forEach(t=>{const w=document.createElement('div');w.className='wide';t.replaceWith(w);w.append(t)});
const hs=[...s.querySelectorAll('h2')];hs.forEach((h,i)=>h.id=id+'-'+(i+1));
const t=document.createElement('details');t.open=true;t.innerHTML='<summary>Contents</summary><ul>'+hs.map(h=>`<li><a href="#${h.id}">${h.innerHTML}</a></li>`).join('')+'</ul>';s.querySelector('h1').after(t);
s.querySelectorAll('a').forEach(a=>{const m=D.find(x=>x[2]===a.getAttribute('href'));if(m)a.setAttribute('href','#'+m[0])})}
document.querySelectorAll('script').forEach(x=>x.remove());
const r=await fetch('/save',{method:'POST',body:'<!DOCTYPE html>\\n'+document.documentElement.outerHTML});document.title=await r.text()+' ('+n+' diagrams)'}
catch(e){document.title='FAILED '+e.message;console.error(e)}})()
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, kind="text/html"):
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in LIBS:
            return self.reply(LIBS[self.path].read_bytes(), "text/javascript")
        docs = [[i, n, f, (HERE / f).read_text()] for i, n, f in DOCS]
        nav = "".join(f'<a href="#{i}">{n}</a>' for i, n, _ in DOCS)
        data = json.dumps(docs).replace("</", "<\\/")
        self.reply((PAGE % (CSS, nav, data)).encode())

    def do_POST(self):
        if self.headers.get("Origin") != "http://localhost:8799":
            return self.send_error(403)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        (HERE / "architecture.html").write_bytes(body)
        self.reply(b"Saved")

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", 8799), Handler).serve_forever()
