/* Platform console behaviour: search shortcut, mobile sidebar, bulk selection. */
(function () {
  'use strict';

  // "/" focuses the global search (unless already typing somewhere).
  document.addEventListener('keydown', function (e) {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    var box = document.getElementById('neuSearch');
    if (box) { e.preventDefault(); box.focus(); box.select(); }
  });

  // Mobile sidebar.
  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-neu-menu]')) { document.body.classList.toggle('neu-nav-open'); return; }
    if (document.body.classList.contains('neu-nav-open') && !e.target.closest('.neu-sidebar')) {
      document.body.classList.remove('neu-nav-open');
    }
  });

  // Bulk selection: checkboxes with form="<bulk form id>" and a select-all box.
  document.querySelectorAll('[data-bulk-form]').forEach(function (form) {
    var id = form.id;
    var bar = document.querySelector('[data-bulk-bar="' + id + '"]');
    var all = document.querySelector('[data-bulk-all="' + id + '"]');
    var countEl = bar && bar.querySelector('.neu-bulk-count');
    function boxes() { return Array.prototype.slice.call(document.querySelectorAll('input[name="ids"][form="' + id + '"]')); }
    function sync() {
      var list = boxes(), n = list.filter(function (b) { return b.checked; }).length;
      list.forEach(function (b) { var row = b.closest('tr'); if (row) row.classList.toggle('is-selected', b.checked); });
      if (bar) bar.classList.toggle('show', n > 0);
      if (countEl) countEl.textContent = n + ' selected';
      if (all) { all.checked = n > 0 && n === list.length; all.indeterminate = n > 0 && n < list.length; }
      form.setAttribute('data-confirm', 'Apply this action to ' + n + ' selected item' + (n === 1 ? '' : 's') + '? Each one is checked and recorded in the audit log.');
    }
    if (all) all.addEventListener('change', function () { boxes().forEach(function (b) { b.checked = all.checked; }); sync(); });
    boxes().forEach(function (b) { b.addEventListener('change', sync); });
    var clear = bar && bar.querySelector('[data-bulk-clear]');
    if (clear) clear.addEventListener('click', function () { boxes().forEach(function (b) { b.checked = false; }); sync(); });
    sync();
  });
})();
