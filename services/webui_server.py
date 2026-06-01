"""ARIA v12 Phase J — Web UI / PWA.

Thin FastAPI shell at 127.0.0.1:8420. Serves a static chat shell and
streams brain replies via Server-Sent Events. Bearer-token authed.
PWA-installable on phone via Tailscale.

Operator-launched: ``aria webui run [--bind --port]``.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

log = logging.getLogger("ARIA.webui")

ARIA_DIR = Path.home() / "aria"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"
DEFAULT_BIND = "127.0.0.1"
DEFAULT_PORT = 8420
TIMEOUT_S = 90.0

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
  <title>ARIA</title>
  <link rel="manifest" href="/pwa/manifest.webmanifest" />
  <meta name="theme-color" content="#0b0b10" />
  <style>
    *{box-sizing:border-box}
    html,body{height:100%;margin:0;background:#0b0b10;color:#e8e8ec;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
    header{padding:env(safe-area-inset-top,0) 16px 8px;display:flex;align-items:center;gap:10px;border-bottom:1px solid #1a1a22;position:sticky;top:0;background:#0b0b10}
    header h1{font-size:16px;margin:8px 0;letter-spacing:.4px}
    .dot{width:8px;height:8px;border-radius:50%;background:#666}
    .dot.ok{background:#3ecf8e} .dot.bad{background:#ef6464}
    main{padding:8px 12px 100px;max-width:780px;margin:0 auto}
    .msg{padding:10px 12px;margin:6px 0;border-radius:14px;line-height:1.4;white-space:pre-wrap;word-wrap:break-word}
    .me{background:#1f2940;align-self:flex-end;margin-left:18%}
    .ai{background:#161620;border:1px solid #1f1f2a}
    .err{background:#3a1414;border:1px solid #5a1c1c;color:#fca}
    .sys{font-size:11px;color:#7c7c8a;text-align:center;padding:6px}
    .col{display:flex;flex-direction:column}
    form{position:fixed;bottom:0;left:0;right:0;background:#0b0b10;padding:10px 12px env(safe-area-inset-bottom,12px);border-top:1px solid #1a1a22;display:flex;gap:8px}
    textarea{flex:1;background:#161620;color:#e8e8ec;border:1px solid #1f1f2a;border-radius:10px;padding:10px;font-family:inherit;font-size:15px;min-height:42px;max-height:180px;resize:none}
    button{background:#3a82f6;color:#fff;border:0;border-radius:10px;padding:0 18px;font-weight:600;cursor:pointer}
    button:disabled{opacity:.5}
    .pill{font-size:11px;color:#9aa;background:#13131c;border:1px solid #1f1f2a;border-radius:999px;padding:2px 8px}
  </style>
</head>
<body>
<header>
  <span class="dot" id="status"></span>
  <h1>ARIA</h1>
  <span class="pill" id="src">webui</span>
  <span style="flex:1"></span>
  <button id="reset" type="button" style="background:#27272f;padding:0 10px;font-weight:400">reset key</button>
</header>
<main class="col" id="log"></main>
<form id="f">
  <textarea id="t" rows="1" placeholder="Talk to ARIA…" autofocus></textarea>
  <button id="send" type="submit">Send</button>
</form>
<script>
const log=document.getElementById('log'),f=document.getElementById('f'),t=document.getElementById('t'),send=document.getElementById('send'),status=document.getElementById('status'),resetBtn=document.getElementById('reset');
const KEY='aria_webui_token';
function token(){let k=localStorage.getItem(KEY);if(!k){k=prompt('Bearer token');if(k){localStorage.setItem(KEY,k)}}return k}
function add(role,text,cls){const d=document.createElement('div');d.className='msg '+(cls||(role==='user'?'me':'ai'));d.textContent=text;log.appendChild(d);window.scrollTo(0,document.body.scrollHeight);return d}
function sys(text){const d=document.createElement('div');d.className='sys';d.textContent=text;log.appendChild(d)}
async function ping(){try{const r=await fetch('/api/health',{headers:{Authorization:'Bearer '+token()}});const j=await r.json();status.className='dot '+(j.brain_reachable?'ok':'bad')}catch(e){status.className='dot bad'}}
ping();setInterval(ping,30000);
resetBtn.onclick=()=>{localStorage.removeItem(KEY);location.reload()};
t.addEventListener('input',()=>{t.style.height='auto';t.style.height=Math.min(180,t.scrollHeight)+'px'});
f.addEventListener('submit',async e=>{e.preventDefault();const text=t.value.trim();if(!text)return;add('user',text);t.value='';t.style.height='auto';send.disabled=true;
  const ai=add('ai','…');let buf='';
  try{
    const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token()},body:JSON.stringify({text})});
    if(!r.ok){ai.className='msg err';ai.textContent='HTTP '+r.status+' — try `reset key`';return}
    const reader=r.body.getReader(),dec=new TextDecoder();
    while(true){const {value,done}=await reader.read();if(done)break;
      buf+=dec.decode(value,{stream:true});
      for(const evt of buf.split('\\n\\n')){
        if(!evt.startsWith('data:'))continue;
        try{const j=JSON.parse(evt.slice(5).trim());
          if(j.type==='token'){ai.textContent=(ai.textContent==='…'?'':ai.textContent)+j.text}
          if(j.type==='done'){if(j.reply)ai.textContent=j.reply}
          if(j.type==='error'){ai.className='msg err';ai.textContent=j.message||'error'}
        }catch(_){}
      }
      buf=buf.split('\\n\\n').slice(-1)[0];
    }
  }catch(e){ai.className='msg err';ai.textContent=String(e)}
  finally{send.disabled=false;t.focus()}
});
if('serviceWorker' in navigator){navigator.serviceWorker.register('/pwa/service-worker.js').catch(()=>{})}
</script>
</body>
</html>
"""

MANIFEST_JSON = json.dumps(
    {
        "name": "ARIA",
        "short_name": "ARIA",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b0b10",
        "theme_color": "#0b0b10",
        "description": "ARIA — local agentic OS",
        "icons": [
            {
                "src": "/pwa/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/pwa/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
        ],
    }
)

SERVICE_WORKER_JS = """const CACHE='aria-v1';
const ASSETS=['/','/pwa/manifest.webmanifest'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(ASSETS)))});
self.addEventListener('activate',e=>{self.clients.claim()});
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(u.pathname.startsWith('/api/')){return}
  e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request).catch(()=>caches.match('/'))));
});
"""

# 1×1 transparent PNG, used as a placeholder icon when no real one is configured.
_PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a4944415478"
    "9c63000100000500010d0a2db40000000049454e44ae426082"
)


def _load_secret(identity_path: Path = IDENTITY_PATH) -> str:
    if not identity_path.exists():
        return ""
    try:
        identity = yaml.safe_load(identity_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return ""
    block = identity.get("webhooks") or {}
    return str(block.get("webui_secret") or "")


def _verify_bearer(secret: str, header_value: str) -> bool:
    if not secret or not header_value:
        return False
    if not header_value.startswith("Bearer "):
        return False
    return hmac.compare_digest(header_value.split(" ", 1)[1].strip(), secret)


def _ollama_reachable() -> bool:
    try:
        from core.ollama_client import ollama

        return bool(ollama.healthy() if hasattr(ollama, "healthy") else True)
    except Exception:
        return False


def _build_app(*, secret: Optional[str] = None, brain_callback: Optional[Any] = None):
    from fastapi import FastAPI, Response
    from fastapi.responses import HTMLResponse, StreamingResponse
    from starlette.requests import Request as StarletteRequest

    cfg_secret = secret if secret is not None else _load_secret()

    app = FastAPI(title="ARIA Web UI", version="1.0")

    @app.get("/")
    async def index() -> HTMLResponse:
        return HTMLResponse(INDEX_HTML)

    @app.get("/pwa/manifest.webmanifest")
    async def manifest() -> Response:
        return Response(MANIFEST_JSON, media_type="application/manifest+json")

    @app.get("/pwa/service-worker.js")
    async def sw() -> Response:
        return Response(SERVICE_WORKER_JS, media_type="application/javascript")

    @app.get("/pwa/icon-{size}.png")
    async def icon(size: str) -> Response:
        return Response(_PNG_1X1, media_type="image/png")

    async def _health(req: StarletteRequest) -> Response:
        if not cfg_secret:
            return Response(
                json.dumps({"ok": False, "error": "webui_secret not configured"}),
                media_type="application/json",
                status_code=503,
            )
        if not _verify_bearer(cfg_secret, req.headers.get("Authorization", "")):
            return Response("unauthorized", status_code=401)
        return Response(
            json.dumps(
                {
                    "ok": True,
                    "brain_reachable": _ollama_reachable(),
                    "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }
            ),
            media_type="application/json",
        )

    async def _chat(req: StarletteRequest) -> Response:
        if not cfg_secret:
            return Response(
                json.dumps({"type": "error", "message": "webui_secret not configured"}),
                media_type="application/json",
                status_code=503,
            )
        if not _verify_bearer(cfg_secret, req.headers.get("Authorization", "")):
            return Response("unauthorized", status_code=401)

        try:
            body = await req.json()
        except Exception:
            return Response(
                json.dumps({"type": "error", "message": "invalid JSON"}),
                media_type="application/json",
                status_code=400,
            )
        text = (body or {}).get("text") or ""
        if not text.strip():
            return Response(
                json.dumps({"type": "error", "message": "empty text"}),
                media_type="application/json",
                status_code=400,
            )

        async def _stream():
            yield 'event: start\ndata: {"type":"start"}\n\n'
            try:
                if brain_callback is not None:
                    reply = await brain_callback(text)
                else:
                    from core.aria_brain import ARIABrain  # type: ignore

                    reply = await asyncio.wait_for(
                        ARIABrain.get().process(text, source="webui"),
                        timeout=TIMEOUT_S,
                    )
                payload = json.dumps({"type": "done", "reply": reply or ""})
                yield f"data: {payload}\n\n"
            except asyncio.TimeoutError:
                yield (
                    "data: "
                    + json.dumps({"type": "error", "message": "brain timed out"})
                    + "\n\n"
                )
            except Exception as exc:
                yield (
                    "data: "
                    + json.dumps({"type": "error", "message": f"brain failed: {exc}"})
                    + "\n\n"
                )

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    app.router.add_route("/api/health", _health, methods=["GET"], name="health")
    app.router.add_route("/api/chat", _chat, methods=["POST"], name="chat")

    return app


def build_app(*, secret: Optional[str] = None, brain_callback: Optional[Any] = None):
    return _build_app(secret=secret, brain_callback=brain_callback)


def main() -> int:
    import argparse

    p = argparse.ArgumentParser(prog="aria webui")
    p.add_argument("--bind", default=DEFAULT_BIND)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = p.parse_args()

    try:
        import uvicorn
    except ImportError:
        print(
            "uvicorn not installed; pip install uvicorn", file=__import__("sys").stderr
        )
        return 1

    app = _build_app()
    uvicorn.run(app, host=args.bind, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
