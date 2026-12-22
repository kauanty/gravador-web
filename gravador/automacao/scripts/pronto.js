() => {
  if (document.readyState !== 'complete') return false;
  if ((window.__gwPendentes || 0) > 0) return false;
  try {
    const f = window.PrimeFaces && PrimeFaces.ajax && PrimeFaces.ajax.Queue;
    if (f && f.isEmpty && !f.isEmpty()) return false;
  } catch (e) {}
  return true;
}
