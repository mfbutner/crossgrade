// Opens collapsed parts of a diff, and moves between its changes.
//
// PrairieLearn can add results to a page that has already loaded, so this listens on the document
// instead of looking for buttons once.
(() => {
  function toggle(button, open) {
    const count = Number(button.dataset.farCollapsed);
    let row = button.closest('tr');
    for (let i = 0; i < count; i++) {
      row = row.nextElementSibling;
      row.hidden = !open;
    }
    button.setAttribute('aria-expanded', String(open));
    button.textContent = `${open ? 'Hide' : 'Show'} ${count} unchanged line${count === 1 ? '' : 's'}`;
  }

  function jump(button) {
    const diff = button.closest('.far-diff');
    const changes = [...diff.querySelectorAll('[data-far-change]')];
    const current = changes.findIndex((row) => row.classList.contains('far-current'));
    const step = Number(button.dataset.farJump);
    // With nothing selected yet, "Next" goes to the first change and "Prev" to the last.
    const start = current === -1 && step < 0 ? 0 : current;
    const next = (start + step + changes.length) % changes.length;
    if (current !== -1) changes[current].classList.remove('far-current');
    changes[next].classList.add('far-current');
    changes[next].scrollIntoView({ block: 'nearest' });
    diff.querySelector('[data-far-position]').textContent = `Change ${next + 1} of ${changes.length}`;
  }

  document.addEventListener('click', (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest('.flexible-autograder-results button');
    if (!button) return;
    if (button.dataset.farCollapsed) {
      toggle(button, button.getAttribute('aria-expanded') !== 'true');
    } else if (button.dataset.farJump) {
      jump(button);
    }
  });
})();
