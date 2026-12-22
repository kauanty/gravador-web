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
