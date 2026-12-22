import asyncio
import os
import secrets
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth import StaticTokenVerifier
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

TOKEN = os.environ.get("MCP_AUTH_TOKEN")
if not TOKEN or len(TOKEN) < 24:
    raise RuntimeError("Set MCP_AUTH_TOKEN to a random secret of at least 24 characters.")

auth = StaticTokenVerifier(tokens={TOKEN: {"sub": "owner", "client_id": "claude-blender-bridge"}})
mcp = FastMCP("Blender Bridge", auth=auth)
pending: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
waiting: dict[str, asyncio.Future] = {}


def bridge_authorized(request: Request) -> bool:
    supplied = request.headers.get("authorization", "")
    return secrets.compare_digest(supplied, f"Bearer {TOKEN}")


async def send_to_blender(action: str) -> dict[str, Any]:
    request_id = secrets.token_urlsafe(16)
    future = asyncio.get_running_loop().create_future()
    waiting[request_id] = future
    await pending.put({"id": request_id, "action": action})
    try:
        return await asyncio.wait_for(future, timeout=120)
    except asyncio.TimeoutError:
        return {"ok": False, "error": "Blender did not respond within 120 seconds."}
    finally:
        waiting.pop(request_id, None)


@mcp.tool
async def blender_add_cube() -> dict[str, Any]:
    """Add one standard cube to the connected Blender scene."""
    return await send_to_blender("add_cube")


@mcp.tool
async def blender_scene_info() -> dict[str, Any]:
    """Get the current Blender scene name, object count, and Blender version."""
    return await send_to_blender("scene_info")


@mcp.tool
async def blender_create_stickman_animation() -> dict[str, Any]:
    """Create a simple 5-second animated stick figure scene in Blender, with a camera and timeline keyframes. Does not automatically render a video file."""
    return await send_to_blender("create_stickman_animation")


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("Blender Bridge server is running.")


@mcp.custom_route("/bridge/next", methods=["GET"])
async def next_command(request: Request):
    if not bridge_authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    try:
        command = pending.get_nowait()
    except asyncio.QueueEmpty:
        return JSONResponse({"command": None})
    return JSONResponse({"command": command})


@mcp.custom_route("/bridge/result", methods=["POST"])
async def command_result(request: Request):
    if not bridge_authorized(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    try:
        payload = await request.json()
        request_id = str(payload.get("id", ""))
        future = waiting.get(request_id)
        if future is None or future.done():
            return JSONResponse({"error": "Unknown or expired request"}, status_code=404)
        result = payload.get("result")
        if not isinstance(result, dict):
            return JSONResponse({"error": "Result must be a JSON object"}, status_code=400)
        future.set_result(result)
        return JSONResponse({"ok": True})
    except Exception:
        return JSONResponse({"error": "Invalid JSON payload"}, status_code=400)


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
