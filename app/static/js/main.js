/* LABCORE — global client behaviour (loaded on every page via base.html). */
(function () {
    'use strict';

    var csrfToken = (document.querySelector('meta[name="csrf-token"]') || {}).content;
    var SAFE_METHODS = /^(GET|HEAD|OPTIONS|TRACE)$/i;

    function sameOrigin(url) {
        try { return new URL(url, window.location.href).origin === window.location.origin; }
        catch (e) { return false; }
    }

    // ── CSRF for AJAX ──────────────────────────────────────────────────────
    // Only state-changing requests to this site get the token; it is never
    // sent to third-party hosts.
    if (csrfToken && window.fetch) {
        var nativeFetch = window.fetch.bind(window);
        window.fetch = function (input, init) {
            init = init || {};
            var url = typeof input === 'string' ? input : (input && input.url) || '';
            var method = init.method || (input && input.method) || 'GET';
            if (!SAFE_METHODS.test(method) && sameOrigin(url)) {
                var headers = new Headers(init.headers || (input && input.headers) || {});
                if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', csrfToken);
                init = Object.assign({}, init, { headers: headers });
            }
            return nativeFetch(input, init);
        };
    }
    if (csrfToken && window.jQuery) {
        jQuery.ajaxPrefilter(function (options, _orig, xhr) {
            if (!SAFE_METHODS.test(options.type || 'GET') && sameOrigin(options.url)) {
                xhr.setRequestHeader('X-CSRFToken', csrfToken);
            }
        });
    }

    // ── Top progress bar for real page navigations ─────────────────────────
    var loader = document.getElementById('page-loader');
    function startLoader() {
        if (!loader) return;
        loader.classList.remove('done');
        void loader.offsetWidth; // restart the transition
        loader.classList.add('loading');
    }
    function stopLoader() {
        if (!loader) return;
        loader.classList.remove('loading');
        loader.classList.add('done');
    }
    window.addEventListener('pageshow', stopLoader); // includes back/forward cache
    document.addEventListener('click', function (e) {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        var a = e.target.closest('a[href]');
        if (!a || a.target === '_blank' || a.hasAttribute('download') || a.hasAttribute('data-no-loader')) return;
        if (a.hasAttribute('data-bs-toggle')) return;
        var href = a.getAttribute('href');
        if (!href || href.charAt(0) === '#' || href.indexOf('javascript:') === 0 || !sameOrigin(a.href)) return;
        var dest = new URL(a.href);
        if (dest.pathname === location.pathname && dest.search === location.search && dest.hash) return;
        startLoader();
    });
    document.addEventListener('submit', function (e) {
        if (!e.defaultPrevented && !e.target.hasAttribute('data-no-loader') && e.target.target !== '_blank') startLoader();
    });

    // ── Confirm destructive actions ────────────────────────────────────────
    // Put these on a <form>, or on a button/link:
    //   data-confirm="Message"                (required; or class="delete-confirm")
    //   data-confirm-title="Delete item?"     data-confirm-ok="Delete item"
    //   data-confirm-details="Line one|Line two"   (shown as a list of consequences)
    //   data-confirm-match="Exact name"       (user must type it before confirming)
    //   data-confirm-tone="warning"           (amber, for non-destructive actions)
    // Delegated, so it also covers content added after page load.
    var confirmed = new WeakSet();
    var DEFAULT_MSG = 'Are you sure you want to delete this? This action cannot be undone.';

    function confirmOptions(el) {
        var src = el.hasAttribute('data-confirm') ? el
            : (el.form && el.form.hasAttribute('data-confirm') ? el.form : el);
        var d = src.dataset;
        return {
            message: d.confirm || DEFAULT_MSG,
            title: d.confirmTitle || 'Are you sure?',
            ok: d.confirmOk || 'Delete',
            details: d.confirmDetails ? d.confirmDetails.split('|').filter(Boolean) : [],
            match: d.confirmMatch || '',
            tone: d.confirmTone === 'warning' ? 'warning' : 'danger'
        };
    }

    function openConfirm(o, onOk) {
        var modalEl = document.getElementById('confirmModal');
        if (!modalEl || !window.bootstrap) {            // graceful fallback
            if (window.confirm(o.message)) onOk();
            return;
        }
        var okBtn = document.getElementById('confirmOk');
        var matchWrap = document.getElementById('confirmMatchWrap');
        var matchInput = document.getElementById('confirmMatch');
        var list = document.getElementById('confirmDetails');
        var icon = modalEl.querySelector('.confirm-icon');

        document.getElementById('confirmTitle').textContent = o.title;
        document.getElementById('confirmMessage').textContent = o.message;
        okBtn.querySelector('span').textContent = o.ok;
        okBtn.className = 'btn ' + (o.tone === 'warning' ? 'btn-warning' : 'btn-danger');
        okBtn.querySelector('i').className = 'fas ' + (o.tone === 'warning' ? 'fa-check' : 'fa-trash');
        icon.classList.toggle('warning', o.tone === 'warning');

        list.replaceChildren();
        o.details.forEach(function (t) { var li = document.createElement('li'); li.textContent = t; list.appendChild(li); });
        list.hidden = !o.details.length;

        matchWrap.hidden = !o.match;
        matchInput.value = '';
        document.getElementById('confirmMatchText').textContent = o.match;
        var norm = function (v) { return v.trim().replace(/\s+/g, ' ').toLowerCase(); };
        var matches = function () { return !o.match || norm(matchInput.value) === norm(o.match); };
        okBtn.disabled = !matches();
        matchInput.oninput = function () { okBtn.disabled = !matches(); };
        matchInput.onkeydown = function (e) { if (e.key === 'Enter') { e.preventDefault(); if (matches()) okBtn.click(); } };

        var modal = bootstrap.Modal.getOrCreateInstance(modalEl);
        okBtn.onclick = function () {
            if (!matches()) return;
            okBtn.disabled = true;
            okBtn.querySelector('i').className = 'spinner-border spinner-border-sm';
            modalEl.addEventListener('hidden.bs.modal', function done() {
                modalEl.removeEventListener('hidden.bs.modal', done);
                onOk();
            });
            modal.hide();
        };
        modalEl.addEventListener('shown.bs.modal', function focus() {
            modalEl.removeEventListener('shown.bs.modal', focus);
            (o.match ? matchInput : document.getElementById('confirmCancel')).focus();
        });
        modal.show();
    }

    // Script use: confirmAction({title, message, ok, tone, details, match}).then(ok => ...)
    window.confirmAction = function (opts) {
        opts = opts || {};
        var o = {
            message: opts.message || DEFAULT_MSG,
            title: opts.title || 'Are you sure?',
            ok: opts.ok || 'Delete',
            details: opts.details || [],
            match: opts.match || '',
            tone: opts.tone === 'warning' ? 'warning' : 'danger'
        };
        return new Promise(function (resolve) {
            var settled = false;
            var modalEl = document.getElementById('confirmModal');
            if (modalEl && window.bootstrap) {
                modalEl.addEventListener('hidden.bs.modal', function () {
                    // the OK callback also runs on 'hidden'; let it settle first
                    setTimeout(function () { if (!settled) { settled = true; resolve(false); } }, 0);
                }, { once: true });
            }
            openConfirm(o, function () { if (!settled) { settled = true; resolve(true); } });
        });
    };

    // Buttons and links
    document.addEventListener('click', function (e) {
        var el = e.target.closest('[data-confirm], .delete-confirm');
        if (!el || el.tagName === 'FORM') return;
        if (confirmed.has(el)) { confirmed.delete(el); return; }
        e.preventDefault();
        e.stopImmediatePropagation();
        openConfirm(confirmOptions(el), function () {
            if (el.form && el.tagName !== 'A') {
                confirmed.add(el.form);
                el.form.requestSubmit(el.type === 'submit' ? el : undefined);
            } else if (el.tagName === 'A' && el.href) {
                window.location.href = el.href;
            } else {
                confirmed.add(el);
                el.click();
            }
        });
    }, true);

    // Forms marked data-confirm (covers Enter-key submits too)
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!form.hasAttribute('data-confirm')) return;
        if (confirmed.has(form)) { confirmed.delete(form); return; }
        e.preventDefault();
        e.stopImmediatePropagation();
        var submitter = e.submitter;
        openConfirm(confirmOptions(submitter || form), function () {
            confirmed.add(form);
            form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
        });
    }, true);

    // ── Prevent double submits ─────────────────────────────────────────────
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (e.defaultPrevented || form.hasAttribute('data-allow-resubmit')) return;
        if (form.dataset.submitting === '1') { e.preventDefault(); return; }
        form.dataset.submitting = '1';
        var btn = e.submitter || form.querySelector('[type="submit"]');
        if (btn && !btn.hasAttribute('data-no-spinner')) {
            setTimeout(function () {   // after the browser has read the submitter's value
                btn.disabled = true;
                btn.insertAdjacentHTML('afterbegin', '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>');
            }, 0);
        }
        // Re-enable if the page is restored from cache or a download keeps us here.
        setTimeout(function () {
            form.dataset.submitting = '';
            if (btn) { btn.disabled = false; var s = btn.querySelector('.spinner-border'); if (s) s.remove(); }
            stopLoader();
        }, 8000);
    });

    document.addEventListener('DOMContentLoaded', function () {
        if (window.bootstrap) {
            document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(function (el) { new bootstrap.Tooltip(el); });
            document.querySelectorAll('[data-bs-toggle="popover"]').forEach(function (el) { new bootstrap.Popover(el); });

            // Side-drawer nav: at 1200px+ the navbar shows inline, so close an
            // open drawer when the window grows past that (drops the backdrop
            // and the body scroll lock it left behind).
            var wide = window.matchMedia('(min-width: 1200px)');
            wide.addEventListener('change', function (e) {
                if (!e.matches) return;
                document.querySelectorAll('.lc-navbar .offcanvas.show').forEach(function (el) {
                    var oc = bootstrap.Offcanvas.getInstance(el);
                    if (oc) oc.hide();
                });
            });

            // Only success/info flashes fade away; errors stay until dismissed.
            document.querySelectorAll('.flash-stack [data-autodismiss]').forEach(function (el) {
                setTimeout(function () { bootstrap.Alert.getOrCreateInstance(el).close(); }, 6000);
            });
        }

        // Category filter for inventory tables
        var categoryFilter = document.getElementById('category-filter');
        if (categoryFilter) {
            categoryFilter.addEventListener('change', function () {
                var category = this.value;
                document.querySelectorAll('.filterable-table tbody tr').forEach(function (row) {
                    row.style.display = (!category || row.dataset.category === category) ? '' : 'none';
                });
            });
        }

        // Client-side search for tables marked .searchable-table
        var searchInput = document.getElementById('search-input');
        if (searchInput) {
            var rows = Array.prototype.slice.call(document.querySelectorAll('.searchable-table tbody tr'));
            var index = rows.map(function (r) { return r.textContent.toLowerCase(); });
            var timer;
            searchInput.addEventListener('input', function () {
                clearTimeout(timer);
                var term = this.value.trim().toLowerCase();
                timer = setTimeout(function () {
                    rows.forEach(function (row, i) {
                        row.style.display = !term || index[i].indexOf(term) !== -1 ? '' : 'none';
                    });
                }, 120);
            });
        }

        document.querySelectorAll('.datepicker').forEach(function (input) { input.type = 'date'; });

        document.querySelectorAll('[data-list]').forEach(initList);
    });

    /* Declarative list filtering, shared by every list page.
     *   <div data-list>                       container (usually the .card)
     *     .filter-tab[data-filter="x"]        tab; matches a token in row data-status ("all" shows all)
     *     [data-list-search]                  text input; matches row data-search
     *     select[data-list-field="owner"]     matches row data-owner exactly (empty = any)
     *     tbody tr[data-status][data-search]  the rows
     *     [data-list-count]  [data-list-empty]
     *   The view is mirrored in the URL (?status=&q=&<field>=) so Back returns to it. */
    function initList(root) {
        var rows = Array.prototype.slice.call(root.querySelectorAll('tbody tr[data-search], [data-list-item]'));
        if (!rows.length) return;
        var tabs = root.querySelectorAll('.filter-tab[data-filter]');
        var search = root.querySelector('[data-list-search]');
        var fields = Array.prototype.slice.call(root.querySelectorAll('[data-list-field]'));
        var count = root.querySelector('[data-list-count]');
        var empty = root.querySelector('[data-list-empty]');
        var noun = (count && count.dataset.noun) || 'item';
        var params = new URLSearchParams(location.search);
        var status = params.get('status') || 'all';
        if (search && params.get('q')) search.value = params.get('q');
        fields.forEach(function (f) { if (params.get(f.dataset.listField)) f.value = params.get(f.dataset.listField); });
        if (![].some.call(tabs, function (t) { return t.dataset.filter === status; })) status = 'all';

        function apply() {
            var term = search ? search.value.trim().toLowerCase() : '';
            var shown = 0;
            rows.forEach(function (row) {
                var ok = (status === 'all' || (' ' + (row.dataset.status || '') + ' ').indexOf(' ' + status + ' ') !== -1)
                    && (!term || (row.dataset.search || '').indexOf(term) !== -1)
                    && fields.every(function (f) { return !f.value || row.dataset[f.dataset.listField] === f.value; });
                row.hidden = !ok;
                if (ok) shown++;
            });
            tabs.forEach(function (t) {
                var on = t.dataset.filter === status;
                t.classList.toggle('active', on);
                t.setAttribute('aria-selected', on ? 'true' : 'false');
            });
            if (count) count.textContent = shown + ' of ' + rows.length + ' ' + noun + (rows.length === 1 ? '' : 's');
            if (empty) empty.hidden = shown !== 0;
            root.dispatchEvent(new CustomEvent('list:filtered'));
            var p = new URLSearchParams(location.search);
            ['status', 'q'].concat(fields.map(function (f) { return f.dataset.listField; })).forEach(function (k) { p.delete(k); });
            if (status !== 'all') p.set('status', status);
            if (term) p.set('q', search.value.trim());
            fields.forEach(function (f) { if (f.value) p.set(f.dataset.listField, f.value); });
            history.replaceState(null, '', location.pathname + (p.toString() ? '?' + p : '') + location.hash);
        }
        tabs.forEach(function (t) { t.addEventListener('click', function () { status = t.dataset.filter; apply(); }); });
        var timer;
        if (search) search.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(apply, 100); });
        fields.forEach(function (f) { f.addEventListener('change', apply); });
        apply();
    }
})();
