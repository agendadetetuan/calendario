#!/usr/bin/env python3
"""
Bot Agenda Tetuán — usa OpenRouter (gratis) para leer texto e imágenes
"""

import os
import re
import json
import hmac
import base64
import hashlib
import logging
import threading
import requests as http_requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone
from io import BytesIO

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes
from github import Github, GithubException

load_dotenv()
logging.basicConfig(format='%(asctime)s [%(levelname)s] %(message)s', level=logging.INFO)
log = logging.getLogger(__name__)
# httpx registra cada peticion con su URL completa, y la URL de Telegram contiene el token del bot:
# se silencia para que el token no aparezca nunca en los logs de Render.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ─── CONFIG ───────────────────────────────────────────────────────────────────
log.info("Cargando configuracion...")

TELEGRAM_TOKEN    = os.environ.get("TELEGRAM_TOKEN", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
GITHUB_TOKEN      = os.environ.get("GITHUB_TOKEN", "")
GITHUB_REPO       = os.environ.get("GITHUB_REPO", "")
CHANNEL_USERNAME  = os.environ.get("CHANNEL_USERNAME", "@agendatetuan")
EVENTS_JSON_PATH  = "events.json"
LOCATIONS_JSON_PATH = "locations.json"
REVIEW_CHAT_ID    = os.environ.get("REVIEW_CHAT_ID")

log.info(f"  TELEGRAM_TOKEN:      {'OK' if TELEGRAM_TOKEN else 'FALTA'}")
log.info(f"  OPENROUTER_API_KEY:  {'OK' if OPENROUTER_API_KEY else 'FALTA'}")
log.info(f"  GITHUB_TOKEN:        {'OK' if GITHUB_TOKEN else 'FALTA'}")
log.info(f"  GITHUB_REPO:         {GITHUB_REPO if GITHUB_REPO else 'FALTA'}")

if not TELEGRAM_TOKEN:
    log.error("TELEGRAM_TOKEN no encontrado.")
    import sys; sys.exit(1)

# ─── GITHUB ───────────────────────────────────────────────────────────────────
log.info("Conectando con GitHub...")
try:
    gh   = Github(GITHUB_TOKEN)
    repo = gh.get_repo(GITHUB_REPO)
    log.info(f"  GitHub repo OK: {GITHUB_REPO}")
except Exception as e:
    log.error(f"  GitHub error: {e}")
    import sys; sys.exit(1)

# ─── PROMPT ───────────────────────────────────────────────────────────────────
TODAY = datetime.now().strftime("%Y-%m-%d")
PROMPT = f"""Eres un asistente que extrae informacion de eventos culturales y vecinales del
barrio de Tetuan (Madrid) a partir de mensajes de Telegram (texto o carteles).

Devuelve SOLO un array JSON valido y completo (sin texto adicional ni bloques de codigo).
Normalmente tendra un elemento, pero puede tener varios (ver reglas).

Cada elemento:
{{
  "es_evento": true o false,
  "title": "Titulo del evento",
  "datetime": "YYYY-MM-DDTHH:MM:SS",
  "end_datetime": "YYYY-MM-DDTHH:MM:SS o null",
  "location": "Lugar o null",
  "description": "Descripcion completa"
}}

Reglas generales:
- Si NO hay ningun evento concreto, devuelve [{{"es_evento": false}}].
- datetime obligatorio si es_evento es true. Sin hora usa 00:00:00.
- El anno actual es 2026. Hoy es {TODAY}.
- Calcula fechas relativas como "este viernes" o "manana" respecto a hoy.
- NO inventes informacion. Usa solo lo que aparece en el texto o imagen.
- Copia titulos y descripciones tal como aparecen, sin reescribirlos.
- MUY IMPORTANTE: el JSON debe estar COMPLETO y bien cerrado. No lo cortes.

Horarios recurrentes (sin fecha concreta):
- Si el cartel muestra un horario semanal (ej: "Miercoles 18-19h, Sabado 12-14h"),
  crea UN evento por cada ocurrencia, con las 2 proximas fechas de cada dia de la semana.
- El titulo de cada evento debe incluir el nombre de la actividad.

Ubicaciones especiales:
- Si es una emisora de radio, pon el nombre en location y frecuencia/web en description.
- Si es una URL, ponla en location tal cual.
- Si el evento es online o virtual, pon "Online" en location.
- Si no hay direccion fisica, pon el nombre del espacio o medio, no null.

Formato de direcciones fisicas (MUY IMPORTANTE):
- Si location es una direccion fisica real (calle, plaza, centro cultural, biblioteca, etc.),
  el texto DEBE terminar en ", Madrid" para que se pueda localizar bien en mapas.
- Si el cartel menciona explicitamente un barrio o distrito (Tetuan, Bellas Vistas,
  Berruguete, Dehesa de la Villa, etc.), inclúyelo: "Nombre del lugar, Calle X, Barrio, Madrid".
- Si el cartel NO menciona ningun barrio, no lo inventes ni lo asumas: usa solo
  "Nombre del lugar, Calle X, Madrid".
- Ejemplos correctos:
  "Biblioteca Manuel Vazquez Montalban, Calle Francos Rodriguez 67, Tetuan, Madrid"
  "Centro Cultural Eduardo Urculo, Plaza Donoso 5, Madrid"
  "Espacio Lorenzana, Calle Lorenzana 2, Madrid"
- NUNCA añadas ", Madrid" si location es una URL, "Online", o el nombre de una emisora de radio.

Responde UNICAMENTE con el array JSON completo."""


# ─── LLAMADA A OPENROUTER ─────────────────────────────────────────────────────
import time as _time

FREE_MODELS = ["openrouter/free"]

def call_openrouter(messages: list) -> tuple[str | None, str | None]:
    """Devuelve (resultado, motivo_error)."""
    last_error = None
    for model in FREE_MODELS:
        for attempt in range(2):
            try:
                log.info(f"  Probando modelo: {model}")
                resp = http_requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://agendadetetuan.github.io",
                        "X-Title": "Agenda Tetuan Bot"
                    },
                    json={"model": model, "messages": messages, "max_tokens": 2000},
                    timeout=60
                )
                if resp.status_code == 429:
                    wait = int(resp.headers.get("Retry-After", 10))
                    log.warning(f"  429 en {model}, esperando {wait}s...")
                    last_error = "limite_openrouter"
                    _time.sleep(wait)
                    continue
                resp.raise_for_status()
                result = resp.json()["choices"][0]["message"]["content"]
                if result:
                    log.info(f"  Modelo OK: {model}")
                    return result.strip(), None
                break
            except Exception as e:
                log.warning(f"  Modelo {model} intento {attempt+1} fallo: {e}")
                if "429" in str(e): last_error = "limite_openrouter"
                elif "401" in str(e): last_error = "clave_invalida"
                else: last_error = "error_modelo"
                if attempt == 0: _time.sleep(3)
    log.error("Todos los modelos fallaron")
    return None, last_error or "error_desconocido"

# ─── EXTRAER EVENTO ───────────────────────────────────────────────────────────
def repair_truncated_json(raw: str) -> str:
    """Intenta reparar un JSON truncado cerrando arrays y objetos abiertos."""
    raw = raw.strip()
    # Contar llaves y corchetes abiertos
    depth_brace = 0
    depth_bracket = 0
    in_string = False
    escape_next = False
    for ch in raw:
        if escape_next:
            escape_next = False
            continue
        if ch == '\\' and in_string:
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == '{': depth_brace += 1
        elif ch == '}': depth_brace -= 1
        elif ch == '[': depth_bracket += 1
        elif ch == ']': depth_bracket -= 1

    # Cerrar lo que falta
    if depth_brace > 0:
        # Estamos dentro de un objeto, cerrarlo
        raw = raw.rstrip(',').rstrip()
        raw += '}}' * depth_brace
    if depth_bracket > 0:
        raw += ']' * depth_bracket
    return raw

def extract_events(raw: str) -> list[dict]:
    """Parsea la respuesta JSON del modelo y devuelve lista de eventos válidos."""
    if not raw:
        return []
    non_json_signals = ["user safety", "safe", "i cannot", "no puedo", "lo siento", "sorry"]
    if len(raw) < 100 and any(s in raw.lower() for s in non_json_signals):
        log.warning(f"  Modelo rechazo: {raw[:80]}")
        return []
    try:
        clean = raw.replace("```json", "").replace("```", "").strip()
        if not clean.startswith(("[", "{")):
            idx = clean.find("[")
            if idx == -1: idx = clean.find("{")
            if idx > 0: clean = clean[idx:]
        data = json.loads(clean)
        items = data if isinstance(data, list) else [data]
        result = [e for e in items if isinstance(e, dict) and e.get("es_evento")]
        log.info(f"  JSON OK: {len(items)} items, {len(result)} eventos")
        return result
    except Exception as e1:
        # Intentar reparar JSON truncado
        try:
            repaired = repair_truncated_json(clean)
            data = json.loads(repaired)
            items = data if isinstance(data, list) else [data]
            result = [e for e in items if isinstance(e, dict) and e.get("es_evento")]
            if result:
                log.info(f"  JSON reparado: {len(result)} eventos")
                return result
        except Exception as e2:
            pass
        log.error(f"Error parseando JSON: {e1} | raw: {raw[:300]}")
        return []

def extract_event_fallback(text: str) -> list[dict]:
    """Extractor sin IA usando regex."""
    import re
    MESES_ES = {"enero":1,"febrero":2,"marzo":3,"abril":4,"mayo":5,"junio":6,
                "julio":7,"agosto":8,"septiembre":9,"octubre":10,"noviembre":11,"diciembre":12}
    fecha = hora = location = None
    m = re.search(r"(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"(\d{1,2})\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)", text, re.IGNORECASE)
    if m:
        dia = int(m.group(1))
        mes = MESES_ES[m.group(2).lower()]
        fecha = f"{datetime.now().year}-{mes:02d}-{dia:02d}"
    m = re.search(r"(?:a las\s+)?(\d{1,2})[:h\.](\d{2})?(?:\s*h(?:oras?)?)?", text, re.IGNORECASE)
    if m:
        h = int(m.group(1))
        mi = int(m.group(2)) if m.group(2) else 0
        if 6 <= h <= 23:
            hora = f"{h:02d}:{mi:02d}:00"
    if not fecha:
        return []
    dt = f"{fecha}T{hora if hora else '00:00:00'}"
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    title = lines[0] if lines else "Evento sin titulo"
    m = re.search(r"[Cc]alle\s+[\w\s]+(?:,\s*\d+)?", text)
    if m:
        location = m.group(0).strip()
    if not location:
        m = re.search(r"(?:espacio|centro|biblioteca|sala|teatro|plaza)\s+[\w\s]+", text, re.IGNORECASE)
        if m:
            location = m.group(0).strip()
    log.info(f"  Fallback regex: titulo={title}, fecha={dt}, lugar={location}")
    return [{"es_evento": True, "title": title, "datetime": dt, "end_datetime": None,
             "location": location, "description": text}]

def extract_from_text(text: str) -> tuple[list[dict], str | None, str | None]:
    """Devuelve (eventos, error, raw_response_para_debug)"""
    try:
        raw, error = call_openrouter([
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": text}
        ])
        events = extract_events(raw) if raw else []
        if not events and not error:
            error = "json_invalido"
        if not events and error == "json_invalido":
            log.info(f"  JSON invalido, intentando regex...")
            events = extract_event_fallback(text)
            if events:
                log.info("  Fallback regex exitoso")
        elif not events and error:
            log.info(f"  IA fallo ({error}), intentando regex...")
            events = extract_event_fallback(text)
            if events:
                log.info("  Fallback regex exitoso")
        return events, error, raw
    except Exception as e:
        log.error(f"Error extrayendo texto: {e}")
        return [], "error_desconocido", None

def extract_from_image(image_bytes: bytes, caption: str = "") -> tuple[list[dict], str | None, str | None]:
    try:
        b64 = base64.standard_b64encode(image_bytes).decode("utf-8")
        text = PROMPT
        if caption:
            text += f"\n\nTexto que acompana la imagen: {caption}"
        text += "\n\nAnaliza el cartel y extrae el/los evento/s. JSON completo obligatorio."
        raw, error = call_openrouter([
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            ]}
        ])
        events = extract_events(raw) if raw else []
        if not events and not error:
            error = "json_invalido"
        return events, error, raw
    except Exception as e:
        log.error(f"Error extrayendo imagen: {e}")
        return [], "error_desconocido", None

# ─── GITHUB ───────────────────────────────────────────────────────────────────
def load_events() -> tuple[list, str]:
    try:
        f = repo.get_contents(EVENTS_JSON_PATH)
        return json.loads(f.decoded_content.decode("utf-8")), f.sha
    except GithubException:
        return [], ""

def save_events(events: list, sha: str) -> bool:
    content = json.dumps(events, ensure_ascii=False, indent=2)
    try:
        if sha:
            repo.update_file(EVENTS_JSON_PATH, "Evento actualizado", content, sha)
        else:
            repo.create_file(EVENTS_JSON_PATH, "Crear events.json", content)
        return True
    except GithubException as e:
        log.error(f"Error GitHub: {e}")
        return False

STATS_JSON_PATH = "stats.json"

def load_stats() -> tuple[dict, str]:
    try:
        f = repo.get_contents(STATS_JSON_PATH)
        return json.loads(f.decoded_content.decode("utf-8")), f.sha
    except GithubException:
        return {"total": 0, "by_year": {}}, ""

def save_stats(stats: dict, sha: str) -> bool:
    content = json.dumps(stats, ensure_ascii=False, indent=2)
    try:
        if sha:
            repo.update_file(STATS_JSON_PATH, "Actualizar estadisticas", content, sha)
        else:
            repo.create_file(STATS_JSON_PATH, "Crear stats.json", content)
        return True
    except GithubException as e:
        log.error(f"Error guardando stats: {e}")
        return False

def load_locations() -> tuple[list, str]:
    try:
        f = repo.get_contents(LOCATIONS_JSON_PATH)
        return json.loads(f.decoded_content.decode("utf-8")), f.sha
    except GithubException:
        return [], ""

def save_locations(locations: list, sha: str) -> bool:
    content = json.dumps(locations, ensure_ascii=False, indent=2)
    try:
        if sha:
            repo.update_file(LOCATIONS_JSON_PATH, "Actualizar ubicaciones", content, sha)
        else:
            repo.create_file(LOCATIONS_JSON_PATH, "Crear locations.json", content)
        return True
    except GithubException as e:
        log.error(f"Error guardando locations: {e}")
        return False

def increment_stats(event_datetime: str):
    """Incrementa el contador historico de eventos. Se llama SOLO al crear un evento nuevo,
    nunca al borrar, para que el total no baje con la limpieza nocturna."""
    try:
        stats, sha = load_stats()
        year = event_datetime[:4] if event_datetime else str(datetime.now().year)
        stats["total"] = stats.get("total", 0) + 1
        by_year = stats.get("by_year", {})
        by_year[year] = by_year.get(year, 0) + 1
        stats["by_year"] = by_year
        save_stats(stats, sha)
    except Exception as e:
        log.error(f"Error incrementando stats: {e}")

def upload_image_to_github(image_bytes: bytes, filename: str) -> str | None:
    try:
        path = f"images/{filename}"
        try:
            existing = repo.get_contents(path)
            repo.update_file(path, "Actualizar imagen", image_bytes, existing.sha)
        except GithubException:
            repo.create_file(path, "Subir imagen", image_bytes)
        raw_url = f"https://agendadetetuan.github.io/calendario/{path}"
        log.info(f"  Imagen subida: {raw_url}")
        return raw_url
    except Exception as e:
        log.error(f"  Error subiendo imagen: {e}")
        return None

def cleanup_past_events():
    try:
        events, sha = load_events()
        now = datetime.now(timezone.utc)
        to_keep = []
        changed = False
        for ev in events:
            dt_str = ev.get("end_datetime") or ev.get("datetime", "")
            is_past = False
            if dt_str:
                try:
                    dt = datetime.fromisoformat(dt_str)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt < now:
                        is_past = True
                except Exception:
                    pass
            if is_past:
                changed = True
                log.info(f"  Borrando evento pasado: {ev.get('title')}")
                if ev.get("image_url"):
                    try:
                        filename = ev["image_url"].split("/images/")[-1]
                        f = repo.get_contents(f"images/{filename}")
                        repo.delete_file(f"images/{filename}", "Borrar imagen pasada", f.sha)
                    except GithubException:
                        pass
            else:
                to_keep.append(ev)
        if changed:
            save_events(to_keep, sha)
            log.info(f"Limpieza: {len(events)-len(to_keep)} borrados, {len(to_keep)} conservados")
    except Exception as e:
        log.error(f"Error en limpieza: {e}")

def image_hash(image_bytes: bytes) -> str:
    return hashlib.md5(image_bytes).hexdigest()

def is_duplicate_event(event_data: dict, events: list, img_hash: str = None) -> bool:
    title = event_data.get("title", "").lower().strip()
    dt    = event_data.get("datetime", "")[:10]
    for ev in events:
        if img_hash and ev.get("image_hash") == img_hash:
            log.info("  Duplicado por hash de imagen")
            return True
        ev_title = ev.get("title", "").lower().strip()
        ev_dt    = ev.get("datetime", "")[:10]
        if dt and ev_dt == dt and (title == ev_title or (len(title) > 10 and title in ev_title) or (len(ev_title) > 10 and ev_title in title)):
            log.info("  Duplicado por titulo+fecha")
            return True
    return False

def normalize_location(location: str | None) -> str | None:
    """Añade ', Madrid' a direcciones físicas reales, evitando URLs, online y radios."""
    if not location:
        return location
    loc = location.strip()
    loc_lower = loc.lower()

    # No tocar: URLs, online, emisoras de radio
    if loc_lower.startswith(("http://", "https://", "www.")):
        return loc
    if "online" in loc_lower or "virtual" in loc_lower:
        return loc
    if any(kw in loc_lower for kw in ["radio", "fm", "podcast", "emisora", " mhz", "khz"]):
        return loc

    # Ya termina en Madrid (con o sin España) -> no duplicar
    if loc_lower.endswith("madrid") or ", madrid" in loc_lower or "madrid, espa" in loc_lower:
        return loc

    return f"{loc}, Madrid"

def add_event(event_data: dict, source_id: str, image_bytes: bytes = None) -> bool:
    events, sha = load_events()
    if any(e.get("source_id") == source_id for e in events):
        log.info(f"Duplicado source_id: {source_id}")
        return False
    img_h = image_hash(image_bytes) if image_bytes else None
    if is_duplicate_event(event_data, events, img_h):
        return False
    event_id = hashlib.md5(f"{source_id}{event_data.get('datetime','')}".encode()).hexdigest()[:10]
    image_url = upload_image_to_github(image_bytes, f"{event_id}.jpg") if image_bytes else None
    events.append({
        "id":           event_id,
        "title":        event_data.get("title", "Sin titulo"),
        "datetime":     event_data.get("datetime", ""),
        "end_datetime": event_data.get("end_datetime"),
        "location":     normalize_location(event_data.get("location")),
        "description":  event_data.get("description", ""),
        "image_url":    image_url,
        "image_hash":   img_h,
        "source_id":    source_id,
        "created_at":   datetime.now(timezone.utc).isoformat(),
    })
    events.sort(key=lambda e: e.get("datetime", ""))
    ok = save_events(events, sha)
    if ok:
        increment_stats(event_data.get("datetime", ""))
    return ok

# ─── UTILIDADES ───────────────────────────────────────────────────────────────
async def notify_admin(context, event_data: dict, ok: bool):
    if not REVIEW_CHAT_ID:
        return
    title = event_data.get('title', '')
    loc   = event_data.get('location') or 'Sin ubicacion'
    dt    = event_data.get('datetime', '')
    if ok:
        text = f"Evento anadido\n\n{title}\nFecha: {dt}\nLugar: {loc}"
    else:
        text = f"No se pudo guardar\n\n{title}"
    try:
        await context.bot.send_message(chat_id=REVIEW_CHAT_ID, text=text)
    except Exception as e:
        log.error(f"Error enviando notificacion: {e}")

# ─── HANDLERS ─────────────────────────────────────────────────────────────────
def build_ignore_reason(error: str | None) -> str:
    if error == "limite_openrouter":
        return "Peticiones a OpenRouter agotadas. Intentalo en unos minutos."
    if error == "clave_invalida":
        return "Clave de OpenRouter invalida."
    if error == "error_modelo":
        return "El modelo de IA no respondio correctamente."
    return "No detecte un evento concreto"

async def send_ignore_msg(context, reason: str, extra: str = ""):
    if not REVIEW_CHAT_ID:
        return
    try:
        text = f"INFO: {reason}{extra}\n\nPuedes anadirlo manualmente desde el panel admin."
        await context.bot.send_message(chat_id=REVIEW_CHAT_ID, text=text)
    except Exception as e:
        log.error(f"Error enviando msg ignorado: {e}")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.channel_post or update.message
    if not msg or not msg.text:
        return
    log.info(f"Texto recibido (id={msg.message_id})")
    events, error, raw = extract_from_text(msg.text)
    if not events:
        reason = build_ignore_reason(error)
        log.info(f"   Ignorado: {reason}")
        debug_info = f"\n\nRespuesta IA: {raw[:300]}" if raw else ""
        await send_ignore_msg(context, reason, debug_info)
        return
    for i, event_data in enumerate(events):
        log.info(f"   Evento {i+1}/{len(events)}: {event_data.get('title')}")
        ok = add_event(event_data, source_id=f"{msg.message_id}_{i}")
        await notify_admin(context, event_data, ok)

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.channel_post or update.message
    if not msg or not msg.photo:
        return
    log.info(f"Foto recibida (id={msg.message_id})")
    photo   = msg.photo[-1]
    tg_file = await context.bot.get_file(photo.file_id)
    buf     = BytesIO()
    await tg_file.download_to_memory(buf)
    image_bytes = buf.getvalue()
    caption = msg.caption or ""

    events, error, raw = extract_from_image(image_bytes, caption)

    if not events and len(caption) > 30:
        log.info("   Imagen no procesada, intentando con pie de foto...")
        events, error, raw = extract_from_text(caption)
        if events:
            log.info("   Evento extraido del pie de foto")

    if not events:
        reason = build_ignore_reason(error)
        log.info(f"   Ignorado: {reason}")
        extra = f"\nPie de foto: {caption[:100]}" if caption else ""
        debug_info = f"\n\nRespuesta IA: {raw[:300]}" if raw else ""
        await send_ignore_msg(context, reason, extra + debug_info)
        return

    for i, event_data in enumerate(events):
        log.info(f"   Evento {i+1}/{len(events)} en imagen: {event_data.get('title')}")
        img = image_bytes if i == 0 else None
        ok = add_event(event_data, source_id=f"img_{msg.message_id}_{i}", image_bytes=img)
        await notify_admin(context, event_data, ok)

# ─── SEGURIDAD DEL PANEL DE ADMINISTRACION ────────────────────────────────────
# La contrasena vive SOLO en Render (variable ADMIN_PASSWORD); la web nunca lleva ninguna clave en su
# codigo. La web envia la contrasena a /login y el bot devuelve una sesion firmada que caduca.
ADMIN_PASSWORD  = os.environ.get("ADMIN_PASSWORD", "")
SESSION_HOURS   = 8
MAX_BODY_BYTES  = 15 * 1024 * 1024
ALLOWED_ORIGINS = {o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "https://agendadetetuan.github.io").split(",") if o.strip()}
IMAGE_EXTS      = {"jpg", "jpeg", "png", "webp", "gif"}
if not ADMIN_PASSWORD:
    log.warning("ADMIN_PASSWORD no esta definida: el panel de administracion queda DESACTIVADO")
_SESSION_KEY = hashlib.sha256(("agenda-tetuan-session|" + ADMIN_PASSWORD).encode()).digest()

def make_session_token() -> str:
    exp = str(int(_time.time()) + SESSION_HOURS * 3600)
    return exp + "." + hmac.new(_SESSION_KEY, exp.encode(), hashlib.sha256).hexdigest()

def valid_session_token(token: str) -> bool:
    if not ADMIN_PASSWORD or not token:
        return False
    try:
        exp, sig = token.split(".", 1)
        good = hmac.new(_SESSION_KEY, exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, good) and int(exp) > _time.time()
    except Exception:
        return False

# Limite GLOBAL de intentos fallidos (vale aunque el atacante cambie de IP)
LOGIN_MAX_FAILS, LOGIN_WINDOW = 8, 600
_login_fails: list = []
def login_blocked() -> bool:
    now = _time.time()
    _login_fails[:] = [t for t in _login_fails if now - t < LOGIN_WINDOW]
    return len(_login_fails) >= LOGIN_MAX_FAILS

def safe_image_name(name) -> str:
    """Solo letras, numeros, . _ - ; sin rutas (../) y con extension de imagen."""
    base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(str(name or "")))[:80].strip("._") or "manual"
    stem, dot, ext = base.rpartition(".")
    if dot and ext.lower() in IMAGE_EXTS:
        return base
    return (stem if dot else base) + ".jpg"

# ─── SERVIDOR WEB CON API ─────────────────────────────────────────────────────
class APIHandler(BaseHTTPRequestHandler):
    def _cors(self):
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status); self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(data)

    def do_OPTIONS(self):
        self.send_response(200); self._cors(); self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0].strip("/")     # la web llama a /locations?t=... (anti-cache)
        if path == "locations":
            locations, _ = load_locations()
            self.send_response(200); self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(locations, ensure_ascii=False).encode())
        else:
            self.send_response(200); self._cors(); self.end_headers()
            self.wfile.write(b"Bot Agenda Tetuan OK")

    def _login(self, body):
        if not ADMIN_PASSWORD:
            return self._json(503, {"ok": False, "error": "Panel desactivado"})
        if login_blocked():
            return self._json(429, {"ok": False, "error": "Demasiados intentos"})
        pwd = str(body.get("password", ""))
        if hmac.compare_digest(pwd.encode(), ADMIN_PASSWORD.encode()):
            _login_fails.clear()
            log.info("Admin inicio sesion")
            return self._json(200, {"ok": True, "token": make_session_token(), "hours": SESSION_HOURS})
        _login_fails.append(_time.time())
        log.warning("Intento de login fallido")
        return self._json(401, {"ok": False, "error": "Contrasena incorrecta"})

    def do_POST(self):
        action = self.path.split("?")[0].strip("/")
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            return self._json(400, {"error": "Bad request"})

        # La autenticacion se comprueba ANTES de leer el cuerpo
        if action == "login":
            if length > 4096:
                return self._json(413, {"error": "Payload too large"})
        else:
            auth = self.headers.get("Authorization", "")
            if not valid_session_token(auth[7:] if auth.startswith("Bearer ") else ""):
                return self._json(401, {"error": "Unauthorized"})
            if length > MAX_BODY_BYTES:
                return self._json(413, {"error": "Payload too large"})

        try:
            body = json.loads(self.rfile.read(length)) if length else {}
            if not isinstance(body, dict):
                raise ValueError("body")
        except Exception:
            return self._json(400, {"error": "Invalid JSON"})

        if action == "login":
            return self._login(body)

        try:
            if action == "delete":
                event_id = str(body.get("id", ""))
                events, sha = load_events()
                events = [e for e in events if e.get("id") != event_id]
                ok = save_events(events, sha)
                log.info(f"Admin borro evento {event_id}")
                return self._json(200, {"ok": ok})
            if action == "save":
                events = body.get("events")
                if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
                    return self._json(400, {"error": "events invalido"})
                old_events, sha = load_events()
                old_ids = {e.get("id") for e in old_events}
                new_ones = [e for e in events if e.get("id") not in old_ids]
                ok = save_events(events, sha)
                if ok:
                    for ne in new_ones:
                        increment_stats(ne.get("datetime", ""))
                log.info(f"Admin guardo {len(events)} eventos ({len(new_ones)} nuevos)")
                return self._json(200, {"ok": ok})
            if action == "locations/save":
                locations = body.get("locations")
                if not isinstance(locations, list) or not all(isinstance(x, str) for x in locations):
                    return self._json(400, {"error": "locations invalido"})
                locations = sorted(set(loc.strip() for loc in locations if loc.strip()))
                old_locs, sha_locs = load_locations()
                ok = save_locations(locations, sha_locs)
                log.info(f"Admin guardo {len(locations)} ubicaciones")
                return self._json(200, {"ok": ok})
            if action == "upload-image":
                try:
                    img_bytes = base64.b64decode(str(body.get("image_b64", "")), validate=True)
                except Exception:
                    return self._json(400, {"error": "imagen invalida"})
                if not img_bytes:
                    return self._json(400, {"error": "imagen vacia"})
                filename = safe_image_name(body.get("filename", "manual.jpg"))
                url = upload_image_to_github(img_bytes, filename)
                log.info(f"Admin subio imagen: {filename}")
                return self._json(200, {"ok": bool(url), "url": url})
            return self._json(404, {"error": "unknown action"})
        except Exception as e:
            log.error(f"API error: {e}")
            return self._json(500, {"error": "Error interno"})

    def log_message(self, format, *args):
        pass

def start_web_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), APIHandler)
    log.info(f"Servidor web + API en puerto {port}")
    server.serve_forever()

# ─── ARRANQUE ─────────────────────────────────────────────────────────────────
async def daily_cleanup(context):
    log.info("Limpieza diaria...")
    cleanup_past_events()

def main():
    import time as time_module
    from datetime import time as dtime

    t = threading.Thread(target=start_web_server, daemon=True)
    t.start()
    time_module.sleep(2)

    log.info("Bot Agenda Tetuan arrancando...")
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))

    if app.job_queue:
        app.job_queue.run_daily(daily_cleanup, time=dtime(3, 0))
        log.info("Limpieza diaria a las 3:00 AM")

    log.info(f"Escuchando mensajes de {CHANNEL_USERNAME}")
    app.run_polling(allowed_updates=["channel_post", "message"])

if __name__ == "__main__":
    main()
