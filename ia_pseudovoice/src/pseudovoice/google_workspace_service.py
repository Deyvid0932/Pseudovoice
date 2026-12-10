import base64
from datetime import datetime, timezone
from email.mime.text import MIMEText
import json
import logging
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import urllib.parse

import httpx
from langchain_core.tools import StructuredTool

from .config import settings

logger = logging.getLogger("pseudovoice.google_workspace")

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


class GoogleWorkspaceService:
    """
    Servicio nativo de Google Workspace para el asistente de voz.
    Ejecuta llamadas directas a las APIs de Gmail, Calendar y Drive
    utilizando los tokens OAuth del usuario guardados en google_credentials.json.
    """

    def __init__(self):
        self.credentials_file = Path(__file__).resolve().parents[2] / "google_credentials.json"

    def is_connected(self) -> bool:
        return self.credentials_file.is_file()

    def get_credentials(self) -> Dict[str, Any]:
        if not self.is_connected():
            return {}
        try:
            with open(self.credentials_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("Error al leer credenciales de Google: %s", e)
            return {}

    async def get_valid_access_token(self) -> Optional[str]:
        """Devuelve un access_token válido, refrescándolo si ha expirado."""
        creds = self.get_credentials()
        if not creds:
            return None

        access_token = creds.get("access_token")
        expires_at = creds.get("expires_at", 0)
        refresh_token = creds.get("refresh_token")
        client_id = creds.get("client_id") or settings.GOOGLE_DESKTOP_CLIENT_ID or settings.GOOGLE_CLIENT_ID
        client_secret = creds.get("client_secret") or settings.GOOGLE_DESKTOP_CLIENT_SECRET

        # Si aún es válido con 60s de margen, devolverlo
        if access_token and expires_at > (time.time() + 60):
            return access_token

        # Si expiró y tenemos refresh_token, refrescar
        if refresh_token:
            logger.info("Refrescando access_token de Google expirado...")
            payload = {
                "client_id": client_id,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
            if client_secret:
                payload["client_secret"] = client_secret

            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(TOKEN_ENDPOINT, data=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        access_token = data.get("access_token")
                        creds["access_token"] = access_token
                        creds["expires_at"] = time.time() + data.get("expires_in", 3600)
                        with open(self.credentials_file, "w", encoding="utf-8") as f:
                            json.dump(creds, f, indent=2, ensure_ascii=False)
                        logger.info("✓ Token de Google refrescado exitosamente.")
                        return access_token
                    else:
                        logger.error("Error al refrescar token de Google: %s", resp.text)
            except Exception as e:
                logger.error("Excepción refrescando token de Google: %s", e)

        return access_token

    def _extract_project_id(self, client_id: str) -> str:
        # Client ID típico: "177943969790-xxxx.apps.googleusercontent.com" -> "177943969790"
        return client_id.split("-")[0] if "-" in client_id else "tu-proyecto"

    async def search_emails(self, query: str = "", max_results: int = 5) -> str:
        """Busca correos en la bandeja de entrada de Gmail por asunto, remitente o palabras clave."""
        token = await self.get_valid_access_token()
        if not token:
            return "No hay una cuenta de Google conectada. Por favor vincula tu cuenta desde Conexiones & MCPs."

        creds = self.get_credentials()
        project_id = self._extract_project_id(creds.get("client_id", ""))

        params = {"maxResults": min(10, max(1, max_results))}
        if query:
            params["q"] = query

        url = f"{GMAIL_API_BASE}/messages?{urllib.parse.urlencode(params)}"
        headers = {"Authorization": f"Bearer {token}"}

        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 403:
                enable_url = f"https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project={project_id}"
                return (
                    f"Tu cuenta está vinculada, pero falta activar la 'Gmail API' en tu consola de Google Cloud. "
                    f"Por favor ingresa a este enlace para activarla con un clic: {enable_url}"
                )
            if resp.status_code != 200:
                return f"Error al consultar Gmail: {resp.text[:300]}"

            data = resp.json()
            messages_meta = data.get("messages", [])
            if not messages_meta:
                return f"No se encontraron correos para la búsqueda: '{query}'."

            results = []
            for item in messages_meta[:max_results]:
                msg_id = item["id"]
                msg_resp = await client.get(f"{GMAIL_API_BASE}/messages/{msg_id}?format=metadata", headers=headers)
                if msg_resp.status_code == 200:
                    msg_data = msg_resp.json()
                    headers_list = msg_data.get("payload", {}).get("headers", [])
                    subject = next((h["value"] for h in headers_list if h["name"].lower() == "subject"), "(Sin asunto)")
                    sender = next((h["value"] for h in headers_list if h["name"].lower() == "from"), "(Remitente desconocido)")
                    date = next((h["value"] for h in headers_list if h["name"].lower() == "date"), "")
                    snippet = msg_data.get("snippet", "")
                    results.append(
                        f"• De: {sender}\n  Asunto: {subject}\n  Fecha: {date}\n  Resumen: {snippet}\n  ID: {msg_id}"
                    )

            return f"Se encontraron {len(results)} correos recientes:\n\n" + "\n\n".join(results)

    async def read_email(self, message_id: str) -> str:
        """Lee el contenido detallado de un correo por su ID."""
        token = await self.get_valid_access_token()
        if not token:
            return "No hay una cuenta de Google conectada."

        url = f"{GMAIL_API_BASE}/messages/{message_id}?format=full"
        headers = {"Authorization": f"Bearer {token}"}

        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code != 200:
                return f"No se pudo leer el correo con ID {message_id}: {resp.text[:200]}"

            data = resp.json()
            headers_list = data.get("payload", {}).get("headers", [])
            subject = next((h["value"] for h in headers_list if h["name"].lower() == "subject"), "(Sin asunto)")
            sender = next((h["value"] for h in headers_list if h["name"].lower() == "from"), "(Remitente desconocido)")
            snippet = data.get("snippet", "")
            return f"Correo de: {sender}\nAsunto: {subject}\n\nContenido:\n{snippet}"

    async def list_calendar_events(self, max_results: int = 5) -> str:
        """Consulta los próximos eventos o reuniones en tu Google Calendar."""
        token = await self.get_valid_access_token()
        if not token:
            return "No hay una cuenta de Google conectada."

        creds = self.get_credentials()
        project_id = self._extract_project_id(creds.get("client_id", ""))

        now_iso = datetime.now(timezone.utc).isoformat()
        params = {
            "calendarId": "primary",
            "timeMin": now_iso,
            "maxResults": min(10, max(1, max_results)),
            "singleEvents": "true",
            "orderBy": "startTime",
        }
        url = f"{CALENDAR_API_BASE}/calendars/primary/events?{urllib.parse.urlencode(params)}"
        headers = {"Authorization": f"Bearer {token}"}

        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 403:
                enable_url = f"https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview?project={project_id}"
                return (
                    f"Falta activar la 'Google Calendar API' en tu consola de Google Cloud. "
                    f"Ingresa a este enlace para activarla: {enable_url}"
                )
            if resp.status_code != 200:
                return f"Error al consultar Google Calendar: {resp.text[:300]}"

            items = resp.json().get("items", [])
            if not items:
                return "No tienes eventos ni reuniones agendadas próximas en tu Google Calendar."

            events = []
            for ev in items:
                start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date")
                summary = ev.get("summary", "(Sin título)")
                events.append(f"• {summary} - {start}")

            return "Próximos eventos en tu Google Calendar:\n" + "\n".join(events)

    def get_langchain_tools(self) -> List[StructuredTool]:
        """Crea y devuelve las herramientas listas para bind_tools en DeepSeek."""
        if not self.is_connected():
            return []

        async def _search_emails_runner(query: str = "", max_results: int = 5, **kwargs) -> str:
            return await self.search_emails(query=query, max_results=max_results)

        async def _read_email_runner(message_id: str, **kwargs) -> str:
            return await self.read_email(message_id=message_id)

        async def _list_calendar_runner(max_results: int = 5, **kwargs) -> str:
            return await self.list_calendar_events(max_results=max_results)

        tools = [
            StructuredTool.from_function(
                func=lambda **kw: "Llamada asíncrona requerida",
                coroutine=_search_emails_runner,
                name="gmail_search_emails",
                description=(
                    "Busca correos en Gmail por palabras clave, remitente, asunto o estado "
                    "(por ejemplo: 'universidad', 'from:profesor@utp.edu.pe', 'is:unread'). "
                    "Devuelve asunto, remitente, fecha y resumen de los mensajes encontrados."
                ),
            ),
            StructuredTool.from_function(
                func=lambda **kw: "Llamada asíncrona requerida",
                coroutine=_read_email_runner,
                name="gmail_read_email",
                description="Lee el contenido de un correo específico de Gmail pasando su message_id.",
            ),
            StructuredTool.from_function(
                func=lambda **kw: "Llamada asíncrona requerida",
                coroutine=_list_calendar_runner,
                name="google_calendar_list_events",
                description="Consulta los próximos eventos, citas y reuniones agendadas en Google Calendar.",
            ),
        ]
        return tools


google_workspace_service = GoogleWorkspaceService()
