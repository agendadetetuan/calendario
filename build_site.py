#!/usr/bin/env python3
"""
Genera la versión prerenderizada de Agenda Tetuán en ./_site (solo biblioteca estándar).

  index.html (plantilla)  ->  _site/index.html   con los eventos ya escritos en el HTML
  events.json             ->  _site/evento/<slug>-<hash>/index.html  (una página por evento)
                          ->  _site/sitemap.xml, _site/robots.txt

No modifica events.json ni ningún archivo del repositorio: todo se escribe en _site.
Variables opcionales: BUILD_NOW (ISO, para pruebas), LASTMOD_HOME (YYYY-MM-DD, la pone el workflow).
"""
import html, json, os, re, shutil, sys, unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SITE = "https://agendadetetuan.github.io/calendario/"
TZ = ZoneInfo("Europe/Madrid")
OUT = "_site"
SKIP = {".git", ".github", OUT, "bot.py", "build_site.py", "requirements.txt", "runtime.txt",
        ".python-version", "index.before_seo.html", "README.md", "tests"}

MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MESES_L = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre",
           "Octubre", "Noviembre", "Diciembre"]
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]          # weekday(): lunes = 0
DIAS_L = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

esc = lambda s: html.escape(str(s if s is not None else ""), quote=True)


# ── utilidades (slug y hash IDÉNTICOS a evSlug/evHash de index.html) ────────────────
def slug(title):
    t = unicodedata.normalize("NFD", title or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60].rstrip("-")
    return t or "evento"

def short_hash(ev_id):
    h = 2166136261
    for b in str(ev_id).encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return format(h, "08x")[:6]

def ev_path(ev):
    return f"evento/{slug(ev.get('title'))}-{short_hash(ev.get('id'))}/"

def parse_dt(value):
    """'2026-08-29T20:00:00.000Z' -> hora de Madrid; sin zona (lo que guarda el bot) = hora de Madrid."""
    if not value:
        return None
    v = re.sub(r"\.\d+", "", str(value).strip()).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None                      # p. ej. '2026-07-00T00:00:00' (día 0): no es una fecha real
    return d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)

def has_time(d):
    return not (d.hour == 0 and d.minute == 0)

def linkify(text):
    t = esc(text)
    t = re.sub(r"(https?://[^\s]+)", r'<a href="\1" target="_blank" rel="noopener" style="color:var(--azul);word-break:break-all;">\1</a>', t)
    return re.sub(r"([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})", r'<a href="mailto:\1" style="color:var(--azul);">\1</a>', t)

def plain(text, n=None):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if n and len(t) > n:
        t = t[:n].rsplit(" ", 1)[0].rstrip(",.;:-") + "…"
    return t

def telegram_url(ev):
    """source_id de los eventos del bot: '<msg>_<i>' o 'img_<msg>_<i>' -> mensaje original del canal."""
    m = re.match(r"^(?:img_)?(\d+)_\d+$", str(ev.get("source_id") or ""))
    return f"https://t.me/agendatetuan/{m.group(1)}" if m else None

def fecha_larga(d):
    s = f"{DIAS_L[d.weekday()].capitalize()} {d.day} de {MESES_L[d.month - 1].lower()} de {d.year}"
    return s + (f" · {d:%H:%M} h" if has_time(d) else "")


# ── datos ────────────────────────────────────────────────────────────────────────
def load_upcoming(now):
    """Mismo criterio que filterEvents('todos') del front: empieza hoy o después. Ignora fechas inválidas."""
    with open("events.json", encoding="utf-8") as f:
        raw = json.load(f)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out, skipped = [], []
    for ev in raw:
        d = parse_dt(ev.get("datetime"))
        if not ev.get("id") or not ev.get("title") or d is None:
            skipped.append(ev.get("title") or ev.get("id"))
            continue
        if d >= today:
            out.append((d, ev))
    out.sort(key=lambda x: x[0])
    return out, skipped


# ── JSON-LD ──────────────────────────────────────────────────────────────────────
def ld(obj):
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>"

def event_jsonld(ev, d, url):
    start = d.isoformat() if has_time(d) else d.date().isoformat()
    o = {"@context": "https://schema.org", "@type": "Event", "name": ev["title"], "startDate": start,
         "eventStatus": "https://schema.org/EventScheduled", "url": url}
    e = parse_dt(ev.get("end_datetime"))
    if e and e > d:
        o["endDate"] = e.isoformat() if has_time(e) else e.date().isoformat()
    loc = (ev.get("location") or "").strip()
    low = loc.lower()
    if loc.startswith(("http://", "https://")):
        o["eventAttendanceMode"] = "https://schema.org/OnlineEventAttendanceMode"
        o["location"] = {"@type": "VirtualLocation", "url": loc}
    elif loc and not re.search(r"online|virtual|radio|\bfm\b|podcast|emisora|mhz", low):
        o["eventAttendanceMode"] = "https://schema.org/OfflineEventAttendanceMode"
        o["location"] = {"@type": "Place", "name": loc.split(". ")[0] if ". " in loc else loc, "address": loc}
    if ev.get("description"):
        o["description"] = plain(ev["description"], 500)
    if ev.get("image_url"):
        o["image"] = [ev["image_url"]]
    tg = telegram_url(ev)
    if tg:
        o["sameAs"] = tg
    return ld(o)


# ── HTML ─────────────────────────────────────────────────────────────────────────
def home_cards(upcoming):
    parts, last = [], -1
    for d, ev in upcoming:
        if d.month != last:
            parts.append(f'<div class="month-divider"><h2 class="month-label">{MESES_L[d.month - 1]} {d.year}</h2><div class="month-line"></div></div>')
            last = d.month
        href = ev_path(ev)
        card = [f'<article class="event-card" data-ssr="1"><div class="card-top">',
                f'<div class="date-block"><div class="date-weekday">{DIAS[d.weekday()]}</div><div class="date-day">{d.day}</div><div class="date-month">{MESES[d.month - 1]}</div></div>',
                f'<div class="card-info"><h3 class="event-title"><a href="{href}">{esc(ev["title"])}</a></h3>',
                f'<div class="meta-item"><span class="meta-icon">🕐</span>{d:%H:%M}</div>']
        if ev.get("location"):
            card.append(f'<div class="meta-item"><span class="meta-icon">📍</span>{esc(ev["location"])}</div>')
        card.append("</div></div>")
        if ev.get("description"):
            card.append(f'<div class="event-desc">{linkify(ev["description"])}</div>')
        if ev.get("image_url"):
            card.append(f'<img src="{esc(ev["image_url"])}" alt="Cartel: {esc(ev["title"])}" style="width:100%;border-radius:8px;margin-top:4px;object-fit:cover;max-height:220px;" loading="lazy" />')
        card.append(f'<div class="card-actions"><a class="btn-more" href="{href}">Ver más →</a></div></article>')
        parts.append("".join(card))
    return "\n    ".join(parts) or '<div class="empty-state"><h2>Sin actividades</h2><p>No hay eventos próximos</p></div>'

def collection_jsonld(upcoming):
    return ld({"@context": "https://schema.org", "@type": "CollectionPage", "@id": SITE + "#agenda",
               "name": "Próximas actividades en Tetuán", "url": SITE, "inLanguage": "es",
               "isPartOf": {"@id": SITE + "#website"},
               "mainEntity": {"@type": "ItemList", "numberOfItems": len(upcoming), "itemListElement": [
                   {"@type": "ListItem", "position": i + 1, "url": SITE + ev_path(ev), "name": ev["title"]}
                   for i, (d, ev) in enumerate(upcoming)]}})

def build_home(tpl, upcoming):
    h = re.sub(r"<!--SSR-EVENTS-START-->.*?<!--SSR-EVENTS-END-->",
               lambda m: "<!--SSR-EVENTS-START-->\n    " + home_cards(upcoming) + "\n    <!--SSR-EVENTS-END-->", tpl, flags=re.S)
    return h.replace("<!--SSR-JSONLD-->", collection_jsonld(upcoming) if upcoming else "")

EXTRA_CSS = """
    .ev-page { max-width:820px; margin:0 auto; padding:32px 24px 56px; }
    .ev-page .crumb { font-size:0.82rem; margin-bottom:18px; } .ev-page .crumb a { color:var(--azul); text-decoration:none; }
    .ev-page h1 { font-family:'Fraunces',serif; font-size:2rem; line-height:1.2; color:var(--negro); margin:0 0 16px; }
    .ev-page h2 { font-family:'Fraunces',serif; font-size:1.2rem; color:var(--azul); margin:28px 0 10px; }
    .ev-page .meta-item { font-size:1rem; margin-bottom:6px; }
    .ev-page .ev-desc { font-size:1rem; line-height:1.7; color:var(--negro); white-space:pre-line; }
    .ev-page img.cartel { max-width:100%; border-radius:12px; margin-top:20px; }
    .ev-page .ev-links { display:flex; gap:10px; flex-wrap:wrap; margin-top:22px; }
    .ev-page .ev-links a { padding:10px 18px; border-radius:22px; font-weight:600; font-size:0.9rem; text-decoration:none; background:var(--azul); color:#fff; }
    .ev-page .ev-links a.sec { background:transparent; color:var(--azul); border:1.5px solid var(--azul); }
    .ev-page ul.mas { list-style:none; padding:0; } .ev-page ul.mas li { padding:8px 0; border-bottom:1px solid var(--gris-borde); }
    .ev-page ul.mas a { color:var(--azul); text-decoration:none; font-weight:600; } .ev-page ul.mas span { color:var(--gris-texto); font-size:0.85rem; }
"""

def share_desc(ev, d, limit):
    """«Miércoles 2 de septiembre · 19:00 h · Ateneo de Tetuán — descripción…»: lo que importa de un evento en la vista previa."""
    loc = (ev.get("location") or "").strip()
    venue = loc.split(". ")[0] if ". " in loc else loc
    head = f"{DIAS_L[d.weekday()].capitalize()} {d.day} de {MESES_L[d.month - 1].lower()}"
    if has_time(d):
        head += f" · {d:%H:%M} h"
    if venue:
        head += f" · {plain(venue, 60)}"
    body = plain(ev.get("description"))
    full = head + (" — " + body if body else ".")
    if len(full) > limit:
        full = full[:limit].rsplit(" ", 1)[0].rstrip(",.;:-—") + "…"
    return full

def build_event_page(tpl, ev, d, upcoming):
    url = SITE + ev_path(ev)
    css = re.search(r"<style>(.*?)</style>", tpl, re.S).group(1)
    fonts = "".join(re.findall(r'<link[^>]*fonts\.googleapis[^>]*>', tpl))
    header = re.search(r"<header>.*?</header>", tpl, re.S).group(0)
    footer = re.search(r"<footer>.*?</footer>", tpl, re.S).group(0).replace('href="./', 'href="../../')
    footer = re.sub(r'\s*·\s*<a href="#" onclick="downloadRSS\(\);return false;">.*?</a>', "", footer, flags=re.S)
    title = f"{ev['title']} · {d.day} {MESES[d.month - 1]} {d.year} | Agenda de Tetuán"
    desc = share_desc(ev, d, 160)          # <meta name="description"> (Google)
    og_desc = share_desc(ev, d, 240)       # vista previa al compartir (WhatsApp, Telegram, X…)
    img = ev.get("image_url") or SITE + "og-agenda-tetuan.jpg"
    tg = telegram_url(ev)
    body = [f'<nav class="crumb" aria-label="Migas de pan"><a href="../../">Agenda de Tetuán</a> › Actividad</nav>',
            f'<article><h1>{esc(ev["title"])}</h1>',
            f'<div class="meta-item"><span class="meta-icon">📅</span><time datetime="{d.isoformat() if has_time(d) else d.date().isoformat()}">{esc(fecha_larga(d))}</time></div>']
    e = parse_dt(ev.get("end_datetime"))
    if e and e > d and has_time(e):
        body.append(f'<div class="meta-item"><span class="meta-icon">⏱️</span>Hasta las {e:%H:%M} h' + ("" if e.date() == d.date() else f" del {e.day} de {MESES_L[e.month - 1].lower()}") + "</div>")
    if ev.get("location"):
        body.append(f'<div class="meta-item"><span class="meta-icon">📍</span>{esc(ev["location"])}</div>')
    if ev.get("description"):
        body.append(f'<h2>Descripción</h2><div class="ev-desc">{linkify(ev["description"])}</div>')
    if ev.get("image_url"):
        body.append(f'<img class="cartel" src="{esc(ev["image_url"])}" alt="Cartel: {esc(ev["title"])}" loading="lazy" />')
    links = ['<a href="../../">← Ver toda la agenda</a>']
    if tg:
        links.append(f'<a class="sec" href="{tg}" target="_blank" rel="noopener">Ver publicación original en Telegram</a>')
    body.append('<div class="ev-links">' + "".join(links) + "</div></article>")
    otros = [(od, oe) for od, oe in upcoming if oe is not ev][:4]
    if otros:
        body.append('<section><h2>Más actividades en Tetuán</h2><ul class="mas">' + "".join(
            f'<li><a href="../../{ev_path(oe)}">{esc(oe["title"])}</a> <span>· {od.day} {MESES[od.month - 1]}</span></li>' for od, oe in otros) + "</ul></section>")
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(desc)}" />
  <link rel="canonical" href="{url}" />
  <meta name="robots" content="index, follow, max-image-preview:large" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="Agenda de Tetuán" />
  <meta property="og:locale" content="es_ES" />
  <meta property="og:title" content="{esc(ev['title'])}" />
  <meta property="og:description" content="{esc(og_desc)}" />
  <meta property="og:url" content="{url}" />
  <meta property="og:image" content="{esc(img)}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:image" content="{esc(img)}" />
  <meta name="theme-color" content="#003DA5" />
  <link rel="manifest" href="../../manifest.json" />
  <link rel="icon" type="image/png" sizes="32x32" href="../../favicon-32.png?v=2" />
  <link rel="icon" type="image/png" sizes="48x48" href="../../favicon-48.png?v=2" />
  <link rel="apple-touch-icon" sizes="180x180" href="../../apple-touch-icon.png?v=2" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  {fonts}
  {event_jsonld(ev, d, url)}
  <style>{css}{EXTRA_CSS}</style>
  <script src="../../cookies.js" defer></script>
</head>
<body>
{header}
<main class="ev-page">
{chr(10).join(body)}
</main>
{footer}
</body>
</html>
"""

def build_sitemap(upcoming, lastmod):
    urls = [(SITE, lastmod), (SITE + "faq.html", None), (SITE + "difunde.html", None)] + [(SITE + ev_path(ev), None) for d, ev in upcoming]
    rows = "".join(f"  <url><loc>{esc(u)}</loc>" + (f"<lastmod>{lm}</lastmod>" if lm else "") + "</url>\n" for u, lm in urls)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + rows + "</urlset>\n"


def main():
    now = datetime.fromisoformat(os.environ["BUILD_NOW"]).replace(tzinfo=TZ) if os.environ.get("BUILD_NOW") else datetime.now(TZ)
    upcoming, skipped = load_upcoming(now)
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(".", OUT, ignore=lambda d, names: [n for n in names if d == "." and n in SKIP])
    tpl = open("index.html", encoding="utf-8").read()
    open(f"{OUT}/index.html", "w", encoding="utf-8").write(build_home(tpl, upcoming))
    seen = set()
    for d, ev in upcoming:
        p = ev_path(ev)
        if p in seen:                       # nunca dos páginas con la misma URL
            continue
        seen.add(p)
        os.makedirs(f"{OUT}/{p}", exist_ok=True)
        open(f"{OUT}/{p}index.html", "w", encoding="utf-8").write(build_event_page(tpl, ev, d, upcoming))
    open(f"{OUT}/sitemap.xml", "w", encoding="utf-8").write(build_sitemap(upcoming, os.environ.get("LASTMOD_HOME") or None))
    open(f"{OUT}/robots.txt", "w", encoding="utf-8").write(f"User-agent: *\nAllow: /\n\nSitemap: {SITE}sitemap.xml\n")
    open(f"{OUT}/.nojekyll", "w").close()
    print(f"OK: {len(upcoming)} eventos próximos, {len(seen)} páginas de evento; omitidos por fecha inválida: {skipped or 'ninguno'}")


if __name__ == "__main__":
    sys.exit(main())
