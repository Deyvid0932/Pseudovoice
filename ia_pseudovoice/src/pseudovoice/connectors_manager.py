import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

from langchain_core.tools import StructuredTool

from .config import settings
from .google_oauth import google_oauth_manager
from .google_workspace_service import google_workspace_service

logger = logging.getLogger("pseudovoice.connectors")

STORE_FILE = Path(__file__).resolve().parents[2] / "connectors_store.json"


class ConnectorsManager:
    """
    Gestor central de conectores multiproveedor (Google, Microsoft, GitHub, Notion, Spotify, Local).
    Mapea el catálogo de extensiones/complementos con sus estados, herramientas y credenciales.
    """

    def __init__(self):
        self._ensure_store()

    def _ensure_store(self):
        if not STORE_FILE.is_file():
            try:
                with open(STORE_FILE, "w", encoding="utf-8") as f:
                    json.dump({}, f)
            except Exception as e:
                logger.warning("No se pudo crear connectors_store.json: %s", e)

    def _get_store_data(self) -> Dict[str, Any]:
        if not STORE_FILE.is_file():
            return {}
        try:
            with open(STORE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_store_data(self, data: Dict[str, Any]):
        try:
            with open(STORE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error("Error guardando connectors_store.json: %s", e)

    def get_catalog(self) -> List[Dict[str, Any]]:
        store = self._get_store_data()
        google_status = google_oauth_manager.get_status()
        is_google_connected = google_status.get("connected", False)
        g_email = google_status.get("user_email") or ""
        g_name = google_status.get("user_name") or ""

        # Detección de navegadores
        brave_paths = [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe")
        ]
        chrome_paths = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")
        ]
        brave_installed = any(os.path.exists(p) for p in brave_paths)
        chrome_installed = any(os.path.exists(p) for p in chrome_paths)

        # Tokens/claves configuradas
        github_configured = bool(os.getenv("GITHUB_TOKEN") or store.get("github_token"))
        notion_configured = bool(os.getenv("NOTION_API_KEY") or store.get("notion_key"))
        spotify_configured = bool(os.getenv("SPOTIFY_CLIENT_ID") or store.get("spotify_token"))
        ms_configured = bool(os.getenv("MICROSOFT_CLIENT_ID") or store.get("ms_token"))

        return [
            {
                "id": "gmail",
                "name": "Gmail",
                "category": "Google",
                "description": "Leer bandeja, buscar mensajes y redactar correos.",
                "icon": "gmail",
                "status": "connected" if is_google_connected else "ready",
                "account_email": g_email,
                "account_name": g_name,
                "auth_type": "oauth2_pkce",
                "is_popular": True,
            },
            {
                "id": "google_drive",
                "name": "Google Drive",
                "category": "Google",
                "description": "Buscar documentos, hojas de cálculo y archivos en tu nube.",
                "icon": "google_drive",
                "status": "connected" if is_google_connected else "ready",
                "account_email": g_email,
                "account_name": g_name,
                "auth_type": "oauth2_pkce",
                "is_popular": True,
            },
            {
                "id": "google_calendar",
                "name": "Google Calendar",
                "category": "Google",
                "description": "Consultar citas, próximas reuniones y agendar eventos.",
                "icon": "google_calendar",
                "status": "connected" if is_google_connected else "ready",
                "account_email": g_email,
                "account_name": g_name,
                "auth_type": "oauth2_pkce",
                "is_popular": True,
            },
            {
                "id": "github",
                "name": "GitHub",
                "category": "Desarrollo",
                "description": "Gestionar PRs, issues asignados, repositorios y CI/CD.",
                "icon": "github",
                "status": "connected" if github_configured else "requires_setup",
                "auth_type": "token_or_oauth",
                "is_popular": True,
            },
            {
                "id": "outlook",
                "name": "Outlook Email",
                "category": "Microsoft",
                "description": "Bandeja de entrada y calendario de Microsoft 365.",
                "icon": "outlook",
                "status": "connected" if ms_configured else "requires_setup",
                "auth_type": "oauth2_pkce",
                "is_popular": True,
            },
            {
                "id": "notion",
                "name": "Notion",
                "category": "Productividad",
                "description": "Búsqueda en notas, bases de datos y páginas de proyectos.",
                "icon": "notion",
                "status": "connected" if notion_configured else "requires_setup",
                "auth_type": "api_key",
                "is_popular": False,
            },
            {
                "id": "spotify",
                "name": "Spotify",
                "category": "Música",
                "description": "Controlar qué suena, pausar, siguiente canción y listas.",
                "icon": "spotify",
                "status": "connected" if spotify_configured else "requires_setup",
                "auth_type": "oauth2_pkce",
                "is_popular": False,
            },
            {
                "id": "local_files",
                "name": "Archivos del PC",
                "category": "Local",
                "description": "Acceso seguro a Documentos, Descargas y Escritorio de Windows.",
                "icon": "folder",
                "status": "connected",
                "auth_type": "local",
                "is_popular": True,
            },
            {
                "id": "brave_browser",
                "name": "Brave Browser",
                "category": "Navegadores",
                "description": "Navegación web rápida con escudos de privacidad.",
                "icon": "brave",
                "status": "connected" if brave_installed else "not_installed",
                "auth_type": "local",
                "is_popular": False,
            },
            {
                "id": "google_chrome",
                "name": "Google Chrome",
                "category": "Navegadores",
                "description": "Sincronización con perfiles y pestañas de Chrome.",
                "icon": "chrome",
                "status": "connected" if chrome_installed else "not_installed",
                "auth_type": "local",
                "is_popular": False,
            },
        ]

    def get_active_tools(self) -> List[StructuredTool]:
        """Recopila las herramientas activas de todos los conectores habilitados."""
        tools: List[StructuredTool] = []
        catalog = {c["id"]: c for c in self.get_catalog()}

        # Google tools
        if catalog.get("gmail", {}).get("status") == "connected":
            tools.extend(google_workspace_service.get_langchain_tools())

        # Local PC File tools
        if catalog.get("local_files", {}).get("status") == "connected":
            tools.extend(self._get_local_file_tools())

        return tools

    def _get_local_file_tools(self) -> List[StructuredTool]:
        async def list_recent_files(folder: str = "downloads", max_files: int = 5) -> str:
            """Lista los archivos más recientes en 'downloads', 'documents' o 'desktop'."""
            folder_map = {
                "downloads": Path.home() / "Downloads",
                "documents": Path.home() / "Documents",
                "desktop": Path.home() / "Desktop",
            }
            target = folder_map.get(folder.lower(), Path.home() / "Downloads")
            if not target.exists():
                return f"La carpeta {folder} no existe."
            try:
                files = sorted(
                    [p for p in target.iterdir() if p.is_file()],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True
                )[:max_files]
                if not files:
                    return f"No hay archivos en {folder}."
                lines = [f"- {f.name} ({round(f.stat().st_size / 1024, 1)} KB)" for f in files]
                return f"Archivos recientes en {folder}:\n" + "\n".join(lines)
            except Exception as e:
                return f"Error leyendo carpeta: {e}"

        return [
            StructuredTool.from_function(
                coroutine=list_recent_files,
                name="local_pc_list_recent_files",
                description="Consulta los archivos más recientes en las carpetas Descargas (downloads), Documentos (documents) o Escritorio (desktop) del usuario."
            )
        ]

    def configure_connector(self, connector_id: str, key_value: str) -> Dict[str, Any]:
        store = self._get_store_data()
        if connector_id == "github":
            store["github_token"] = key_value
        elif connector_id == "notion":
            store["notion_key"] = key_value
        elif connector_id == "spotify":
            store["spotify_token"] = key_value
        elif connector_id == "outlook":
            store["ms_token"] = key_value
        self._save_store_data(store)
        return {"status": "configured", "id": connector_id}

    def disconnect_connector(self, connector_id: str) -> Dict[str, Any]:
        store = self._get_store_data()
        if connector_id in ("gmail", "google_drive", "google_calendar"):
            import asyncio
            asyncio.create_task(google_oauth_manager.disconnect())
        elif connector_id == "github":
            store.pop("github_token", None)
        elif connector_id == "notion":
            store.pop("notion_key", None)
        elif connector_id == "spotify":
            store.pop("spotify_token", None)
        elif connector_id == "outlook":
            store.pop("ms_token", None)
        self._save_store_data(store)
        return {"status": "disconnected", "id": connector_id}


connectors_manager = ConnectorsManager()
