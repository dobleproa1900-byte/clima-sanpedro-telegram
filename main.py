import os
import sys
from datetime import datetime
from html import escape

import requests

# San Pedro, Buenos Aires
SAN_PEDRO_COORDS = "-33.6744,-59.6631"

# False: siempre manda el reporte. True: solo si hay alerta de lluvia o viento.
MODO_SOLO_ALERTAS = False

UMBRAL_LLUVIA_PCT = 70
UMBRAL_VIENTO_KPH = 45
UMBRAL_PRECIP_DIA_MM = 10.0
UMBRAL_PRECIP_HORA_MM = 5.0

# El workflow inyecta TELEGRAM_BOT_TOKEN (secret existente) y también TELEGRAM_TOKEN.
WEATHER_API_KEY = os.environ.get("WEATHER_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID_GERARDO = os.environ.get("TELEGRAM_CHAT_ID_GERARDO")
CHAT_ID_VALERIA = os.environ.get("TELEGRAM_CHAT_ID_VALERIA")

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]
WIND_DIRECTIONS = {
    "N": "Norte", "S": "Sur", "E": "Este", "W": "Oeste",
    "NE": "Noreste", "NW": "Noroeste", "SE": "Sureste", "SW": "Suroeste",
    "ENE": "Este-Noreste", "ESE": "Este-Sureste",
    "NNE": "Norte-Noreste", "NNW": "Norte-Noroeste",
    "SSE": "Sur-Sureste", "SSW": "Sur-Suroeste",
    "WNW": "Oeste-Noroeste", "WSW": "Oeste-Suroeste",
}


def validar_entorno():
    faltan = []
    if not WEATHER_API_KEY:
        faltan.append("WEATHER_API_KEY")
    if not TELEGRAM_TOKEN:
        faltan.append("TELEGRAM_TOKEN o TELEGRAM_BOT_TOKEN")
    if not CHAT_ID_GERARDO and not CHAT_ID_VALERIA:
        faltan.append("TELEGRAM_CHAT_ID_GERARDO o TELEGRAM_CHAT_ID_VALERIA")
    if faltan:
        print("Error: faltan variables de entorno: " + ", ".join(faltan))
        sys.exit(1)


def clasificar_uv(uv):
    if uv <= 2:
        return "Bajo"
    if uv <= 5:
        return "Moderado"
    if uv <= 7:
        return "Alto"
    if uv <= 10:
        return "Muy alto"
    return "Extremo"


def formato_hora_24(hora_str):
    try:
        return datetime.strptime(hora_str, "%I:%M %p").strftime("%H:%M hs")
    except (TypeError, ValueError):
        return hora_str or "—"


def _numero(valor, default=0.0):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return default


def consultar_weatherapi():
    url = "https://api.weatherapi.com/v1/forecast.json"
    params = {
        "key": WEATHER_API_KEY,
        "q": SAN_PEDRO_COORDS,
        "days": 1,
        "lang": "es",
        "aqi": "no",
        "alerts": "no",
    }
    try:
        respuesta = requests.get(url, params=params, timeout=20)
        respuesta.raise_for_status()
        datos = respuesta.json()
    except requests.RequestException as error:
        print(f"Error al consultar WeatherAPI: {error}")
        raise
    except ValueError as error:
        print(f"Error: WeatherAPI no devolvió JSON válido: {error}")
        raise

    if datos.get("error"):
        mensaje = datos["error"].get("message", datos["error"])
        print(f"Error de WeatherAPI: {mensaje}")
        raise RuntimeError(mensaje)
    return datos


def horas_restantes(horas, hora_local):
    if not horas:
        return []
    if not hora_local:
        return list(horas)
    corte = hora_local[:13]
    return [hora for hora in horas if str(hora.get("time", ""))[:13] >= corte]


def evaluar_alertas(datos):
    pronostico = datos["forecast"]["forecastday"][0]
    dia = pronostico.get("day", {})
    actual = datos.get("current", {})
    hora_local = datos.get("location", {}).get("localtime", "")
    horas = horas_restantes(pronostico.get("hour") or [], hora_local)

    prob_dia = int(_numero(dia.get("daily_chance_of_rain")))
    prob_hora = max((int(_numero(hora.get("chance_of_rain"))) for hora in horas), default=0)
    precip_dia = _numero(dia.get("totalprecip_mm"))
    precip_hora = max((_numero(hora.get("precip_mm")) for hora in horas), default=0.0)
    viento_dia = _numero(dia.get("maxwind_kph"))
    rafaga_max = max(
        [_numero(hora.get("gust_kph")) for hora in horas] + [_numero(actual.get("gust_kph"))],
        default=0.0,
    )
    viento_max = max(viento_dia, rafaga_max)

    lluvia = (
        prob_dia >= UMBRAL_LLUVIA_PCT
        or prob_hora >= UMBRAL_LLUVIA_PCT
        or precip_dia >= UMBRAL_PRECIP_DIA_MM
        or precip_hora >= UMBRAL_PRECIP_HORA_MM
    )
    viento = viento_max >= UMBRAL_VIENTO_KPH
    return {
        "lluvia": lluvia,
        "viento": viento,
        "hay_alerta": lluvia or viento,
        "prob_lluvia": max(prob_dia, prob_hora),
        "precip_mm": round(max(precip_dia, precip_hora), 1),
        "prob_dia": prob_dia,
        "viento_dia": round(viento_dia, 1),
        "rafaga_max": round(rafaga_max, 1),
    }


def recomendacion(alertas, actual, dia):
    textos = []
    if alertas["lluvia"]:
        textos.append(
            "Puede llover fuerte: no dejes cosas al aire libre y revisá los desagües."
        )
    if alertas["viento"]:
        textos.append(
            "Hay viento fuerte: asegurá macetas, lonas y todo lo que esté suelto."
        )
    if textos:
        return " ".join(textos)

    temp_max = _numero(dia.get("maxtemp_c"), default=_numero(actual.get("temp_c")))
    temp_min = _numero(dia.get("mintemp_c"), default=temp_max)
    if temp_max >= 32:
        return "Va a estar caluroso: conviene agua, sombra y no dejar el auto al sol cerrado."
    if temp_min <= 5:
        return "La mínima es baja: salí abrigado a la mañana y a la noche."
    return "Sin medidas extra por ahora. Igual mirá el cielo si vas a estar mucho afuera."


def _temp_hora(horas, indice):
    if indice < len(horas):
        return horas[indice].get("temp_c")
    return None


def _fmt_temp(valor):
    if valor is None:
        return "—"
    return f"{_numero(valor):.1f}°C"


def armar_mensaje(datos, alertas):
    pronostico = datos["forecast"]["forecastday"][0]
    dia = pronostico.get("day", {})
    actual = datos.get("current", {})
    astro = pronostico.get("astro", {})
    horas = pronostico.get("hour") or []

    fecha_obj = datetime.strptime(pronostico["date"], "%Y-%m-%d")
    fecha = (
        f"{DIAS[fecha_obj.weekday()]} {fecha_obj.day} de "
        f"{MESES[fecha_obj.month - 1]} de {fecha_obj.year}"
    )
    condicion = escape(((actual.get("condition") or {}).get("text") or "sin dato").capitalize())
    viento_dir = WIND_DIRECTIONS.get(actual.get("wind_dir"), actual.get("wind_dir") or "—")
    uv_val = _numero(dia.get("uv", actual.get("uv", 0)))

    if alertas["hay_alerta"]:
        motivos = []
        if alertas["lluvia"]:
            motivos.append(
                f"🌧️ Lluvia: {alertas['prob_lluvia']}% de probabilidad"
                f" · hasta {alertas['precip_mm']} mm"
            )
        if alertas["viento"]:
            motivos.append(
                f"💨 Viento: ráfagas de hasta {alertas['rafaga_max']} km/h"
                f" (máximo del día {alertas['viento_dia']} km/h)"
            )
        aviso = "⚠️ <b>ALERTA METEOROLÓGICA EN SAN PEDRO</b>\n" + "\n".join(motivos)
    else:
        aviso = "✅ <b>REPORTE DIARIO · SAN PEDRO</b>\nSin alertas críticas para hoy."

    cuerpo = "\n".join(
        [
            "📍 <b>San Pedro, Buenos Aires</b>",
            f"📅 {escape(fecha)}",
            f"☁️ {condicion}",
            "",
            "🌡️ <b>Temperatura</b>",
            f"• Ahora: <b>{_fmt_temp(actual.get('temp_c'))}</b>"
            f" (sensación {_fmt_temp(actual.get('feelslike_c'))})",
            f"• Máx / Mín: <b>{_fmt_temp(dia.get('maxtemp_c'))}</b>"
            f" / <b>{_fmt_temp(dia.get('mintemp_c'))}</b>",
            "",
            "🌧️ <b>Precipitaciones</b>",
            f"• Probabilidad: <b>{alertas['prob_dia']}%</b>",
            f"• Acumulado previsto: <b>{_numero(dia.get('totalprecip_mm')):.1f} mm</b>",
            "",
            "💨 <b>Viento</b>",
            f"• Ahora: <b>{_numero(actual.get('wind_kph')):.1f} km/h</b>"
            f" ({escape(str(viento_dir))})",
            f"• Ráfagas: <b>{alertas['rafaga_max']:.1f} km/h</b>",
            f"• Máximo del día: <b>{alertas['viento_dia']:.1f} km/h</b>",
            "",
            f"💧 Humedad: <b>{actual.get('humidity', '—')}%</b>",
            f"☀️ Índice UV: <b>{uv_val:g}</b> ({escape(clasificar_uv(uv_val))})",
            f"⏲️ Presión: <b>{int(_numero(actual.get('pressure_mb')))} hPa</b>",
            "",
            "📊 <b>Pronóstico por tramos</b>",
            f"• Mañana: <b>{_fmt_temp(_temp_hora(horas, 9))}</b>",
            f"• Tarde: <b>{_fmt_temp(_temp_hora(horas, 15))}</b>",
            f"• Noche: <b>{_fmt_temp(_temp_hora(horas, 21))}</b>",
            "",
            f"🌅 Amanecer: <b>{escape(formato_hora_24(astro.get('sunrise')))}</b>"
            f" · 🌇 Atardecer: <b>{escape(formato_hora_24(astro.get('sunset')))}</b>",
            "",
            "──────────────",
            "💡 <b>Recomendación</b>",
            escape(recomendacion(alertas, actual, dia)),
        ]
    )
    return aviso + "\n\n" + cuerpo


def enviar_telegram(chat_id, texto, nombre):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": texto,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        respuesta = requests.post(url, json=payload, timeout=20)
        respuesta.raise_for_status()
        print(f"Telegram OK para {nombre}: {respuesta.status_code}")
    except requests.RequestException as error:
        detalle = ""
        if getattr(error, "response", None) is not None:
            detalle = " " + error.response.text[:300]
        print(f"Error al enviar a Telegram ({nombre}): {error}{detalle}")
        raise


def main():
    validar_entorno()
    try:
        datos = consultar_weatherapi()
        alertas = evaluar_alertas(datos)
        if MODO_SOLO_ALERTAS and not alertas["hay_alerta"]:
            print("Sin alertas. MODO_SOLO_ALERTAS está activo: no se envía el reporte.")
            return
        mensaje = armar_mensaje(datos, alertas)
    except Exception as error:
        print(f"No se pudo armar el reporte: {error}")
        sys.exit(1)

    destinatarios = (
        ("Gerardo", CHAT_ID_GERARDO),
        ("Valeria", CHAT_ID_VALERIA),
    )
    envios = 0
    errores = 0
    for nombre, chat_id in destinatarios:
        if not chat_id:
            print(f"Sin chat de {nombre}: se omite.")
            continue
        try:
            enviar_telegram(chat_id, mensaje, nombre)
            envios += 1
        except Exception:
            errores += 1

    print(
        "Resumen: "
        f"alerta={'sí' if alertas['hay_alerta'] else 'no'} · "
        f"enviados={envios} · errores={errores}"
    )
    if errores or envios == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
