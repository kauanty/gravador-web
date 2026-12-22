"""JavaScript injetado nas páginas.

MONITOR  -> conta requisições AJAX em andamento (gravação e repetição)
GRAVADOR -> observa cliques/preenchimentos e avisa o Python (só na gravação)
"""

MONITOR = r"""
(() => {
  if (window.__gwMonitor) return;
  window.__gwMonitor = true;
  window.__gwPendentes = 0;
  const enviar = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    window.__gwPendentes++;
    this.addEventListener('loadend', () => { window.__gwPendentes--; }, { once: true });
    try { return enviar.apply(this, args); }
    catch (e) { window.__gwPendentes--; throw e; }
  };
  if (window.fetch) {
    const original = window.fetch;
    window.fetch = function (...args) {
      window.__gwPendentes++;
      return original.apply(this, args).finally(() => { window.__gwPendentes--; });
    };
  }
})();
"""

# Diz se a página terminou de carregar e se não há AJAX em andamento.
PRONTO = r"""
() => {
  if (document.readyState !== 'complete') return false;
  if ((window.__gwPendentes || 0) > 0) return false;
  try {
    const f = window.PrimeFaces && PrimeFaces.ajax && PrimeFaces.ajax.Queue;
    if (f && f.isEmpty && !f.isEmpty()) return false;
  } catch (e) {}
  return true;
}
"""

GRAVADOR = r"""
(() => {
  if (window.__gwGravador) return;
  window.__gwGravador = true;

  // ---------- utilidades ----------
  const limpo = t => (t || '').replace(/\s+/g, ' ').trim();
  const visivel = e => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
  };
  // Texto entre aspas para XPath (que não tem caractere de escape)
  const xp = s => !s.includes('"') ? `"${s}"` : !s.includes("'") ? `'${s}'`
    : 'concat(' + s.split('"').map(p => `"${p}"`).join(`,'"',`) + ')';
  const aspas = s => '"' + s.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';

  // Pedaço de ID gerado pelo servidor: j_idt45, j_id_2f, ui-id-7, sequências longas...
  const dinamico = p => /^j_id/i.test(p) || /^ui-id-\d+$/.test(p) || /\d{4,}/.test(p) || /^[0-9a-f-]{16,}$/i.test(p);

  // Seletor pelo ID (ou name), usando só o final estável quando o começo muda.
  function porAtributo(valor, atributo) {
    if (!valor) return null;
    const partes = valor.split(':');
    let i = partes.length;
    while (i > 0 && !dinamico(partes[i - 1])) i--;
    if (i === 0) return `[${atributo}=${aspas(valor)}]`;
    const final = partes.slice(i);
    if (!final.length || final.every(p => /^\d+$/.test(p))) return null;
    return `[${atributo}$=${aspas(':' + final.join(':'))}]`;
  }

  function buscar(c) {
    try {
      if (c.tipo === 'css') return [...document.querySelectorAll(c.valor)];
      const r = document.evaluate(c.valor, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      return Array.from({ length: r.snapshotLength }, (_, i) => r.snapshotItem(i));
    } catch (e) { return []; }
  }
  const unico = (c, el) => {
    const v = buscar(c).filter(visivel);
    return v.length === 1 && v[0] === el;
  };

  // Caminho estrutural a partir do ancestral estável mais próximo (último recurso)
  function caminho(el) {
    const partes = [];
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      if (n !== el) {
        const base = porAtributo(n.id, 'id');
        if (base && document.querySelectorAll(base).length === 1) return base + ' > ' + partes.join(' > ');
      }
      if (n === document.body) { partes.unshift('body'); break; }
      const irmaos = [...n.parentElement.children].filter(x => x.tagName === n.tagName);
      partes.unshift(`${n.tagName.toLowerCase()}:nth-of-type(${irmaos.indexOf(n) + 1})`);
    }
    return partes.join(' > ');
  }

  // Texto do rótulo de um campo e o seletor correspondente
  function rotulo(el) {
    const tag = el.tagName.toLowerCase();
    if (el.labels && el.labels.length) {
      const l = el.labels[0], t = limpo(l.textContent);
      if (t && l.htmlFor) return { texto: t, valor: `//*[@id=(//label[normalize-space(.)=${xp(t)}]/@for)]` };
    }
    const td = el.closest('td');
    if (td && td.previousElementSibling) {
      const ant = td.previousElementSibling, t = limpo(ant.textContent);
      if (t && t.length <= 60)
        return { texto: t, valor: `//${ant.tagName.toLowerCase()}[normalize-space(.)=${xp(t)}]/following-sibling::td[1]//${tag}` };
    }
    return null;
  }

  function nomePeloId(el) {
    for (let n = el, i = 0; n && i < 4; n = n.parentElement, i++) {
      const fim = (n.id || '').split(':').pop();
      if (fim && !dinamico(fim) && !/^\d+$/.test(fim)) return fim;
    }
    return '';
  }

  const CAIXA = '.ui-radiobutton, .ui-chkbox, .ui-selectbooleancheckbox';

  function descrever(el) {
    const tag = el.tagName.toLowerCase();
    const campo = /^(input|select|textarea)$/.test(tag);
    const botao = tag === 'input' && /^(submit|button|reset)$/i.test(el.type);
    const marcavel = tag === 'input' && /^(radio|checkbox)$/i.test(el.type);
    const lista = [];
    const css = v => v && lista.push({ tipo: 'css', valor: v });
    const xpath = v => v && lista.push({ tipo: 'xpath', valor: v });
    let nome = '';

    // Radio/checkbox customizado: o input real fica escondido dentro do componente
    const caixa = !campo && el.closest(CAIXA);
    const interno = caixa && caixa.querySelector('input');
    if (interno) {
      const classe = [...el.classList].find(c => /^ui-(radiobutton|chkbox)-/.test(c));
      const alvo = classe ? ' .' + classe : '';
      const raiz = '.' + [...caixa.classList].find(c => /^ui-(radiobutton|chkbox|selectbooleancheckbox)$/.test(c));
      if (alvo) {
        const nomeEst = porAtributo(interno.name, 'name');
        if (interno.type === 'radio' && nomeEst)
          css(`${raiz}:has(input${nomeEst}[value=${aspas(interno.value)}])${alvo}`);
        const idEst = porAtributo(interno.id, 'id');
        if (idEst) css(`${raiz}:has(input${idEst})${alvo}`);
        if (interno.type === 'radio') css(`${raiz}:has(input[value=${aspas(interno.value)}])${alvo}`);
      }
      nome = interno.labels && interno.labels[0] ? limpo(interno.labels[0].textContent) : interno.value;
    }

    css(porAtributo(el.id, 'id'));
    if (campo && el.name) {
      const n = porAtributo(el.name, 'name');
      if (n) css(tag + n + (marcavel ? `[value=${aspas(el.value)}]` : ''));
    }
    if (campo && !botao) {
      const r = rotulo(el);
      if (r) { xpath(r.valor); nome = nome || r.texto; }
      if (el.placeholder) { css(`${tag}[placeholder=${aspas(el.placeholder)}]`); nome = nome || el.placeholder; }
    }
    const texto = botao ? limpo(el.value) : campo ? '' : limpo(el.innerText || el.textContent);
    if (texto && texto.length <= 80) {
      if (botao) css(`input[value=${aspas(el.value)}]`);
      else xpath(`//${tag}[normalize-space(.)=${xp(limpo(el.textContent))}]`);
      nome = nome || texto;
    }
    for (const a of ['title', 'aria-label', 'alt']) {
      const v = el.getAttribute(a);
      if (v) { css(`${tag}[${a}=${aspas(v)}]`); nome = nome || limpo(v); }
    }
    const seletores = lista.filter(c => unico(c, el));
    seletores.push({ tipo: 'css', valor: caminho(el), estrutural: true });
    return {
      tag, seletores,
      texto: texto.length <= 80 ? texto : '',
      nome: nome || nomePeloId(el) || tag,
    };
  }

  // Itens de submenu só aparecem com o mouse em cima do item pai
  function paisDoMenu(el) {
    const pais = [];
    for (let li = el.closest('li'); li; li = li.parentElement && li.parentElement.closest('li')) {
      if (li.contains(el) && [...li.children].some(f => f.contains(el) && (f.tagName === 'UL' || f.querySelector('ul')))) {
        const gatilho = [...li.children].find(f => !f.contains(el) && visivel(f));
        if (gatilho) pais.unshift(descrever(gatilho));
      }
    }
    return pais;
  }

  const enviar = passo => { try { window.__gwPasso(passo); } catch (e) {} };

  // ---------- preenchimento ----------
  const ehTexto = e => e && (e.tagName === 'TEXTAREA' ||
    (e.tagName === 'INPUT' && !/^(radio|checkbox|submit|button|reset|image|file|hidden|range|color)$/i.test(e.type)));
  const anteriores = new WeakMap();
  const digitados = new WeakSet();

  function registrarTexto(el) {
    if (!ehTexto(el) || !digitados.has(el) || anteriores.get(el) === el.value) return;
    anteriores.set(el, el.value);
    enviar({ acao: 'preencher', alvo: descrever(el), valor: el.value, sensivel: el.type === 'password' });
  }
  window.__gwDescarregar = () => registrarTexto(document.activeElement);

  document.addEventListener('focusin', e => {
    if (ehTexto(e.target)) anteriores.set(e.target, e.target.value);
  }, true);
  document.addEventListener('input', e => { if (e.isTrusted) digitados.add(e.target); }, true);
  document.addEventListener('focusout', e => registrarTexto(e.target), true);
  document.addEventListener('change', e => {
    const el = e.target;
    if (ehTexto(el)) return registrarTexto(el);
    if (!e.isTrusted) return;
    if (el.tagName === 'SELECT')
      enviar({ acao: 'selecionar', alvo: descrever(el), valor: [...el.selectedOptions].map(o => limpo(o.label)) });
    else if (el.type === 'file')
      enviar({ acao: 'aviso', mensagem: 'Anexar arquivo ainda não é suportado neste protótipo.' });
  }, true);

  // ---------- cliques e teclas ----------
  const CLICAVEL = 'a,button,input,select,option,textarea,label,summary,li,[onclick],[role=button],[role=option],' +
    '[role=menuitem],[role=tab],[role=checkbox],[role=radio],.ui-radiobutton-box,.ui-chkbox-box,' +
    '.ui-selectonemenu-trigger,.ui-selectonemenu-label';
  let ultimoLabel = null, ultimoEnter = 0;

  document.addEventListener('keydown', e => {
    if (!e.isTrusted || e.key !== 'Enter' || !e.target || e.target.tagName !== 'INPUT' || !ehTexto(e.target)) return;
    registrarTexto(e.target);
    ultimoEnter = performance.now();
    enviar({ acao: 'tecla', alvo: descrever(e.target), valor: 'Enter' });
  }, true);

  function aoClicar(e, acao) {
    if (!e.isTrusted || !(e.target instanceof Element)) return;
    const el = e.target.closest(CLICAVEL) || e.target;
    if (/^(HTML|BODY|FORM|SELECT|OPTION)$/.test(el.tagName)) return;
    const agora = performance.now();
    // Enter num campo gera um clique automático no botão do formulário
    if (e.detail === 0 && agora - ultimoEnter < 100) return;
    // Clicar no label gera um segundo clique no input ligado a ele
    if (ultimoLabel && ultimoLabel.controle === el && agora - ultimoLabel.quando < 100) return;
    if (el.tagName === 'LABEL') ultimoLabel = { controle: el.control, quando: agora };
    enviar({ acao, alvo: descrever(el), menu: paisDoMenu(el) });
  }
  document.addEventListener('click', e => aoClicar(e, 'clicar'), true);
  document.addEventListener('dblclick', e => aoClicar(e, 'duplo_clique'), true);

  // ---------- alert / confirm / prompt ----------
  for (const tipo of ['alert', 'confirm', 'prompt']) {
    const original = window[tipo].bind(window);
    window[tipo] = (...args) => {
      const r = original(...args);
      enviar({ acao: 'dialogo', tipo, mensagem: String(args[0] ?? ''), valor: tipo === 'alert' ? true : r });
      return r;
    };
  }
})();
"""

# Procura o ponto do elemento, mais perto do centro, que não está coberto por outro.
# "vizinho" indica que quem cobre está na mesma linha da tabela (defeito de layout, não um bloqueio).
PONTO_LIVRE = r"""
e => {
  const r = e.getBoundingClientRect(), raiz = e.getRootNode(), N = 12, livres = [];
  for (let i = 0; i < N; i++) for (let j = 0; j < N; j++) {
    const x = r.width * (i + 0.5) / N, y = r.height * (j + 0.5) / N;
    const topo = raiz.elementFromPoint(r.left + x, r.top + y);
    if (topo && (topo === e || e.contains(topo)))
      livres.push({ x, y, d: Math.hypot(x - r.width / 2, y - r.height / 2) });
  }
  livres.sort((a, b) => a.d - b.d);
  const p = livres[0];
  const topo = raiz.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  const linha = e.closest('tr');
  return {
    ponto: p ? { x: p.x - e.clientLeft, y: p.y - e.clientTop } : null,
    vizinho: !!(topo && linha && linha !== topo && linha.contains(topo)),
  };
}
"""

# Escolhe, numa única ida à página, o primeiro seletor com exatamente um elemento visível do tipo certo.
ESCOLHER = r"""
([seletores, tag, texto]) => {
  const limpo = t => (t || '').replace(/\s+/g, ' ').trim();
  const visivel = e => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
  };
  const buscar = c => {
    try {
      if (c.tipo === 'css') return [...document.querySelectorAll(c.valor)];
      const r = document.evaluate(c.valor, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      return Array.from({ length: r.snapshotLength }, (_, i) => r.snapshotItem(i));
    } catch (e) { return []; }
  };
  for (let i = 0; i < seletores.length; i++) {
    const v = buscar(seletores[i]).filter(visivel);
    if (v.length !== 1 || v[0].tagName.toLowerCase() !== tag) continue;
    // O caminho estrutural é frágil: só vale se o texto também bater.
    if (seletores[i].estrutural && texto && limpo(v[0].innerText || v[0].value) !== texto) continue;
    return i;
  }
  return -1;
}
"""

# HTML para diagnóstico: sem scripts, sem valores de campos e com dígitos do texto trocados por 0.
HTML_MASCARADO = r"""
() => {
  const c = document.documentElement.cloneNode(true);
  c.querySelectorAll('script,style,noscript').forEach(e => e.remove());
  c.querySelectorAll('input').forEach(e => {
    if (!/^(radio|checkbox|submit|button)$/i.test(e.type)) e.setAttribute('value', '***');
  });
  const w = document.createTreeWalker(c, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) {
    const n = w.currentNode;
    n.data = n.parentElement && n.parentElement.closest('textarea') ? '***' : n.data.replace(/\d/g, '0');
  }
  return c.outerHTML;
}
"""
