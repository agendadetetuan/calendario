/* Aviso de cookies de Agenda de Tetuán.
   Google Analytics NO se carga hasta que la persona lo acepta. Su elección se guarda en este navegador
   (localStorage, clave "agenda-cookies") y puede cambiarla en cualquier momento desde el enlace «Cookies» del pie. */
(function () {
  var GA_ID = 'G-F4SPJ6S3CE', KEY = 'agenda-cookies';
  var me = document.currentScript;
  var BASE = me && me.src ? new URL('.', me.src).href : '';
  var MORE = BASE + 'faq.html#cookies';

  function read() { try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { return null; } }
  function save(v) { try { localStorage.setItem(KEY, JSON.stringify({ analytics: v, date: new Date().toISOString().slice(0, 10) })); } catch (e) {} }

  function loadGA() {
    if (window.__gaLoaded) { window['ga-disable-' + GA_ID] = false; return; }
    window.__gaLoaded = true;
    var s = document.createElement('script'); s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + GA_ID; document.head.appendChild(s);
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { dataLayer.push(arguments); };
    gtag('js', new Date()); gtag('config', GA_ID);
  }
  function stopGA() {                       // al rechazar (o retirar el permiso): se detiene y se borran sus cookies
    window['ga-disable-' + GA_ID] = true;
    var host = location.hostname;
    document.cookie.split(';').forEach(function (c) {
      var n = c.split('=')[0].trim();
      if (n === '_ga' || n.indexOf('_ga_') === 0 || n === '_gid' || n.indexOf('_gat') === 0) {
        ['', host, '.' + host].forEach(function (d) {
          document.cookie = n + '=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/' + (d ? '; domain=' + d : '');
        });
      }
    });
  }

  var css = '#cookie-banner{position:fixed;left:12px;right:12px;bottom:12px;z-index:2000;max-width:760px;margin:0 auto;background:#fff;border:2px solid #003DA5;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.25);padding:16px 18px;font-family:"DM Sans",system-ui,sans-serif;color:#18181F;font-size:.92rem;line-height:1.5}' +
    '#cookie-banner[hidden]{display:none}' +
    '#cookie-banner p{margin:0 0 12px}#cookie-banner a{color:#003DA5;font-weight:600}' +
    '#cookie-banner .ck-now{color:#6B6B80;font-size:.82rem}' +
    '#cookie-banner .ck-row{display:flex;gap:10px}' +
    '#cookie-banner button{flex:1;min-width:0;padding:11px 18px;border:none;border-radius:24px;font:700 .95rem "DM Sans",system-ui,sans-serif;color:#fff;cursor:pointer}' +   /* los dos botones, mismo tamaño y peso */
    '#cookie-banner .ck-yes{background:#003DA5}#cookie-banner .ck-no{background:#3a3a4a}' +
    '#cookie-banner button:hover{opacity:.9}#cookie-banner button:focus-visible{outline:3px solid #E3051B;outline-offset:2px}' +
    '@media(max-width:480px){#cookie-banner .ck-row{flex-direction:column}}';
  var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  var box;
  function build() {
    box = document.createElement('div'); box.id = 'cookie-banner'; box.setAttribute('role', 'region'); box.setAttribute('aria-label', 'Aviso de cookies'); box.hidden = true;
    box.innerHTML = '<p><strong>🍪 Cookies de analítica.</strong> Si lo aceptas, usamos Google Analytics para saber cuánta gente visita la web y qué partes se usan. ' +
      'Si lo rechazas, no se carga. <a href="' + MORE + '">Más información</a><br><span class="ck-now" hidden></span></p>' +
      '<div class="ck-row"><button type="button" class="ck-no">Rechazar</button><button type="button" class="ck-yes">Aceptar</button></div>';
    document.body.appendChild(box);
    box.querySelector('.ck-yes').addEventListener('click', function () { save(true); loadGA(); hide(); });
    box.querySelector('.ck-no').addEventListener('click', function () { save(false); stopGA(); hide(); });
  }
  function show() {
    if (!box) build();
    var c = read(), now = box.querySelector('.ck-now');
    if (c) { now.hidden = false; now.textContent = 'Tu elección actual: ' + (c.analytics ? 'aceptadas' : 'rechazadas') + '.'; } else { now.hidden = true; }
    box.hidden = false;
  }
  function hide() { if (box) box.hidden = true; }

  function init() {
    var c = read();
    if (c && c.analytics) loadGA(); else if (!c) show();
    document.addEventListener('click', function (e) {
      var t = e.target.closest && e.target.closest('[data-cookie-settings]');
      if (t) { e.preventDefault(); show(); }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
  window.agendaCookies = { open: show };
})();
