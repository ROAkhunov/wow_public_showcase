#!/usr/bin/env python3
"""Проверка вида перед выкладкой: страницы открываются в браузере на всей линейке ширин.

Снимки на трёх ширинах 26.12.2026 пропустили строку, которая ломалась на две между ними, и подпись
«Порядок: …» на месте переключателя. Поэтому здесь правила, а не взгляд:

вид       страница шире экрана; строка с `data-oneline` сломалась или прячет часть кнопок; прижатый вправо
          блок уехал на вторую строку; текст кнопки в две строки или обрезан; кнопки налезают друг на друга;
          блок вылез за панель; подпись «Порядок», «Вид», «Сортировка» стоит без самого переключателя; текст на
          тексте, слово разорвано, «Заказать» или выбранное за краем, пропало или сливается с фоном;
действия  порядок, вид, площадки, страницы, условия, выбор строк, сравнение и подсказки нажимаются на телефоне,
          планшете и компьютере, список после этого другой, а выбранное видно.

    python3 deploy/look.py http://127.0.0.1:8611            всё, около минуты
    python3 deploy/look.py http://127.0.0.1:8611 --shots D  ещё и снимки в папку D
    python3 deploy/look.py https://fomobase.ru              живой сайт после выкладки

Нужны живые данные: на выдуманных числа и названия короче. Как поднять такой сайт у себя: `deploy/README.md`.
Удачный прогон ставит отметку, без неё `.githooks/pre-push` не пропускает правки вида. Нужен playwright.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parent.parent
LOOKS = ("app/templates/v2", "design-system/v2", "design-system/fonts", "app/v2/view.py")     # от чего зависит вид
PHONE = (320, 360, 390, 430, 480, 600, 768, 820)
#: обе стороны каждой границы раскладки из `v2.css`: строка ломается на самой узкой ширине своего шага.
#: Новая граница в стилях добавляется и сюда
DESK = (821, 859, 900, 1000, 1001, 1040, 1041, 1100, 1150, 1151, 1190, 1191, 1250, 1251, 1279, 1280, 1340, 1366, 1400, 1401,
        1440, 1500, 1501, 1600, 1920, 2560)
KEY = (320, 360, 390, 821, 1024, 1041, 1280, 1366, 1401, 1440, 1501, 1920)      # для страниц, чей шаблон уже проверен
WIDER = (821, 1041, 1280, 1401, 1501)                        # здесь ещё и шрифт шире: узкие места каждого шага
#: вместо аватаров у себя, где их нет: картинка 2:1, на ней видно растягивание
PIC = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="150"><rect width="300" height="150" fill="#caa"/></svg>'
#: кнопка целиком на экране и ничем не закрыта, без прокрутки: playwright сам докрутил бы и до обрезанной
HIT = "e => { const r = e.getBoundingClientRect(); return [8, r.width / 2, r.width - 8].every(x => e.contains(document.elementFromPoint(r.left + x, r.top + r.height / 2))); }"
REST = 45                    # сколько секунд ждать, если живой сайт принял проверку за робота
SHOTS = (390, 1024, 1280, 1366, 1440, 1536, 1920)
TOPIC, CITY = quote("новости-и-сми"), "moskva"
PAGES = ["/", "/tg", "/vk", "/max", "/yt", "/?sort=views", "/tg?sort=subs&dir=asc", "/tg?sort=adv&dir=asc", "/tg?page=2",
         "/tg?page=1500", "/tg?subs_min=10000&subs_max=500000&order=1", "/tg?subs_min=900000000", f"/category/{TOPIC}", f"/category/{TOPIC}/vk", f"/city/{CITY}",
         "/search?q=" + quote("новости"), "/search?q=mash", "/search?q=zzqqxxzz", "/rankings", "/topics", "/cities",
         "/advertisers", "/podborki", "/compare", "/list", "/about", "/menu", "/privacy", "/report", "/reklama-v-telegram", "/net-takoj-stranicy"]
#: тот же шаблон с другими данными: полная линейка ширин уже пройдена на соседе
TWINS = ("/vk", "/max", "/yt", "/?sort=views", "/tg?sort=adv&dir=asc", "/tg?page=2", "/tg?subs_min=10000&subs_max=500000&order=1", f"/category/{TOPIC}/vk")

RULES = r"""desk => {
  const out = [], W = innerWidth, keep = f => { const m = new Map(); return e => { let v = m.get(e); if (v === undefined) m.set(e, v = f(e)); return v; }; };
  const R = keep(e => e.getBoundingClientRect()), S = keep(e => getComputedStyle(e));
  const seen = keep(e => { const r = R(e); return r.width > 1 && r.height > 1 && e.checkVisibility({opacityProperty: true, visibilityProperty: true}); });
  const say = e => ((e.innerText || e.getAttribute('aria-label') || e.className || e.tagName) + '').trim().replace(/\s+/g, ' ').slice(0, 60);
  const add = (rule, e, more) => out.push([rule, say(e) + (more ? ' · ' + more : '')]);
  const lines = es => { const ys = es.map(e => { const r = R(e); return r.top + r.height / 2; }).sort((a, b) => a - b); let n = 1; for (let i = 1; i < ys.length; i++) if (ys[i] - ys[i - 1] > 9) n++; return n; };
  const all = (s, r) => [...(r || document).querySelectorAll(s)].filter(seen);
  const clipped = (e, top) => { for (let p = e.parentElement; p && p !== top; p = p.parentElement) if (S(p).overflowX !== 'visible') return true; return false; };

  if (document.documentElement.scrollWidth > W + 1) {
    const e = all('body *').find(e => R(e).right > W + 1 && !clipped(e, document.body)); add('страница шире экрана', e || document.body, document.documentElement.scrollWidth + ' > ' + W);
  }
  for (const box of all(desk ? '[data-oneline]' : '[data-oneline=""]')) {
    const leaf = all('a,button,select,span.chip,b', box);
    if (lines(leaf) > 1) add('строка сломалась', box);
    if (desk) for (const e of [box, ...all('*', box)]) if (!/^(SELECT|OPTION|svg|path)$/.test(e.tagName) && e.scrollWidth > e.clientWidth + 1 && e.clientWidth && S(e).display !== 'inline') { add('в строке не всё видно', e, e.scrollWidth + ' > ' + e.clientWidth); break; }
    if (box.dataset.oneline) continue;             // в списке страниц и панели выбора текст законный
    const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const t = walk.currentNode, p = t.parentElement; if (t.data.trim() && seen(p) && !p.closest('a,button,label,select,.chip,noscript')) add('подпись вместо кнопки', p); }
  }
  for (const e of all('main *, .picks *')) {
    const own = [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim());
    if (own && /^(Порядок|Сортировка|Сортировать|Вид|Показывать по)(:|$)/.test(say(e)) && !e.closest('a,button,select,option') && !(e.closest('label') && e.closest('label').control)) add('подпись без переключателя', e);
    const s = S(e);
    if (desk && s.display === 'flex' && s.flexWrap === 'wrap') {
      const kids = [...e.children].filter(seen), last = kids[kids.length - 1];
      if (kids.length > 1 && last && last !== kids[0]) {
        const a = R(kids[0]), b = R(last);
        // прижатый вправо блок, оставшийся один на своей строке
        const pushed = b.left - R(e).left > 60 && b.top >= a.bottom - 1 && !kids.some(k => k !== last && R(k).bottom > b.top + 1);
        if (pushed) add('правый блок на второй строке', e, say(last));
      }
    }
  }
  for (const e of all('.bt,.chip,button,.ord,.cta,.nav a,.dock a')) {
    if (e.closest('.t tbody') && !e.matches('.ord')) continue;
    const range = document.createRange(); range.selectNodeContents(e);
    const tops = [...range.getClientRects()].filter(r => r.width > 1 && r.height > 6).map(r => r.top + r.height / 2).sort((a, b) => a - b);
    if (e.tagName !== 'SELECT' && tops.length && tops[tops.length - 1] - tops[0] > 13 && !(!desk && e.closest('.empty .list'))) add('кнопка в две строки', e);
    if (e.tagName !== 'SELECT' && e.scrollWidth > e.clientWidth + 2 && S(e).display !== 'inline') add('текст кнопки обрезан', e);
  }
  const pen = document.createElement('canvas').getContext('2d');
  for (const e of all('select')) {
    const s = S(e); pen.font = s.fontWeight + ' ' + s.fontSize + ' ' + s.fontFamily;
    const need = pen.measureText(e.selectedOptions[0] ? e.selectedOptions[0].text : '').width, room = e.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    if (need > room + 1 && W >= 360) add('выбранное не помещается', e, (e.selectedOptions[0] || {}).text + ' ' + Math.round(need) + ' > ' + Math.round(room));
  }
  for (const e of all('.tl [aria-current],.tw th[aria-sort]')) {
    const r = R(e), b = R(e.closest('.tl,.tw')), row = e.closest('.t tr'), stuck = row && S(row.lastElementChild).position === 'sticky';
    if (r.left < (stuck ? R(row.children[1]).right : b.left) - 2 || r.right > (stuck ? R(row.lastElementChild).left : b.right) + 2) add('выбранное за краем', e);
  }
  if (desk) for (const e of all('.t .ord').slice(0, 1)) {
    const r = R(e), box = R(e.closest('.pn'));
    if (r.right > Math.min(box.right, W) || r.left < box.left) add('«Заказать» видно только после прокрутки вбок', e, Math.round(r.right) + ' > ' + Math.round(box.right));
  }
  for (const e of all('.t thead th,.d thead th')) if (e.scrollWidth > e.clientWidth + 2) add('заголовок колонки обрезан', e);
  for (const e of all('.t tbody td.r,.d tbody td.r')) if (e.scrollWidth > e.clientWidth + 2) { add('число не помещается в колонку', e, e.scrollWidth + ' > ' + e.clientWidth); break; }
  for (const pn of all('.pn')) { if (S(pn).borderRightWidth === '0px') continue; const p = R(pn); for (const e of all('*', pn)) if (R(e).right > p.right + 1.5 && !clipped(e, pn) && S(e).position !== 'absolute' && !e.closest('.dd>div,svg')) { add('вылезло за панель', e, Math.round(R(e).right - p.right) + ' px'); break; } }
  const floats = '.picks,.dock,.cookie,.tbar,.side,.tp,.card,.pop,.toast,.totop,.dd>div,.go';
  const body = keep(e => { if (S(e).display !== 'inline') return [R(e)]; const s = S(e), up = parseFloat(s.paddingTop), low = parseFloat(s.paddingBottom); return [...e.getClientRects()].map(r => ({left: r.left, right: r.right, top: r.top + up, bottom: r.bottom - low})); });
  const hit = all('main a,main button,main select,main summary,main input:not([type=hidden])').filter(e => !e.closest(floats) && !e.closest('.t tbody') && S(e).opacity > 0);
  for (let i = 0; i < hit.length; i++) for (let j = i + 1; j < Math.min(hit.length, i + 40); j++) {
    const a = hit[i], b = hit[j]; if (a.contains(b) || b.contains(a) || a.closest('label') && a.closest('label') === b.closest('label')) continue;
    // ссылка в тексте занимает несколько строк, поэтому меряем строки, а не общий прямоугольник, и без полей
    const near = body(a).some(x => body(b).some(y => Math.min(x.right, y.right) - Math.max(x.left, y.left) > 3 && Math.min(x.bottom, y.bottom) - Math.max(x.top, y.top) > 3));
    if (near && !clipped(a, null) && !clipped(b, null)) add('налезают друг на друга', a, say(b));
  }
  // ── текст, как его видит человек: каждая строка отдельно, без того, что срезали предки
  const own = '.dock,.picks,.cookie,.toast,.tbar,.tp,.card', boxes = [], told = new Set(), walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const rgb = c => (c.match(/[\d.]+/g) || []).map(Number), lum = c => { const [r, g, b] = c.map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const under = keep(e => { const s = S(e), c = rgb(s.backgroundColor); return s.backgroundImage !== 'none' ? null : c.length < 4 || c[3] > .9 ? c : e.parentElement ? under(e.parentElement) : [255, 255, 255]; });
  while (walker.nextNode()) {
    const t = walker.currentNode, p = t.parentElement;
    if (!t.data.trim() || !seen(p) || p.closest('noscript,script,style,select,.vh,.skip,.hp,.t tbody tr.row:nth-child(n+13)') || p.closest('details:not([open])') && !p.closest('summary')) continue;
    const range = document.createRange(); range.selectNodeContents(t);
    const rects = [...range.getClientRects()].filter(r => r.width > 1 && r.height > 4); if (!rects.length) continue;
    const back = under(p), ink = lum(rgb(S(p).color).slice(0, 3)), b0 = back && lum(back.slice(0, 3)), k = back ? (Math.max(b0, ink) + .05) / (Math.min(b0, ink) + .05) : 9;
    if (k < 2.2) add('текст сливается с фоном', p, k.toFixed(1));
    if (parseFloat(S(p).fontSize) < 10) add('слишком мелко', p, S(p).fontSize);
    if (!p.closest('.nm,.el,.fold,.txt,.about,.lead,h1') && /^\s*(None|undefined|null|nan|NaN)\s*$|\bundefined\b|\bNaN\b|\{\{|\}\}|\{%|<\/?\w+[^<]*>|&(nbsp|amp|lt|gt|quot|#\d+);/.test(t.data)) add('на экране код', p);
    const left = Math.min(...rects.map(r => r.left)), right = Math.max(...rects.map(r => r.right)), low = Math.max(...rects.map(r => r.bottom)), cut = [];
    let free = true;
    for (let a = p; a && a !== document.documentElement; a = a.parentElement) {
      const s = S(a); if (s.display === 'inline' || s.overflowX === 'visible' && s.overflowY === 'visible') continue;
      const box = R(a); cut.push(box);
      if (/auto|scroll/.test(s.overflowX) || s.textOverflow === 'ellipsis') free = false;      // прокрутят или увидят многоточие
      if (free && (right > box.right + 2 || left < box.left - 2 || low > box.bottom + 5)) { add('обрезано краем', p); free = false; }
    }
    if (free && (right > W + 1 || left < -1)) add('текст за краем экрана', p);
    const cell = p.closest('.t td,.t th,.cmp th,.tw.sc th,.tw.sc td');
    if (!p.closest(own) && !(cell && S(cell).position === 'sticky')) for (const r of rects) {
      const b = {p, l: r.left, r: r.right, t: r.top + r.height * .2, b: r.bottom - r.height * .2};
      for (const c of cut) { b.l = Math.max(b.l, c.left); b.r = Math.min(b.r, c.right); b.t = Math.max(b.t, c.top); b.b = Math.min(b.b, c.bottom); }
      if (b.r - b.l > 3 && b.b - b.t > 2) boxes.push(b);
    }
  }
  boxes.sort((a, b) => a.t - b.t);
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length && boxes[j].t < boxes[i].b - 2; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.p !== b.p && !told.has(a.p) && Math.min(a.r, b.r) - Math.max(a.l, b.l) > 3) { told.add(a.p); add('текст на тексте', a.p, say(b.p)); }
  }
  for (const b of boxes) {
    const x = (b.l + b.r) / 2, y = (b.t + b.b) / 2, top = x >= 0 && x < W && y >= 0 && y < innerHeight && document.elementFromPoint(x, y);
    if (top && !b.p.contains(top) && !top.closest(own) && !(top.closest('td,th') && S(top.closest('td,th')).position === 'sticky') && !told.has(b.p)) { told.add(b.p); add('чем-то закрыто', b.p, say(top).slice(0, 25)); }
  }
  // ── заголовки и строки, которые обязаны стоять в один ряд
  for (const e of all('h1,h2,h3')) if (!e.matches('.el') && e.scrollWidth > e.clientWidth + 1 && S(e).display !== 'inline') add('заголовок обрезан', e);
  for (const e of all('main h1')) if (desk && R(e).height > parseFloat(S(e).lineHeight) * 1.5 && R(e).width < R(e.closest('main')).width * .4) add('заголовок ломается, хотя место есть', e);
  for (const e of all('.t thead th *,.d thead th *')) if (e.scrollWidth > e.clientWidth + 1 && S(e).overflowX !== 'visible') add('заголовок колонки обрезан', e);
  for (const e of all('.chk span')) if (R(e).height > parseFloat(S(e).lineHeight) * 1.5) add('подпись в две строки', e);
  for (const [s, from] of [['.pager', 821], ['.ph', 1060], ['.hd', 1100], ['.bar', 1260]]) if (W >= from) for (const e of all(s)) {
    const kids = [...e.children].filter(seen); if (kids.some(k => R(k).top >= R(kids[0]).bottom - 1)) add('блок ушёл на вторую строку', e);
  }
  // ── чего на экране нет, хотя в разметке есть
  for (const s of [desk ? '.side .nav a' : '.dock a', desk ? '.side .logo' : '.tbar .logo', 'h1', '.foot a', '.t tbody tr.row', '.t .nm a', '.t .av', '.ord', '.cta', '.pager a', '.tabs .chip', '.sec .chips .chip:not(.fb *,.ask *)', '.d tbody td', '.nums b', '.big b', '.links .bt', '.spark', desk && '.bar .f', W > 1040 && '.dens button'])
    if (s) { const e = [...document.querySelectorAll(s)]; if (e.length && !e.some(seen)) out.push(['пропало с экрана', s]); }
  for (const e of document.querySelectorAll('main a,main button,main .av,main .n,main td')) { const r = R(e); if (r.width > 8 && r.height > 8 && !seen(e) && e.checkVisibility() && !e.closest('.vh,.hp,.draw:not(.seen)')) add('место занято, но пусто', e); }
  for (const e of all('main h2,main h3')) { const box = e.closest('.cols>*,.sec,.pn') || e.parentElement; if (!box.innerText.replace(e.innerText, '').trim() && !all('svg,img', box).length) add('заголовок без содержимого', e); }
  for (const e of all('main table')) if (!e.tBodies[0] || !e.tBodies[0].rows.length) add('таблица без строк', e);
  for (const e of document.querySelectorAll('.nums b,.big b,.t tbody td.r')) if (!e.textContent.trim() && !e.querySelector('svg,img') && e.parentElement.checkVisibility()) add('пустая цифра', e.parentElement);
  for (const e of document.querySelectorAll('svg use')) if (!document.querySelector(e.getAttribute('href'))) out.push(['значок пропал', e.getAttribute('href')]);
  for (const e of all('.av,.logo img')) if (Math.abs(R(e).width - R(e).height) > 1.5) add('аватар не квадратный', e, Math.round(R(e).width) + '×' + Math.round(R(e).height));
  for (const e of all('img.av')) if (e.naturalWidth && S(e).objectFit === 'fill' && Math.abs(e.naturalWidth / e.naturalHeight - R(e).width / R(e).height) > .05) add('картинка растянута', e, e.getAttribute('src'));
  for (const e of all('a.ord,a.cta,a.bt,a.chip,.pager a,.nav a,.dock a,.t .nm a')) if (/^(#.*|javascript:.*|)$/.test(e.getAttribute('href') || '')) add('ссылка никуда не ведёт', e);
  if (desk) for (const e of document.querySelectorAll('.t tbody .nm a.el')) if (R(e).width < 40 && e.scrollWidth > R(e).width + 1) { add('от названия ничего не осталось', e, Math.round(R(e).width) + ' px'); break; }
  for (const e of all('th,button,.bt,.chip,.lb,h1,h2,h3')) {
    const words = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    while (words.nextNode()) for (const m of words.currentNode.data.matchAll(/\p{L}{4,}/gu)) {
      const r = document.createRange(); r.setStart(words.currentNode, m.index); r.setEnd(words.currentNode, m.index + m[0].length);
      const q = [...r.getClientRects()].filter(x => x.width > 1); if (q.length > 1 && q[q.length - 1].top - q[0].top > 6) add('слово разорвано', e, m[0]);
    }
  }
  return out;
}"""


def browser(play, base, width=1440, height=900, **extra):
    app = play.chromium.launch(args=["--no-sandbox"])
    phone = width <= 820
    ctx = app.new_context(viewport=dict(width=width, height=height), locale="ru-RU", has_touch=phone,
                          user_agent="FomobaseWarmup/1.0", **extra)
    host = urlparse(base).netloc
    if not host.endswith("fomobase.ru"):
        ctx.set_extra_http_headers({"X-Fomobase-UI": "2"})   # вид выбирает nginx, у себя его нет
        ctx.route("**/avatars/**", lambda r: r.fulfill(content_type="image/svg+xml", body=PIC))
    ctx.route(lambda url: urlparse(url).netloc != host, lambda r: r.abort())     # счётчики не трогаем
    ctx.add_init_script("localStorage.setItem('fomobase.cookie-notice','1')")
    ctx.set_default_timeout(6000)
    return app, ctx


def settle(page):
    page.evaluate("document.fonts.ready")
    page.add_style_tag(content="*,*::before,*::after{animation:none!important;transition:none!important}")


def look(job):
    """Сбой одной страницы не должен стоить всего отчёта."""
    try:
        return sweep(job)
    except Exception as e:                              # noqa: BLE001: в отчёт идёт любая причина
        return job[1], [("страница не проверена", str(e).split("\n")[0][:140], [0])]


def sweep(job):
    """Одна страница на всех ширинах. Повтор одного и того же на соседних ширинах сворачивается в промежуток."""
    from playwright.sync_api import sync_playwright
    base, path, shots = job
    found, errors, began = {}, [], time.time()
    with sync_playwright() as play:
        app, ctx = browser(play, base)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)[:120]))
        page.on("response", lambda a: a.status >= 400 and "/assets/" in a.url and found.setdefault(("файл не открылся", f"{a.status} {urlparse(a.url).path}"), [0]))
        answer = page.goto(base + path, wait_until="load", timeout=20000)
        if answer.status == 429:
            time.sleep(REST)
            answer = page.goto(base + path, wait_until="load", timeout=20000)
        settle(page)
        if answer.status >= 500 or answer.status == 429:
            found[("страница не открылась", str(answer.status))] = [0]
        for width in KEY if path in TWINS else PHONE + DESK:
            page.set_viewport_size(dict(width=width, height=900))
            for rule, what in page.evaluate(RULES, width > 820):
                found.setdefault((rule, what), []).append(width)
            if shots and width in SHOTS:
                name = re.sub(r"\W+", "_", path).strip("_")[:40] or "home"
                page.screenshot(path=f"{shots}/{name}-{width}.png", full_page=False)
        # тот же экран, где буквы шире: другой шрифт в системе, увеличенный текст
        page.add_style_tag(content="body{letter-spacing:.025em}")
        for width in WIDER:
            page.set_viewport_size(dict(width=width, height=900))
            for rule, what in page.evaluate(RULES, True):
                if rule in ("строка сломалась", "в строке не всё видно", "правый блок на второй строке"):
                    found.setdefault((rule + ", если шрифт шире", what), []).append(width)
        app.close()
    for e in dict.fromkeys(errors):
        found[("ошибка скрипта", e)] = [0]
    if time.time() - began > 20:
        print(f"долго: {path} {time.time() - began:.0f} с", file=sys.stderr)
    return path, [(rule, what, widths) for (rule, what), widths in found.items()]


def number(text):
    m = re.search(r"([+−-]?)\s*([\d\s\u00a0\u202f]+(?:,\d+)?)\s*(тыс|млн)?", text or "")
    if not m or not m[2].strip():
        return None
    value = float(re.sub(r"\s", "", m[2]).replace(",", ".")) * {"тыс": 1e3, "млн": 1e6}.get(m[3], 1)
    return -value if m[1] in ("−", "-") else value


def act(job):
    """Список на одной ширине: каждый переключатель виден, нажимается и меняет список."""
    from playwright.sync_api import sync_playwright
    base, path, width, more = job
    bad, phone = [], width <= 820
    cells = dict(views=".c-v .n", rate=".c-r .n", subs=".c-s", grow=".c-g", adv=".c-a .n")
    with sync_playwright() as play:
        app, ctx = browser(play, base, width)
        page = ctx.new_page()

        refused = []
        page.on("response", lambda a: a.status == 429 and refused.append(a.url))

        def once(do):
            try:
                return do()
            except Exception as e:                      # noqa: BLE001: в отчёт идёт любая причина
                why = str(e).split("\n")[0][:140]
                return f"нажатие ничего не сделало ({why})" if "Timeout" in why else why

        def step(name, do):
            refused.clear()
            why = once(do)
            if why and refused:                         # лимит от роботов, а не поломка: переждать и повторить
                time.sleep(REST)
                page.goto(base + path, timeout=20000)   # сейчас открыта страница отказа, шаг начинают со списка
                refused.clear()
                why = once(do)
                why = f"сайт отказал по лимиту запросов, шаг не проверен ({why})" if why and refused else why
            if why:
                bad.append((name, why, [width]))

        def rows():
            return page.eval_on_selector_all(".t tbody tr.row .nm a", "e => e.slice(0, 8).map(a => a.getAttribute('href'))")

        def param(key):
            return parse_qs(urlparse(page.url).query).get(key, [""])[0]

        if page.goto(base + path, timeout=20000).status == 429:
            time.sleep(REST)
            page.goto(base + path, timeout=20000)
        usual = rows()
        order = page.locator("[data-sort]:visible")

        def sorting():
            if order.count() != 1:
                return f"выборов порядка на экране: {order.count()}, нужен один"
            values = order.locator("option").evaluate_all("e => e.map(o => o.value)")
            if len(values) < 6:
                return f"вариантов порядка {len(values)}"
            for value in values[1:] if width == 1440 else (values[1], values[-1]):   # ответ сервера от ширины не зависит
                with page.expect_navigation():
                    order.select_option(value)
                if param("sort") != value or order.input_value() != value:
                    return f"{value}: в адресе «{param('sort')}», на экране «{order.input_value()}»"
                if rows() == usual:
                    return f"{value}: список не изменился"
                seen = [number(t) for t in page.locator(f".t tbody tr.row {cells[value]}").all_inner_texts()[:20]]
                seen = [x for x in seen if x is not None]
                if len(seen) > 3 and any(b > a * 1.06 for a, b in zip(seen, seen[1:])):
                    return f"{value}: строки не по убыванию {seen[:6]}"
            page.go_back()
            page.wait_for_timeout(200)
            if order.input_value() != param("sort"):
                return f"после «назад» в списке «{order.input_value()}», а в адресе «{param('sort')}»"
            with page.expect_navigation():
                order.select_option("")
            return None if rows() == usual and not param("sort") else "прежний порядок не вернулся"

        def header():
            page.goto(base + path, timeout=20000)
            for sign in ("", "asc"):
                with page.expect_navigation():
                    page.locator(".t th.c-s a").click()
                if param("sort") != "subs" or param("dir") != sign:
                    return f"колонка: адрес {page.url}"
            shown = order.evaluate("e => e.selectedOptions[0].text")
            return None if shown == "Меньше подписчиков" else f"обратный порядок подписан «{shown}»"

        def density():
            page.goto(base + path, timeout=20000)
            tall = lambda: page.locator(".t tbody tr.row").first.bounding_box()["height"]    # noqa: E731
            before = tall()
            page.locator("[data-dense='1']").click()
            thin = tall()
            page.reload()
            kept = tall()
            page.locator("[data-dense='0']").click()
            return None if thin < before and kept == thin and tall() == before else f"высота строки {before} → {thin} → {kept} → {tall()}"

        def platforms():
            page.goto(base + path, timeout=20000)
            tab = page.locator(".tabs a.chip:not([aria-current])").first
            target = tab.get_attribute("href")
            with page.expect_navigation():
                tab.click()
            on = page.locator(".tabs [aria-current=page]").first.get_attribute("href")
            return None if urlparse(page.url).path == urlparse(target).path == urlparse(on).path and rows() != usual else f"{target} → {page.url}"

        def pages():
            page.goto(base + path, timeout=20000)
            following = page.locator(".pager a[rel=next]")
            if not following.count():
                return None
            with page.expect_navigation():
                following.click()
            return None if param("page") == "2" and rows() and rows() != usual else page.url

        def conditions():
            page.goto(base + path, timeout=20000)
            if width <= 820:
                page.locator("[data-open-cond]").click()
            box = page.locator("[data-cond] [name=order]")
            if box.is_checked():
                return None
            if width <= 820:
                page.locator("label.chk").click()
                with page.expect_navigation():
                    page.locator(".go [data-show]").click()
            else:
                with page.expect_navigation():
                    page.locator("label.chk").click()
            return None if param("order") == "1" and page.locator("[data-cond] [name=order]").is_checked() else page.url

        def opened():
            page.goto(f"{base}{path}?views_min=500")
            if not page.locator("#more").is_checked():
                return "панель «Ещё условия» с заданным условием закрыта"
            with page.expect_navigation():
                page.locator("label.chk").click()
            return None if param("order") == "1" and param("views_min") == "500" else page.url

        def aside():
            page.goto(base + path)
            page.locator(".dd > summary").click()
            box = page.locator(".dd > div").bounding_box()
            if box["x"] < 0 or box["x"] + box["width"] > width:
                return "окно «Подписчики» за краем экрана"
            page.locator("[name=subs_min]").fill("7000")
            with page.expect_navigation():
                page.locator("h1").click()
            return None if param("subs_min") == "7000" else page.url

        def picked():
            page.goto(base + path)
            for i in range(3):
                page.locator(".t tbody .pick label").nth(i).click()
            settle(page)
            wrong = None
            for w in KEY[3:] if width == 1440 else (width,):
                page.set_viewport_size(dict(width=w, height=900))
                wrong = wrong or next((f"{w} px: {rule}: {what}" for rule, what in page.evaluate(RULES, w > 820)), None)
            page.set_viewport_size(dict(width=width, height=900))
            return wrong

        def added():
            """«Добавить канал» в сравнении дополняет выбранное, а не заменяет его."""
            ids = page.goto(base + path) and page.locator(".t [data-peek]").evaluate_all("e => e.map(a => a.dataset.peek)")
            page.goto(f"{base}/compare?ids={ids[0]},{ids[1]}")
            with page.expect_navigation():
                page.locator("[data-add]").click()
            page.goto(base + path)
            page.locator(".t tbody .pick label").nth(2).click()
            with page.expect_navigation():
                page.locator(".picks [data-act=compare]").click()
            return None if param("ids") == ",".join(ids[:3]) else page.url

        def shut(name, spot):
            return None if spot.evaluate(HIT) else f"«{name}» закрыта или обрезана"

        def window():                   # «Подписчики»: окошко целиком поверх списка, число применяется
            page.goto(base + path, timeout=20000)
            if phone:
                page.locator("[data-open-cond]").click()
            page.locator(".dd>summary").click()
            page.locator(".dd [name=subs_min]").fill("10000")
            button = page.locator(".dd [data-show]")
            if phone:
                button.scroll_into_view_if_needed()
            if shut("Показать", button):
                return shut("Показать", button)
            with page.expect_navigation():
                button.click()
            return None if param("subs_min") == "10000" else page.url

        def rest():                 # «Ещё условия» раскрываются и применяются
            page.goto(base + path, timeout=20000)
            if phone:
                page.locator("[data-open-cond]").click()
            page.locator(".fm").click()
            page.locator(".more [name=views_min]").fill("1000")
            button = page.locator(".go [data-show]")
            button.scroll_into_view_if_needed()
            if shut("Показать", button):
                return shut("Показать", button)
            with page.expect_navigation():
                button.click()
            return None if param("views_min") == "1000" else page.url

        def town():                     # выбор города сразу меняет список
            page.goto(base + path, timeout=20000)
            with page.expect_navigation():
                page.locator("[data-cond] [name=city]").select_option(index=1)
            return None if param("city") else page.url

        def choose():                   # отметили строки: панель видна, «В мой список» и «Сравнить» работают
            page.goto(base + path, timeout=20000)
            ticks = page.locator(".t tbody .pick label")
            for goal in ("list", "compare"):
                ticks.nth(0).click()
                ticks.nth(1).click()
                button = page.locator(f".picks [data-act={goal}]")
                if not button.is_visible():
                    return "строки отмечены, а панель не появилась"
                page.wait_for_timeout(300)                  # панель выезжает снизу
                if shut(goal, button):
                    return shut(goal, button)
                if goal == "list":
                    button.click()
                    if page.locator("[data-count=list]:visible").first.inner_text() != "2":
                        return "в меню не прибавилось"
            with page.expect_navigation():
                button.click()
            return None if param("ids").count(",") == 1 else page.url

        def line():                     # щелчок по строке открывает канал
            page.goto(base + path, timeout=20000)
            target = page.locator(".t tbody tr.row .nm a.el").first.get_attribute("href")
            with page.expect_navigation():
                page.locator(".t tbody tr.row td.c-s").first.click()
            return None if urlparse(page.url).path == urlparse(target).path else page.url

        def hints():                    # подсказки поиска видны и не спрятаны под панелью
            page.goto(base + ("/search" if phone else path))
            page.locator("[data-find] input:visible").first.press_sequentially("mash")
            first = page.locator(".sug a").first
            first.wait_for()
            return shut("подсказка поиска", first)

        def bottom():                   # низ страницы не закрыт нижним меню
            page.goto(base + path, timeout=20000)
            page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
            page.wait_for_timeout(100)
            return shut("последняя ссылка", page.locator(".foot a").last)

        def cookie():
            page.add_init_script("localStorage.removeItem('fomobase.cookie-notice')")
            page.goto(base + path, timeout=20000)
            button = page.locator("#cookie-notice-ok")
            if shut("ОК", button):
                return shut("ОК", button)
            button.click()
            return "плашка не закрылась" if button.is_visible() else None

        def card():                     # страница канала: сравнение и список откликаются
            page.goto(base + path, timeout=20000)
            page.goto(base + page.locator(".t tbody tr.row .nm a.el").first.get_attribute("href"))
            for goal in ("one-compare", "one-list"):
                button = page.locator(f"[data-act={goal}]:visible").first
                before = button.inner_text()
                button.click()
                if button.inner_text() == before:
                    return f"«{before}» не откликается"

        def report():                   # форма открывается целиком на экране; не отправляем
            page.goto(base + (path if not phone else "/menu"))
            page.locator("details.fb>summary:visible").first.click()
            button = page.locator("details.fb[open] .bk").first
            return shut("Отправить", button)

        if not more:
            step("порядок не меняется", sorting)
            if path == "/tg":                # от страницы эти действия не зависят
                step("панель выбора", picked)
            if width > 820 and path == "/tg":
                step("условие при открытой панели не применяется", opened)
                step("число подписчиков теряется", aside)
                step("канал не добавляется к сравнению", added)
            if width > 820:
                step("колонка не сортирует", header)
            if width > 1040:
                step("вид не меняется", density)
            step("площадка не переключается", platforms)
            step("страницы не листаются", pages)
            step("условие не применяется", conditions)
        else:                                       # от страницы не зависят, хватает главной
            step("окошко «Подписчики»", window)
            step("ещё условия", rest)
            if width > 820:
                step("город не применяется", town)
            step("выбор строк", choose)
            step("строка не открывает канал", line)
            step("подсказки поиска", hints)
            step("низ страницы", bottom)
            step("карточка канала", card)
            step("форма отзыва", report)
            step("плашка cookie", cookie)
        app.close()
    return path, bad


def cards(base, count=1):
    """Адреса, которых заранее не знаем: карточка с каждой площадки, компания, сравнение."""
    from playwright.sync_api import sync_playwright
    out = []
    with sync_playwright() as play:
        app, ctx = browser(play, base)
        page = ctx.new_page()

        def links(path, css, count=1, key="href"):
            page.goto(base + path)
            return page.locator(css).evaluate_all("(e, a) => e.slice(0, a[0]).map(x => x.getAttribute(a[1]))", [count, key])

        for path in ("/tg", "/vk", "/max", "/yt", "/tg?page=900"):
            out += links(path, ".t tbody tr.row .nm a.el", count)
        out += links("/advertisers", "main table a[href^='/advertisers/']")
        out.append("/compare?ids=" + ",".join(links("/tg", ".t [data-peek]", 4, "data-peek")))
        app.close()
    return out


def stamp():
    """Отпечаток вида: шаблоны и стили нового фронта."""
    total = hashlib.sha256()
    for folder in LOOKS:
        for file in sorted((ROOT / folder).rglob("*")) or [ROOT / folder]:
            if file.is_file():
                total.update(str(file.relative_to(ROOT)).encode() + b"\0" + file.read_bytes())
    return total.hexdigest()


def mark():
    folder = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return (ROOT / folder / "look-ok").resolve()


def span(widths):
    widths = sorted(set(widths))
    return "" if widths == [0] else f"{widths[0]} px" if len(widths) == 1 else f"{widths[0]}–{widths[-1]} px, {len(widths)} шир."


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="http://127.0.0.1:8611")
    ap.add_argument("--shots", help="папка для снимков")
    ap.add_argument("--page", action="append", help="только эти адреса")
    ap.add_argument("--cards", type=int, default=3, help="сколько карточек взять из каждого списка")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", help="отчёт в файл")
    args = ap.parse_args()
    base, began = args.base.rstrip("/"), time.time()
    if args.shots:
        Path(args.shots).mkdir(parents=True, exist_ok=True)
    # браузер открывают только рабочие процессы: после него в самом скрипте они бы зависали
    with ProcessPoolExecutor(args.jobs) as pool:
        pages = args.page or PAGES + pool.submit(cards, base, args.cards).result()
        pages = list(dict.fromkeys(pages))
        lists = [p for p in ("/", "/tg", f"/category/{TOPIC}", f"/city/{CITY}") if p in pages]
        acts = pool.map(act, [(base, "/", w, 1) for w in (390, 1440) if "/" in lists] +
                             [(base, p, w, 0) for p in lists for w in ((390, 1024, 1440) if p == "/tg" else (390, 1440))])
        looks = pool.map(look, [(base, p, args.shots) for p in pages])
        report = [(p, *f) for p, found in [*looks, *acts] for f in found]
    for path, rule, what, widths in sorted(report, key=lambda r: (r[1], r[0])):
        print(f"{rule}: {path}  {what}  {span(widths)}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"страниц {len(pages)}, ширин {len(PHONE + DESK)}, замечаний {len(report)}, {time.time() - began:.0f} с")
    if not report and not args.page and urlparse(base).hostname in ("127.0.0.1", "localhost"):
        mark().write_text(stamp() + "\n")
    return bool(report)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stamp"]:      # для .githooks/pre-push
        done = mark()
        sys.exit(0 if done.exists() and done.read_text().strip() == stamp() else 1)
    sys.exit(main())
