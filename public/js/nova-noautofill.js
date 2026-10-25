// Disable browser autofill/history suggestions on every input, including ones rendered later.
(function () {
  const SEL = 'input:not([type=checkbox]):not([type=radio]):not([type=file]), textarea, form';
  const fix = (el) => {
    if (el.getAttribute('autocomplete') !== 'off') el.setAttribute('autocomplete', 'off');
    if (el.tagName === 'INPUT' && /^(text|search|)$/.test(el.type) && !el.hasAttribute('autocorrect')) {
      el.setAttribute('autocorrect', 'off');
    }
  };
  // Chrome ignores autocomplete=off and can drop a saved value (e.g. a number) into a list filter,
  // hiding every row. Filter boxes stay readonly until focused (autofill skips readonly fields)
  // and any value they get without the user typing is wiped.
  const FILTERISH = /search|filter|find/i;
  const guardFilter = (el) => {
    if (el.tagName !== 'INPUT' || el.dataset.nafGuard) return;
    if (!/^(text|search|)$/.test(el.type)) return;
    const hay = [el.type, el.placeholder, el.id, el.name, el.className, el.dataset.role].join(' ');
    if (!FILTERISH.test(hay)) return;
    el.dataset.nafGuard = '1';
    if (document.activeElement !== el) {
      el.setAttribute('readonly', '');
      el.addEventListener('focus', () => el.removeAttribute('readonly'), { once: true });
    }
    el.addEventListener('keydown', () => { el.dataset.nafTyped = '1'; });
    el.addEventListener('paste', () => { el.dataset.nafTyped = '1'; });
    const wipe = () => {
      if (el.value && !el.dataset.nafTyped && document.activeElement !== el) {
        el.value = '';
        el.dispatchEvent(new Event('input', { bubbles: true }));
      }
    };
    [300, 1200, 3000].forEach((ms) => setTimeout(wipe, ms));
  };
  const scan = (root) => {
    if (root.nodeType !== 1) return;
    if (root.matches(SEL)) { fix(root); guardFilter(root); }
    root.querySelectorAll(SEL).forEach((el) => { fix(el); guardFilter(el); });
  };
  scan(document.documentElement);
  new MutationObserver((muts) => muts.forEach((m) => m.addedNodes.forEach(scan)))
    .observe(document.documentElement, { childList: true, subtree: true });
})();
