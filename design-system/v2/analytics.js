/* События нового фронта для Яндекс Метрики. Список целей — deploy/metrika_goals.py.
   В параметры идут только места, площадки, названия полей и числа: ни текстов
   запросов, ни комментариев, ни состава списка. */
(function () {
  'use strict';
  var COUNTER = 112192205;
  function goal(name, params) {
    try { window.ym(COUNTER, 'reachGoal', name, params || {}); } catch (e) {}
    // В GA4 идёт одно событие: переход к заказу.
    if (name === 'order_click') { try { window.gtag('event', name, params || {}); } catch (e) {} }
  }
  function params(el) {
    try { return JSON.parse(el.getAttribute('data-p') || '{}'); } catch (e) { return {}; }
  }
  window.fbGoal = goal;
  function onClick(e) {
    var el = e.target.closest && e.target.closest('[data-goal]');
    if (el) goal(el.getAttribute('data-goal'), params(el));
  }
  document.addEventListener('click', onClick, true);
  // Средняя кнопка мыши открывает вкладку, но события click не даёт.
  document.addEventListener('auxclick', function (e) { if (e.button === 1) onClick(e); }, true);
  document.addEventListener('toggle', function (e) {
    var el = e.target;
    if (el.open && el.hasAttribute('data-goal-open') && !el.fbSeen) {
      el.fbSeen = true;
      goal(el.getAttribute('data-goal-open'), params(el));
    }
  }, true);
  var empty = document.querySelector('[data-empty]');
  if (empty) goal('results_empty', { fields: empty.getAttribute('data-empty') });
  var shared = document.querySelector('[data-shared]');
  if (shared) goal('list_open_shared', { count: +shared.getAttribute('data-shared') });
  if (location.pathname === '/search' && /[?&]q=[^&]/.test(location.search)) {
    goal('search_submit', { found: document.querySelector('.t') ? 'yes' : 'no' });
  }
  if (location.pathname === '/report/thanks') goal('report_sent');
})();
