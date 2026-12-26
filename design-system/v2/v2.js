/* Новый фронт: выбор строк, сравнение, «Мой список», CSV, подсказки, условия.
   Всё хранится в браузере, на сервер уходят только номера каналов. */
(function () {
  'use strict';
  var d = document, $ = function (s, r) { return (r || d).querySelector(s); };
  var all = function (s, r) { return Array.prototype.slice.call((r || d).querySelectorAll(s)); };
  var goal = function (n, p) { if (window.fbGoal) window.fbGoal(n, p); };
  var MAX_CMP = 5, MAX_LIST = 200, NB = '\u00a0';

  // ── хранилище: в приватном режиме может быть недоступно, тогда живём без него
  function load(key, empty) {
    try { var v = JSON.parse(localStorage.getItem(key)); return Array.isArray(v) ? v : empty; } catch (e) { return empty; }
  }
  function save(key, v) { try { localStorage.setItem(key, JSON.stringify(v)); return true; } catch (e) { return false; } }
  var ok = function (n) { return typeof n === 'number' && n > 0 && n % 1 === 0; };
  function cmp() { return load('fb.compare', []).filter(ok).slice(0, MAX_CMP); }
  function list() {
    return load('fb.list', []).filter(function (r) { return r && ok(r.id); })
      .map(function (r) { return { id: r.id, c: typeof r.c === 'string' ? r.c.slice(0, 300) : '' }; });
  }

  // ── слова
  function plural(n, a, b, c) { var t = n % 100, o = n % 10; return t > 10 && t < 20 ? c : o === 1 ? a : o > 1 && o < 5 ? b : c; }
  function group(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, NB); }
  function short(n) {
    if (n >= 999500) return (n / 1e6).toFixed(1).replace('.', ',').replace(',0', '') + NB + 'млн';
    return n >= 1e5 ? Math.round(n / 1000) + NB + 'тыс.' : group(Math.round(n));
  }
  var channels = function (n) { return n + ' ' + plural(n, 'канал', 'канала', 'каналов'); };

  var toastTimer;
  function toast(text) {
    var t = $('.toast') || d.body.appendChild(d.createElement('div'));
    t.className = 'toast'; t.textContent = text; t.hidden = false; $('#say').textContent = text;
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.hidden = true; }, 3500);
  }

  function counts() {
    var n = { compare: cmp().length, list: list().length };
    all('[data-count]').forEach(function (el) { el.textContent = n[el.getAttribute('data-count')] || ''; });
    all('a[data-nav=compare]').forEach(function (a) { a.href = '/compare' + (n.compare ? '?ids=' + cmp().join(',') : ''); });
    all('[data-act=one-compare]').forEach(function (b) { b.textContent = cmp().indexOf(+b.dataset.id) < 0 ? 'Сравнить' : 'В сравнении'; });
    all('[data-act=one-list]').forEach(function (b) {
      b.textContent = list().some(function (r) { return r.id === +b.dataset.id; }) ? 'В списке' : 'В мой список';
    });
  }

  function addToList(ids, place) {
    var rows = list(), had = rows.length;
    ids.forEach(function (id) { if (rows.length < MAX_LIST && !rows.some(function (r) { return r.id === id; })) rows.push({ id: id, c: '' }); });
    if (!save('fb.list', rows)) return toast('Браузер не даёт сохранять данные сайта');
    var added = rows.length - had;
    if (added) goal('list_add', { place: place, count: added });
    toast(added ? 'В список добавлено: ' + channels(added) : had >= MAX_LIST ? 'В списке уже ' + MAX_LIST + ' каналов, больше не поместится' : 'Уже в списке');
    counts();
  }
  // «Добавить канал» в сравнении: выбранное дальше дополняет его, а не заменяет
  function adding() { try { return sessionStorage.getItem('fb.add') === '1' && cmp().length > 0; } catch (e) { return false; } }
  d.addEventListener('click', function (e) { if (e.target.closest('[data-add]')) try { sessionStorage.setItem('fb.add', '1'); } catch (x) {} });
  function toCompare(rows) { return adding() ? cmp().concat(rows.filter(function (i) { return cmp().indexOf(i) < 0; })) : rows; }
  function openCompare(ids) { try { sessionStorage.removeItem('fb.add'); } catch (e) {} save('fb.compare', ids); location.href = '/compare?ids=' + ids.join(','); }

  // ── выбор строк
  var panel = $('[data-picks]'), place = panel && panel.getAttribute('data-picks'), selectedOnce = false;
  function picked() { return all('.t tr.sel'); }
  function ids(rows) { return rows.map(function (r) { return +r.dataset.id; }); }
  function refresh() {
    if (!panel) return;
    var rows = picked(), n = rows.length;
    panel.hidden = !n;
    if (!n) return;
    $('[data-picked]', panel).textContent = plural(n, 'Выбран', 'Выбрано', 'Выбрано') + ' ' + channels(n);
    var seen = rows.filter(function (r) { return r.dataset.v !== ''; });
    var sum = function (rs, k) { return rs.reduce(function (s, r) { return s + (+r.dataset[k] || 0); }, 0); };
    var one = rows.every(function (r) { return r.dataset.pf === rows[0].dataset.pf; });
    // Просмотры разных площадок не складываются: каждая считает их по-своему.
    $('[data-sum]', panel).textContent = (one && seen.length ? 'Просмотров у поста ' + short(sum(seen, 'v')) +
      (seen.length < n ? ' (у ' + seen.length + ' из ' + n + ')' : '') + ', п' : 'П') + 'одписчиков ' + short(sum(rows, 's'));
    var b = $('[data-act=compare]', panel);
    var total = toCompare(ids(rows)).length;
    b.setAttribute('aria-disabled', total < 2 || total > MAX_CMP); b.textContent = adding() ? 'Добавить к сравнению' : 'Сравнить';
  }
  d.addEventListener('change', function (e) {
    var box = e.target;
    if (box.classList.contains('ck') && box.closest('.pick')) {
      box.closest('tr').classList.toggle('sel', box.checked);
      if (box.checked && !selectedOnce) { selectedOnce = true; goal('channel_select', { place: place }); }
      refresh();
    }
  });
  function clear() { picked().forEach(function (r) { r.classList.remove('sel'); $('.ck', r).checked = false; }); refresh(); }
  // «Назад» в браузере возвращает галочки, а не классы строк.
  function restore() { all('.t .pick .ck').forEach(function (b) { b.closest('tr').classList.toggle('sel', b.checked); }); refresh(); }

  // ── CSV: комментарии добавляются здесь и никуда не отправляются
  function cell(v) {
    if (v === null || v === undefined) v = '';
    if (typeof v === 'number') return String(v).replace('.', ',');
    v = String(v);
    // Ячейку с «=», «+», «-», «@» в начале Excel посчитал бы формулой.
    if (/^[\s]*[=+\-@\t\r]/.test(v)) v = "'" + v;
    return /[";\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  }
  function csv(want, from) {
    fetch('/api/channels?ids=' + want.join(',')).then(function (r) { if (!r.ok) throw 0; return r.json(); }).then(function (data) {
      var notes = {}; list().forEach(function (r) { notes[r.id] = r.c; });
      var lines = [['Канал', 'Адрес', 'Площадка', 'Просмотров у поста', 'Просмотров у рекламы, примерно', 'Видят пост, %', 'Подписчиков', 'Прирост за 90 дней, %', 'Рекламодателей за полгода', 'Тема', 'Город', 'Можно заказать', 'Комментарий', 'Дата данных']];
      data.rows.forEach(function (r) {
        lines.push([r.name, r.url, r.platform, r.views, r.ad, r.rate, r.subs, r.grow, r.adv, r.topic, r.city, r.order ? 'да' : 'нет', notes[r.id] || '', data.date]);
      });
      var text = '\ufeff' + lines.map(function (l) { return l.map(cell).join(';'); }).join('\r\n');
      var a = d.createElement('a');
      a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
      a.download = 'fomobase-' + data.date + '.csv';
      d.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
      goal('csv_download', { place: from, count: data.rows.length });
    }).catch(function () { toast('Не получилось собрать файл, попробуйте ещё раз'); });
  }

  // ── свой список
  var own = $('[data-own]');
  function showList() {
    if (!own) return;
    var rows = list(), acts = $('[data-list-acts]'), empty = $('[data-list-empty]');
    acts.hidden = !rows.length; empty.hidden = !!rows.length;
    if (!rows.length) { own.innerHTML = ''; refresh(); return; }
    fetch('/api/list?ids=' + rows.map(function (r) { return r.id; }).join(',')).then(function (r) { if (!r.ok) throw 0; return r.text(); }).then(function (html) {
      own.innerHTML = html; avatars(own); refresh();
      all('[data-comment]', own).forEach(function (b) {
        var r = rows.filter(function (x) { return x.id === +b.dataset.comment; })[0];
        if (r && r.c) b.textContent = r.c;
      });
    }).catch(function () { own.innerHTML = '<p class="empty">Список сейчас не открывается, но он сохранён. Обновите страницу через минуту.</p>'; });
  }
  function edit(button) {
    var id = +button.dataset.comment, rows = list(), r = rows.filter(function (x) { return x.id === id; })[0];
    if (!r) return;
    var input = d.createElement('input'), done = false;
    input.className = 'cm ym-disable-keys ym-hide-content'; input.maxLength = 300; input.value = r.c; input.setAttribute('aria-label', 'Комментарий к каналу');
    button.replaceWith(input); input.focus();
    var finish = function (keep) {
      if (done) return; done = true;
      if (keep) { r.c = input.value.trim(); save('fb.list', rows); }
      button.textContent = r.c || 'Добавить комментарий'; input.replaceWith(button);
    };
    input.addEventListener('blur', function () { finish(true); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); finish(e.key === 'Enter'); button.focus(); }
    });
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (yes, no) {
      var t = d.createElement('textarea'); t.value = text; d.body.appendChild(t); t.select();
      var done = d.execCommand('copy'); t.remove(); done ? yes() : no();
    });
  }

  var acts = {
    clear: clear,
    csv: function () { csv(ids(picked()), place); },
    list: function () { addToList(ids(picked()), place); clear(); },
    compare: function (b) {
      var set = toCompare(ids(picked()));
      if (b.getAttribute('aria-disabled') === 'true') return toast(adding() ? 'В сравнении помещается пять каналов, сейчас вышло бы ' + set.length : 'Для сравнения отметьте от двух до пяти каналов');
      openCompare(set);
    },
    drop: function () {
      var gone = ids(picked());
      save('fb.list', list().filter(function (r) { return gone.indexOf(r.id) < 0; })); counts(); showList();
      toast('Убрано: ' + channels(gone.length));
    },
    wipe: function () {
      if (!confirm('Очистить список? Комментарии тоже удалятся.')) return;
      save('fb.list', []); counts(); showList();
    },
    share: function () {
      var rows = list();
      copy(location.origin + '/list?ids=' + rows.map(function (r) { return r.id; }).join(',') + '&ui=new').then(function () {
        toast('Ссылка скопирована. Комментарии в неё не попадают.'); goal('list_share', { count: rows.length });
      }, function () { toast('Браузер не дал скопировать ссылку'); });
    },
    'csv-list': function () { csv(list().map(function (r) { return r.id; }), 'list'); },
    'save-shared': function (b) { addToList(b.dataset.ids.split(',').map(Number).filter(ok), 'shared'); },
    'one-list': function (b) {
      var id = +b.dataset.id, rows = list(), left = rows.filter(function (r) { return r.id !== id; });
      if (left.length === rows.length) return addToList([id], 'card');
      save('fb.list', left); counts(); toast('Убрано из списка');
    },
    'one-compare': function (b) {
      var id = +b.dataset.id, set = cmp(), at = set.indexOf(id);
      if (at >= 0) { set.splice(at, 1); toast('Убрано из сравнения'); }
      else if (set.length >= MAX_CMP) return toast('В сравнении уже пять каналов, уберите один');
      else { set.push(id); toast(set.length > 1 ? 'Добавлено. В сравнении ' + channels(set.length) : 'Добавлено в сравнение. Выберите ещё канал'); }
      save('fb.compare', set); counts();
    }
  };
  d.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]');
    if (b && acts[b.dataset.act]) return acts[b.dataset.act](b);
    if ((b = e.target.closest('[data-comment]'))) return edit(b);
    if ((b = e.target.closest('[data-remove]'))) {
      var left = cmp().filter(function (i) { return i !== +b.dataset.remove; });
      save('fb.compare', left); location.href = '/compare' + (left.length ? '?ids=' + left.join(',') : ''); return;
    }
    if ((b = e.target.closest('[data-dense]'))) {
      var on = b.dataset.dense === '1';
      d.documentElement.classList.toggle('dense', on);
      try { localStorage.setItem('fb.dense', on ? '1' : '0'); } catch (x) {}
      dense(); return;
    }
    if ((b = e.target.closest('[data-open-cond]'))) { var c = $('.cond'); c.classList.toggle('open'); b.setAttribute('aria-expanded', c.classList.contains('open')); return; }
    all('details.dd[open], details.fb[open]').forEach(function (x) { if (!x.contains(e.target)) x.open = false; });
  });
  // Вся строка ведёт на страницу канала. Ссылки, кнопки, флажок и подсказки по касанию живут сами по себе.
  function rowLink(e) {
    if (e.defaultPrevented || e.button > 1 || e.target.closest('a,button,label,input,summary,.pick')) return;
    var tr = e.target.closest('tr.row,tr.go2'), a = tr && $('a[data-main]', tr);
    if (!a || (!hover && e.target.closest('[data-t],[data-tip]')) || String(window.getSelection())) return;
    if (e.button === 1 || e.ctrlKey || e.metaKey || e.shiftKey) window.open(a.href, '_blank', 'noopener'); else location.href = a.href;
  }
  d.addEventListener('click', rowLink);
  d.addEventListener('auxclick', function (e) { if (e.button === 1) rowLink(e); });
  function dense() {
    var on = d.documentElement.classList.contains('dense');
    all('[data-dense]').forEach(function (b) { b.setAttribute('aria-pressed', (b.dataset.dense === '1') === on); });
  }

  // Подсказки вне строк таблицы открываются и с клавиатуры.
  all('[data-t]').forEach(function (x) { if (!x.closest('a,button,.t tbody')) x.tabIndex = 0; });

  // ── сравнение: адрес главнее сохранённого
  var box = $('[data-compare]');
  if (box) {
    var shown = box.dataset.compare ? box.dataset.compare.split(',').map(Number) : [];
    if (shown.length) { save('fb.compare', shown); if (shown.length > 1) goal('compare_open', { count: shown.length }); }
    else if (cmp().length && !/[?&]ids=/.test(location.search)) location.replace('/compare?ids=' + cmp().join(','));
  }

  // ── условия: число на кнопке, отправка без пустых полей
  var form = $('[data-cond]'), was = '';
  function query() {
    var p = new URLSearchParams();
    new FormData(form).forEach(function (v, k) { if (String(v).trim()) p.append(k, String(v).trim()); });
    return p;
  }
  function apply(sort) {
    var p = query(), fields = [];
    if (typeof sort === 'string') { p.delete('sort'); p.delete('dir'); if (sort) p.set('sort', sort); }
    p.forEach(function (v, k) { if (!/^(platform|sort|dir)$/.test(k)) fields.push(k.replace(/_(min|max)$/, '')); });
    goal('filter_apply', { fields: fields.filter(function (f, i) { return fields.indexOf(f) === i; }).sort().join(',') });
    location.href = form.getAttribute('action') + (p.toString() ? '?' + p : '');
  }
  if (form) {
    var wide = window.matchMedia('(min-width:821px)'), timer, asked = 0, ranking = form.getAttribute('action') === '/rankings';
    var go = $('.go', form), more = $('#more');
    go.classList.add('auto');
    if (more.hasAttribute('data-has')) more.checked = wide.matches && /[?&](views|rate|grow|adv|product|ret|adviews)/.test(location.search);
    form.addEventListener('submit', function (e) { e.preventDefault(); apply(); });
    form.addEventListener('change', function (e) {
      var bar = e.target.closest('.bar');
      if (wide.matches && bar && (e.target.tagName === 'SELECT' || e.target.name === 'order')) return apply();
      recount();
    });
    form.addEventListener('input', recount);
    was = query().toString();
    all('.dd', form).forEach(function (x) { x.addEventListener('toggle', function () { if (!x.open && wide.matches && query().toString() !== was) apply(); }); });
    more.addEventListener('change', recount);
  }
  function recount() {
    if (ranking) return;
    clearTimeout(timer);
    timer = setTimeout(function () {
      var mine = ++asked, p = query(); p.delete('sort'); p.delete('dir');
      fetch('/api/count?' + p).then(function (r) { if (!r.ok) throw 0; return r.json(); }).then(function (x) {
        if (mine === asked) all('[data-show]', form).forEach(function (b) { b.textContent = 'Показать ' + group(x.n); });
      }).catch(function () { all('[data-show]', form).forEach(function (b) { b.textContent = 'Показать'; }); });
    }, 350);
  }

  // порядок: на широком экране стоит в строке площадок, на телефоне рядом с условиями
  all('[data-sort]').forEach(function (order) { order.addEventListener('change', function () {
    var p = new URLSearchParams(location.search);
    ['sort', 'dir', 'page'].forEach(function (k) { p.delete(k); });
    if (order.value) goal('sort_change', { column: order.value });
    if (form && query().toString() !== was) return apply(order.value);      // заодно применяем то, что уже набрано в условиях
    if (order.value) p.set('sort', order.value);
    location.href = location.pathname + (p.toString() ? '?' + p : '');
  }); });

  // ── подсказки к цифрам и карточка канала. Текст берётся со страницы, карточка грузится при наведении
  var tip = null, tipFor = null, tipTimer, hover = window.matchMedia('(hover:hover)').matches, cards = {}, over = null;
  function hide() { clearTimeout(tipTimer); if (tip) tip.remove(); tip = tipFor = null; }
  function put(el, at) {
    d.body.appendChild(el);
    var a = at.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(8, Math.min(a.left, innerWidth - w - 8)) + 'px';
    el.style.top = (a.bottom + 6 + h > innerHeight && a.top > h + 6 ? a.top - h - 6 : a.bottom + 6) + 'px';
  }
  function words(el) { var t = el.dataset.tip, own = el.dataset.t && $('#t-' + el.dataset.t); return t || (own ? own.textContent : ''); }
  function showTip(el) {
    var text = words(el); hide(); if (!text) return;
    tip = d.createElement('div'); tip.className = 'tp'; tip.textContent = text; tip.setAttribute('role', 'tooltip'); tipFor = el; put(tip, el);
  }
  function showCard(a) {
    var id = a.dataset.peek;
    (cards[id] = cards[id] || fetch('/api/peek/' + id).then(function (r) { if (!r.ok) throw 0; return r.text(); })).then(function (html) {
      if (over !== a) return;
      hide(); tip = d.createElement('div'); tip.className = 'card'; tip.innerHTML = html; tipFor = a; put(tip, a); goal('peek_open', { place: place || 'page' });
    }).catch(function () { delete cards[id]; });
  }
  d.addEventListener('mouseover', function (e) {
    if (!hover) return;
    if (tip && tip.contains(e.target)) { clearTimeout(tipTimer); return; }
    var a = e.target.closest('[data-peek]'), el = a || e.target.closest('[data-t],[data-tip]');
    if (el === over && el) { if (el === tipFor) clearTimeout(tipTimer); return; }
    over = el; clearTimeout(tipTimer);
    if (!el) { if (tip) tipTimer = setTimeout(hide, tip.className === 'card' ? 200 : 0); return; }
    tipTimer = setTimeout(function () { if (a) showCard(a); else showTip(el); }, 300);
  });
  d.addEventListener('focusin', function (e) { if (e.target.matches('[data-t]') && e.target.matches(':focus-visible')) showTip(e.target); });
  d.addEventListener('focusout', function () { if (tip && tip.className === 'tp') hide(); });
  // Касание: подсказка у того, что само никуда не ведёт.
  d.addEventListener('click', function (e) {
    if (hover) return;
    var el = e.target.closest('[data-t],[data-tip]'), same = el && el === tipFor;
    hide(); if (el && !same && !e.target.closest('a,button,label')) showTip(el);
  });
  window.addEventListener('scroll', hide, { passive: true, capture: true });
  d.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    over = null; hide();
    all('details.fb[open], details.dd[open]').forEach(function (x) {
      if (x.matches('.dd')) all('input', x).forEach(function (i) { i.value = i.defaultValue; });     // отмена, а не «применить»
      x.open = false; $('summary', x).focus();
    });
  });

  // ── отзывы: та же отправка, но без перезагрузки
  function sent(f, text) { var p = d.createElement('p'); p.className = 'ok'; p.textContent = text; p.tabIndex = -1; f.textContent = ''; f.appendChild(p); $('#say').textContent = text; }
  function send(f, data, done) {
    return fetch('/feedback', { method: 'POST', headers: { Accept: 'application/json' }, body: new URLSearchParams(data) })
      .then(function (r) { if (!r.ok) throw r.status; done(); })
      .catch(function (x) { toast(x === 422 ? 'Напишите пару слов или отметьте, что неверно' : x === 429 || x === 503 ? 'Слишком часто. Попробуйте через минуту' : 'Не получилось отправить, попробуйте ещё раз'); });
  }
  d.addEventListener('submit', function (e) {
    var f = e.target.closest('[data-fb]'); if (!f || f.dataset.busy) { if (f) e.preventDefault(); return; }
    e.preventDefault(); f.dataset.busy = '1';
    var data = new FormData(f), b = e.submitter, kind = f.dataset.fb;
    if (b && b.name) data.append(b.name, b.value);
    var vote = data.get('vote');
    send(f, data, function () {
      if (kind === 'passport') goal('passport_vote', { vote: vote }); else goal('feedback_sent', { form: kind });
      if (kind === 'found') { try { localStorage.setItem('fb.asked', String(Date.now())); } catch (x) {} }
      sent(f, vote === 'yes' && f.dataset.yes ? f.dataset.yes : f.dataset.done);
      if (f.hasAttribute('data-fix') && vote === 'no') {
        var fix = d.createElement('button'); fix.type = 'button'; fix.className = 'lk'; fix.textContent = 'Что исправить?';
        fix.addEventListener('click', function (x) {
          x.stopPropagation(); var w = $('details.fb [data-fb=wrong]'); if (!w) return;
          w.parentNode.open = true; var box = $('[value=about]', w); if (box) box.checked = true;
          w.parentNode.scrollIntoView({ block: 'center' }); var t = $('textarea', w); if (t) t.focus();
        });
        f.appendChild(fix);
      }
    }).then(function () { delete f.dataset.busy; });
  });
  // «Нашли подходящий канал?» — не чаще раза в месяц и не на первой же странице визита.
  var ask = $('[data-ask]');
  if (ask) {
    var pages = 1, last = 0;
    try { pages = (+sessionStorage.getItem('fb.pages') || 0) + 1; sessionStorage.setItem('fb.pages', pages); last = +localStorage.getItem('fb.asked') || 0; } catch (e) {}
    if (pages > 2 && Date.now() - last > 30 * 864e5) ask.hidden = false;
  }

  // ── графики рисуются один раз, когда попали на экран
  var draws = all('.draw');
  if (!window.IntersectionObserver) draws.forEach(function (x) { x.classList.add('seen'); });
  else {
    var eye = new IntersectionObserver(function (found) {
      found.forEach(function (x) { if (x.isIntersecting) { x.target.classList.add('seen'); eye.unobserve(x.target); } });
    }, { threshold: 0.15 });
    draws.forEach(function (x) { eye.observe(x); });
  }

  // ── подсказки поиска
  all('[data-find]').forEach(function (f, n) {
    var input = $('input', f), pop = null, at = -1, wait, turn = 0;
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-expanded', 'false'); input.setAttribute('aria-controls', 'pop' + n);
    function close() { if (pop) pop.remove(); pop = null; at = -1; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); }
    function show(items) {
      close(); if (!items.length) return;
      pop = d.createElement('div'); pop.className = 'sug'; pop.id = 'pop' + n; pop.setAttribute('role', 'listbox');
      items.forEach(function (it, i) {
        var a = d.createElement('a'); a.href = it.url; a.id = 'pop' + n + '-' + i; a.setAttribute('role', 'option'); a.tabIndex = -1;
        a.setAttribute('data-goal', 'suggest_click'); a.setAttribute('data-p', JSON.stringify({ platform: it.platform }));
        var pic = d.createElement(it.avatar ? 'img' : 'span'); pic.className = 'av s28';
        if (it.avatar) { pic.src = it.avatar; pic.alt = ''; pic.dataset.i = it.initials; } else pic.textContent = it.initials;
        var name = d.createElement('span'); name.className = 'el'; name.textContent = it.name;
        var note = d.createElement('span'); note.className = 'note n'; note.textContent = it.code + ', ' + it.subs;
        a.append(pic, name, note); pop.append(a);
      });
      f.append(pop); avatars(pop); input.setAttribute('aria-expanded', 'true');
    }
    input.addEventListener('input', function () {
      clearTimeout(wait); var q = input.value.trim(), mine = ++turn;
      if (q.length < 2) return close();
      wait = setTimeout(function () {
        fetch('/search/suggest?q=' + encodeURIComponent(q)).then(function (r) { return r.ok ? r.json() : { items: [] }; })
          .then(function (x) { if (mine === turn && d.activeElement === input) show(x.items); }).catch(close);
      }, 180);
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { if (pop) e.preventDefault(); return close(); }     // сам текст запроса остаётся
      if (!pop || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Enter')) return;
      var links = all('a', pop);
      if (e.key === 'Enter') { if (at >= 0) { e.preventDefault(); links[at].click(); } return; }
      e.preventDefault(); at = (at + (e.key === 'ArrowDown' ? 1 : links.length)) % links.length;
      links.forEach(function (a, i) { a.classList.toggle('on', i === at); a.setAttribute('aria-selected', i === at); });
      input.setAttribute('aria-activedescendant', links[at].id);
    });
    input.addEventListener('blur', function () { turn++; setTimeout(close, 200); });
  });

  // ── картинка не открылась: вместо неё буквы
  function letters(img) { var s = d.createElement('span'); s.className = img.className; s.textContent = img.dataset.i; if (img.parentNode) img.replaceWith(s); }
  function avatars(root) {
    all('img[data-i]', root).forEach(function (img) {
      if (img.complete && !img.naturalWidth && img.currentSrc) letters(img); else img.addEventListener('error', function () { letters(img); });
    });
  }

  // ── плашка cookie: отметка общая с прежним видом
  var note = $('#cookie-notice'), seen = false;
  try { seen = localStorage.getItem('fomobase.cookie-notice') === '1'; } catch (e) {}
  if (!seen) {
    note.hidden = false;
    $('#cookie-notice-ok').addEventListener('click', function () { try { localStorage.setItem('fomobase.cookie-notice', '1'); } catch (e) {} note.hidden = true; });
  }

  // «Назад» возвращает и выбранные поля, хотя список на странице прежний: ставим их по адресу.
  function fields() {
    all('[data-sort] option').forEach(function (o) { o.selected = o.defaultSelected; });
    if (!form) return;
    var open = more.checked; form.reset(); more.checked = open;
    all('[data-show]', form).forEach(function (b) { b.textContent = 'Показать'; });
  }
  window.addEventListener('pageshow', function () { counts(); restore(); fields(); });
  window.addEventListener('storage', counts);
  // выбранная площадка и столбец, по которому стоит порядок, на узком экране видны сразу
  function reveal() {
    all('.tl [aria-current], .tw th[aria-sort]').forEach(function (on) {
      var row = on.closest('.tl,.tw'), a = on.getBoundingClientRect(), b = row.getBoundingClientRect(), left = b.left, right = b.right;
      if (row.scrollWidth <= row.clientWidth || !a.width) return;
      if (on.closest('.t')) { left = on.parentNode.children[1].getBoundingClientRect().right; right = on.parentNode.lastElementChild.getBoundingClientRect().left; }  // края заняты закреплёнными столбцами
      if (a.right > right || a.left < left) row.scrollLeft += (a.left + a.right - left - right) / 2;
    });
  }
  reveal(); window.addEventListener('resize', reveal);
  counts(); dense(); avatars(d); restore(); showList();
})();
