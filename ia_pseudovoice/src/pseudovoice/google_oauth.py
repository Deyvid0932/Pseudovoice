import base64
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import secrets
import time
from typing import Any, Dict, Optional
import urllib.parse
import webbrowser

import httpx

from .config import settings
from .mcp_manager import mcp_manager

logger = logging.getLogger("pseudovoice.google_oauth")

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v2/userinfo"

# Scopes para Gmail, Google Calendar, Google Drive y perfil de usuario
GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.readonly",
]


class GoogleOAuthManager:
    """Gestor de autenticación OAuth 2.0 PKCE para Google Workspace."""

    def __init__(self):
        self.credentials_file = Path(__file__).resolve().parents[2] / "google_credentials.json"
        self._pending_states: Dict[str, Dict[str, Any]] = {}

    def get_client_credentials(self) -> tuple[str, str]:
        """Obtiene el client_id y client_secret configurados en .env."""
        client_id = settings.GOOGLE_DESKTOP_CLIENT_ID or settings.GOOGLE_CLIENT_ID
        client_secret = settings.GOOGLE_DESKTOP_CLIENT_SECRET
        return client_id.strip(), client_secret.strip()

    def get_status(self) -> Dict[str, Any]:
        """Comprueba si hay una sesión activa de Google guardada."""
        client_id, _ = self.get_client_credentials()
        if not self.credentials_file.is_file():
            return {
                "connected": False,
                "client_id_configured": bool(client_id),
            }

        try:
            with open(self.credentials_file, "r", encoding="utf-8") as f:
                creds = json.load(f)

            return {
                "connected": True,
                "client_id_configured": True,
                "user_email": creds.get("user_email", ""),
                "user_name": creds.get("user_name", ""),
                "user_picture": creds.get("user_picture", ""),
                "connected_at": creds.get("connected_at", ""),
                "scopes": creds.get("scopes", GOOGLE_SCOPES),
            }
        except Exception as e:
            logger.error("Error al leer google_credentials.json: %s", e)
            return {
                "connected": False,
                "client_id_configured": bool(client_id),
            }

    def generate_auth_url(self, redirect_uri: str, open_browser: bool = True) -> Dict[str, str]:
        """Genera la URL oficial de Google con desafío criptográfico PKCE."""
        client_id, client_secret = self.get_client_credentials()
        if not client_id:
            raise ValueError(
                "No hay un GOOGLE_DESKTOP_CLIENT_ID configurado en el archivo .env. "
                "Agrega tu Client ID de Google Cloud para habilitar el inicio de sesión automático."
            )

        # Generar code_verifier (cadena aleatoria segura)
        code_verifier = secrets.token_urlsafe(64)
        
        # Generar code_challenge con SHA256 y base64 URL safe
        hashed = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(hashed).decode("ascii").rstrip("=")

        # Generar estado de seguridad anti-CSRF
        state = secrets.token_urlsafe(32)

        # Guardar en memoria temporal para validar el callback
        self._pending_states[state] = {
            "code_verifier": code_verifier,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "timestamp": time.time(),
        }

        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "state": state,
        }

        auth_url = f"{GOOGLE_AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"

        if open_browser:
            try:
                webbrowser.open(auth_url)
                logger.info("Navegador abierto en la URL de Google OAuth.")
            except Exception as e:
                logger.warning("No se pudo abrir el navegador automáticamente: %s", e)

        return {"auth_url": auth_url, "state": state}

    async def handle_callback(self, code: str, state: str) -> Dict[str, Any]:
        """Procesa el código devuelto por Google, intercambia por token y guarda sesión."""
        pending = self._pending_states.pop(state, None)
        if not pending:
            raise ValueError("El estado de autenticación (state) es inválido o ha expirado. Intenta de nuevo.")

        code_verifier = pending["code_verifier"]
        client_id = pending["client_id"]
        client_secret = pending.get("client_secret", "")
        redirect_uri = pending["redirect_uri"]

        token_payload = {
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret:
            token_payload["client_secret"] = client_secret

        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1. Intercambiar código por access_token y refresh_token
            token_resp = await client.post(GOOGLE_TOKEN_ENDPOINT, data=token_payload)
            if token_resp.status_code >= 400:
                error_body = token_resp.text
                logger.error("Error al obtener tokens de Google: %s", error_body)
                raise RuntimeError(f"Google rechazó la solicitud de token: {error_body}")

            token_data = token_resp.json()
            access_token = token_data.get("access_token", "")
            refresh_token = token_data.get("refresh_token", "")

            # 2. Consultar perfil del usuario (nombre, correo, foto)
            user_info = {}
            if access_token:
                userinfo_resp = await client.get(
                    GOOGLE_USERINFO_ENDPOINT,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if userinfo_resp.status_code == 200:
                    user_info = userinfo_resp.json()

        user_email = user_info.get("email", "")
        user_name = user_info.get("name", "")
        user_picture = user_info.get("picture", "")

        creds_data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": time.time() + token_data.get("expires_in", 3600),
            "user_email": user_email,
            "user_name": user_name,
            "user_picture": user_picture,
            "connected_at": datetime.now(timezone.utc).isoformat(),
            "scopes": GOOGLE_SCOPES,
        }

        # Guardar en archivo local seguro
        with open(self.credentials_file, "w", encoding="utf-8") as f:
            json.dump(creds_data, f, indent=2, ensure_ascii=False)

        logger.info("✓ Cuenta de Google vinculada con éxito: %s (%s)", user_name, user_email)

        # Actualizar / registrar servidor MCP de Google Workspace si está disponible
        try:
            mcp_def = {
                "command": "npx",
                "args": ["-y", "@taylorwilsdon/google_workspace_mcp"],
                "env": {
                    "GOOGLE_CLIENT_ID": client_id,
                    "GOOGLE_CLIENT_SECRET": client_secret,
                    "GOOGLE_REFRESH_TOKEN": refresh_token,
                    "GOOGLE_USER_EMAIL": user_email,
                },
            }
            await mcp_manager.add_or_update_server("google-workspace", mcp_def)
            logger.info("✓ Servidor MCP google-workspace registrado automáticamente con las nuevas credenciales.")
        except Exception as e:
            logger.warning("No se pudo auto-registrar servidor MCP google-workspace: %s", e)

        return creds_data

    async def disconnect(self) -> bool:
        """Desconecta la cuenta y limpia credenciales."""
        if self.credentials_file.is_file():
            try:
                self.credentials_file.unlink()
                logger.info("google_credentials.json eliminado.")
            except Exception as e:
                logger.error("Error al borrar google_credentials.json: %s", e)

        # Remover servidor MCP si existía
        try:
            await mcp_manager.remove_server("google-workspace")
        except Exception:
            pass

        return True


google_oauth_manager = GoogleOAuthManager()
