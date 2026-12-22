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
