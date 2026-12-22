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
