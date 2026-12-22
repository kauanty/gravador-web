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
