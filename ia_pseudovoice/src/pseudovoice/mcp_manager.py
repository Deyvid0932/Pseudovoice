import asyncio
from contextlib import AsyncExitStack
import json
import logging
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional
import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from langchain_core.tools import StructuredTool
from pydantic import create_model

logger = logging.getLogger("pseudovoice.mcp")

class MCPClientManager:
    """
    Administrador de servidores y herramientas MCP (Model Context Protocol).
    Permite cargar servidores configurados en mcp_servers.json,
    descubrir sus herramientas y convertirlas a herramientas ejecutables de LangChain.
    """

    def __init__(self, config_path: Optional[Path] = None):
        if config_path:
            self.config_path = config_path
        else:
            candidates = [
                Path(__file__).resolve().parent / "mcp_servers.json",
                Path(__file__).resolve().parents[2] / "mcp_servers.json",
                Path.cwd() / "mcp_servers.json",
            ]
            self.config_path = next((p for p in candidates if p.is_file()), candidates[0])
        self.sessions: Dict[str, ClientSession] = {}
        self._exit_stack: Optional[AsyncExitStack] = None
        self._tools: List[StructuredTool] = []
        self._raw_tools_meta: List[Dict[str, Any]] = []

    async def initialize(self) -> None:
        """Lee la configuración e inicializa los clientes MCP disponibles."""
        if not self.config_path.is_file():
            logger.info("No se encontró archivo de configuración MCP en %s. Saltando...", self.config_path)
            return

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception as e:
            logger.error("Error al leer %s: %s", self.config_path, e)
            return

        servers: Dict[str, Dict[str, Any]] = config.get("mcpServers", {})
        if not servers:
            logger.info("No hay servidores configurados en %s.", self.config_path)
            return

        self._exit_stack = AsyncExitStack()
        self._tools = []
        self._raw_tools_meta = []

        for server_name, server_def in servers.items():
            command = server_def.get("command")
            args = server_def.get("args", [])
            env = server_def.get("env") or {}

            # Mezclar con variables del entorno del sistema para heredar PATH, etc.
            full_env = {**os.environ, **env}

            if not command:
                logger.warning("Servidor MCP '%s' no especifica comando. Omitiendo.", server_name)
                continue

            try:
                server_params = StdioServerParameters(
                    command=command,
                    args=args,
                    env=full_env,
                )

                # Conectar transporte stdio
                read_stream, write_stream = await self._exit_stack.enter_async_context(
                    stdio_client(server_params)
                )

                session = await self._exit_stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )
                await session.initialize()

                self.sessions[server_name] = session
                logger.info("✓ Servidor MCP '%s' inicializado exitosamente.", server_name)

                # Descubrir herramientas
                tools_response = await session.list_tools()
                for tool in tools_response.tools:
                    langchain_tool = self._create_langchain_tool(server_name, session, tool)
                    self._tools.append(langchain_tool)
                    self._raw_tools_meta.append({
                        "server": server_name,
                        "name": tool.name,
                        "description": tool.description,
                    })
                    logger.info("  -> Herramienta MCP cargada: [%s] %s", server_name, tool.name)

            except Exception as e:
                logger.warning("No se pudo conectar al servidor MCP '%s': %s", server_name, e)

    def _create_langchain_tool(
        self,
        server_name: str,
        session: ClientSession,
        mcp_tool: Any,
    ) -> StructuredTool:
        """Convierte una herramienta MCP en una StructuredTool compatible con LangChain/DeepSeek."""

        async def _async_runner(**kwargs) -> str:
            try:
                logger.info("Ejecutando herramienta MCP [%s:%s] con args: %s", server_name, mcp_tool.name, kwargs)
                result = await session.call_tool(mcp_tool.name, arguments=kwargs)
                
                # Procesar resultado de contenido
                texts = []
                for content in result.content:
                    if hasattr(content, "text"):
                        texts.append(content.text)
                    else:
                        texts.append(str(content))
                
                output = "\n".join(texts)
                logger.info("Resultado de [%s:%s]: %s", server_name, mcp_tool.name, output[:200])
                return output if output else "Operación completada sin salida."
            except Exception as err:
                error_msg = f"Error al ejecutar {mcp_tool.name} en {server_name}: {err}"
                logger.error(error_msg)
                return error_msg

        def _sync_runner(**kwargs) -> str:
            # Fallback síncrono si LangChain lo requiere
            return asyncio.run(_async_runner(**kwargs))

        return StructuredTool.from_function(
            func=_sync_runner,
            coroutine=_async_runner,
            name=mcp_tool.name,
            description=mcp_tool.description or f"Herramienta provista por el servidor MCP {server_name}",
        )

    def get_langchain_tools(self) -> List[StructuredTool]:
        """Devuelve la lista de herramientas en formato LangChain para hacer bind_tools al LLM."""
        from .google_workspace_service import google_workspace_service
        google_tools = google_workspace_service.get_langchain_tools()
        return self._tools + google_tools

    def get_tools_metadata(self) -> List[Dict[str, Any]]:
        """Devuelve metadatos para informar al frontend qué herramientas están activas."""
        from .google_workspace_service import google_workspace_service
        google_tools = google_workspace_service.get_langchain_tools()
        extra_meta = [
            {"server": "google-workspace", "name": t.name, "description": t.description}
            for t in google_tools
        ]
        return self._raw_tools_meta + extra_meta

    async def execute_tool(self, name: str, args: Dict[str, Any]) -> str:
        """Busca y ejecuta una herramienta MCP o nativa por nombre pasando los argumentos."""
        all_tools = self.get_langchain_tools()
        tool = next((t for t in all_tools if t.name == name), None)
        if not tool:
            return f"Herramienta '{name}' no encontrada en servidores MCP disponibles."
        try:
            res = await tool.ainvoke(args)
            return str(res)
        except Exception as e:
            logger.error("Error al ejecutar herramienta %s: %s", name, e)
            return f"Error al ejecutar {name}: {e}"

    def get_config(self) -> Dict[str, Any]:
        """Devuelve el contenido actual de mcp_servers.json."""
        if not self.config_path.is_file():
            return {"mcpServers": {}}
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("Error al leer %s: %s", self.config_path, e)
            return {"mcpServers": {}}

    async def save_config(self, config: Dict[str, Any]) -> None:
        """Guarda la configuración y reinicia los clientes MCP."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        await self.close()
        await self.initialize()

    async def add_or_update_server(self, name: str, definition: Dict[str, Any]) -> None:
        """Añade o actualiza un servidor MCP individual y recarga."""
        cfg = self.get_config()
        if "mcpServers" not in cfg:
            cfg["mcpServers"] = {}
        cfg["mcpServers"][name] = definition
        await self.save_config(cfg)

    async def remove_server(self, name: str) -> None:
        """Elimina un servidor MCP y recarga."""
        cfg = self.get_config()
        if "mcpServers" in cfg and name in cfg["mcpServers"]:
            del cfg["mcpServers"][name]
            await self.save_config(cfg)

    def get_status_overview(self) -> Dict[str, Any]:
        """Devuelve un resumen del estado de los servidores y herramientas descubiertas."""
        from .google_workspace_service import google_workspace_service
        cfg = self.get_config()
        servers_cfg = cfg.get("mcpServers", {})
        result = {}
        all_meta = self.get_tools_metadata()

        for sname, sdef in servers_cfg.items():
            connected = sname in self.sessions
            tools = [t for t in all_meta if t.get("server") == sname]
            result[sname] = {
                "name": sname,
                "command": sdef.get("command"),
                "args": sdef.get("args", []),
                "env": {k: "***" for k in (sdef.get("env") or {}).keys()},
                "connected": connected,
                "tools_count": len(tools),
                "tools": tools,
            }

        # Incluir Google Workspace nativo si el usuario vinculó su cuenta
        if google_workspace_service.is_connected():
            creds = google_workspace_service.get_credentials()
            g_tools = [t for t in all_meta if t.get("server") == "google-workspace"]
            result["google-workspace"] = {
                "name": "google-workspace",
                "command": "google-api-oauth",
                "args": [creds.get("user_email", "")],
                "env": {},
                "connected": True,
                "tools_count": len(g_tools),
                "tools": g_tools,
            }

        all_tools = self.get_langchain_tools()
        return {
            "servers": result,
            "total_tools": len(all_tools),
            "tools": all_meta,
        }

    async def close(self) -> None:
        """Cierra todas las sesiones MCP de forma ordenada."""
        if self._exit_stack:
            try:
                await self._exit_stack.aclose()
                logger.info("Sesiones MCP cerradas limpiamente.")
            except Exception as e:
                logger.warning("Aviso durante el cierre de sesiones MCP: %s", e)
        self.sessions.clear()
        self._tools.clear()

# Instancia singleton para uso en el servidor
mcp_manager = MCPClientManager()
