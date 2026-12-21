"""Site falso que imita JSF: IDs mudam a cada carga, AJAX lento, radio escondido, Basic auth, PDF."""
import base64, itertools, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
cont = itertools.count(10)
recebidos = []
tentativas_ruins = []
PAG = r"""<!DOCTYPE html><html><head><meta charset=utf-8><style>
.ui-helper-hidden-accessible{position:absolute;width:0;height:0;overflow:hidden;opacity:0}
.ui-helper-hidden-accessible input{display:none}
.ui-radiobutton-box{width:16px;height:16px;border:1px solid;display:inline-block}
.ui-state-active{background:#06c} nav ul ul{display:none} nav li:hover>ul{display:block}
.painel{display:none;border:1px solid} li{cursor:pointer}
</style></head><body><form id="form" onsubmit="return false">
<nav><ul><li><a href="#">Cadastros</a><ul><li><a href="#">Outro</a></li></ul></li>
<li><a href="#">Consultas</a><ul><li><a href="#" onclick="abrir();return false">Documentos</a></li></ul></li></ul></nav>
<div id="form:j_idtA"></div></form>
<div id="form:j_idtB:tipo_panel" class="painel"><ul><li data-label="Nota">Nota</li><li data-label="Recibo">Recibo</li></ul></div>
<script>
let est={};
function ajax(cb){const x=new XMLHttpRequest();x.open('POST','/ajax');x.onload=()=>cb();x.send('a')}
function abrir(){ajax(()=>{const k=Math.floor(Math.random()*900)+100;
document.getElementById('form:j_idtA').innerHTML=`
<table><tr><td>Documento:</td><td><input id="form:j_idt${k}" name="form:j_idt${k}" class=doc></td></tr>
<tr><td><label for="form:j_idt${k+1}:data">Data</label></td><td><input id="form:j_idt${k+1}:data" class=data></td></tr></table>
<select id="form:j_idt${k}:uf" name="form:j_idt${k}:uf"><option value=1>SP</option><option value=2>RJ</option></select>
${['F','J'].map((v,i)=>`<div class="ui-radiobutton ui-widget"><div class="ui-helper-hidden-accessible"><input type=radio name="form:j_idt${k+3}" id="form:j_idt${k+3}:${i}" value="${v}"></div><div class="ui-radiobutton-box ui-widget"><span class="ui-radiobutton-icon"></span></div></div><label for="form:j_idt${k+3}:${i}">Pessoa ${v}</label>`).join('')}
<input type=checkbox id="form:j_idt${k}:urg"><label for="form:j_idt${k}:urg">Urgente</label>
<div id="form:j_idtB:tipo" class="ui-selectonemenu"><label class="ui-selectonemenu-label">Selecione</label><div class="ui-selectonemenu-trigger" style="width:20px;height:20px;background:#ccc"></div></div>
<button type=button id="form:j_idt${k+5}">Pesquisar</button><div id=res></div>`;
const q=s=>document.querySelector(s);
q('.data').addEventListener('input',e=>{let d=e.target.value.replace(/\D/g,'').slice(0,8);e.target.value=d.replace(/(\d\d)(\d)/,'$1/$2').replace(/(\d\d\/\d\d)(\d)/,'$1/$2')});
document.querySelectorAll('.ui-radiobutton-box').forEach(b=>b.onclick=()=>{document.querySelectorAll('.ui-radiobutton-box').forEach(x=>x.classList.remove('ui-state-active'));b.classList.add('ui-state-active');b.parentElement.querySelector('input').checked=true;est.pessoa=b.parentElement.querySelector('input').value});
q('.ui-selectonemenu-trigger').onclick=()=>q('.painel').style.display='block';
document.querySelectorAll('.painel li').forEach(l=>l.onclick=()=>{est.tipo=l.dataset.label;q('.ui-selectonemenu-label').textContent=l.dataset.label;q('.painel').style.display='none'});
q('button').onclick=()=>{if(!confirm('Confirma pesquisa?'))return;const n=q('.doc').value,d=q('.data').value;ajax(()=>{if(n==='FALHA')return;
q('#res').innerHTML=`<table><tr><td>${n}</td><td><a id="form:tab:0:j_idt${k+9}" title="Baixar PDF" href="/pdf?doc=${encodeURIComponent(n)}&data=${encodeURIComponent(d)}&uf=${q('select').value}&pessoa=${est.pessoa}&tipo=${est.tipo}&urg=${q('input[type=checkbox]').checked}">⬇</a></td></tr></table>`})}
})}
</script></body></html>"""
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def ok(self):
        if not self.server.exige_login: return True
        a=self.headers.get('Authorization','')
        if a=='Basic '+base64.b64encode(b'maria:s3nha').decode(): return True
        if a: tentativas_ruins.append(a)
        self.send_response(401); self.send_header('WWW-Authenticate','Basic realm="Sistema"'); self.send_header('Content-Length','0'); self.end_headers(); return False
    def do_GET(self):
        if not self.ok(): return
        if self.path.startswith('/pdf'):
            recebidos.append(self.path); b=b'%PDF-1.4\n%%EOF'
            self.send_response(200); self.send_header('Content-Type','application/pdf'); self.send_header('Content-Disposition','attachment; filename="doc.pdf"')
        else:
            n=next(cont); b=PAG.replace('j_idtA',f'j_idt{n}').replace('j_idtB',f'j_idt{n+50}').encode()
            self.send_response(200); self.send_header('Content-Type','text/html')
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        import time
        if not self.ok(): return
        self.rfile.read(int(self.headers.get('Content-Length',0))); time.sleep(.8)
        self.send_response(200); self.send_header('Content-Length','2'); self.end_headers(); self.wfile.write(b'ok')
def subir(exige_login=True):
    s=ThreadingHTTPServer(('127.0.0.1',0),H); s.exige_login=exige_login; threading.Thread(target=s.serve_forever,daemon=True).start(); return f'http://127.0.0.1:{s.server_port}/'
