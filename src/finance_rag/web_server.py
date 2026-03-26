"""FastAPI + WebSocket chat server for the finance-rag assistant.

Architecture:
  GET /        — serves the embedded HTML/JS single-page chat UI
  WebSocket /ws — bidirectional JSON messaging

Each WebSocket connection gets its own ChatSession that owns:
  • history          — pydantic-ai message history list
  • _confirm_queue   — asyncio.Queue routing confirm_response frames
                       back to the write-tool that is awaiting approval

Two concurrent asyncio tasks per connection:
  receive_task  — reads frames and routes them (user messages → message_queue,
                  confirm responses → _confirm_queue)
  agent_task    — pops user messages, runs agent.run_stream(), pushes tokens

JSON wire protocol
  Client → Server:
    {"type": "message",          "text": "..."}
    {"type": "confirm_response", "id": "...", "approved": true|false}

  Server → Client:
    {"type": "token",           "text": "..."}      streaming delta
    {"type": "done"}                                 turn finished
    {"type": "confirm_request", "id": "...", "description": "..."}
    {"type": "notify",          "text": "..."}      status hint
    {"type": "error",           "text": "..."}      recoverable error
"""

from __future__ import annotations

import asyncio
import json
import uuid
import webbrowser

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from finance_rag.chat import AgentDeps, agent, _OLLAMA_MODEL

app = FastAPI(title="Finance Assistant")


# ---------------------------------------------------------------------------
# Embedded HTML/JS front-end
# ---------------------------------------------------------------------------

_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Finance Assistant</title>
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      background: #0d1117; color: #c9d1d9;
      font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
      display: flex; flex-direction: column; height: 100vh; overflow: hidden;
    }

    /* ── Header ── */
    header {
      background: #161b22; padding: 12px 20px;
      border-bottom: 1px solid #30363d;
      display: flex; align-items: center; gap: 10px; flex-shrink: 0;
    }
    .logo { color: #58a6ff; font-size: 1.15rem; font-weight: 600; }
    .model-tag {
      margin-left: auto; font-size: 0.72rem; color: #8b949e;
      background: #21262d; padding: 3px 8px; border-radius: 10px;
      border: 1px solid #30363d;
    }
    .status-dot {
      width: 8px; height: 8px; border-radius: 50%; background: #3fb950;
      transition: background 0.3s;
    }
    .status-dot.offline { background: #f85149; }

    /* ── Chat area ── */
    #chat {
      flex: 1; overflow-y: auto; padding: 20px;
      display: flex; flex-direction: column; gap: 14px;
    }

    .msg { max-width: 82%; line-height: 1.6; font-size: 0.93rem; }
    .msg.user {
      align-self: flex-end;
      background: #1f6feb; color: #fff;
      padding: 10px 16px; border-radius: 14px 14px 4px 14px;
    }
    .msg.assistant {
      align-self: flex-start;
      background: #161b22; border: 1px solid #30363d;
      padding: 12px 16px; border-radius: 14px 14px 14px 4px;
    }
    .msg.system {
      align-self: center; font-size: 0.78rem; color: #8b949e;
      font-style: italic; background: none; border: none;
    }

    /* markdown inside assistant bubbles */
    .msg.assistant p  { margin-bottom: 6px; }
    .msg.assistant p:last-child { margin-bottom: 0; }
    .msg.assistant pre {
      background: #0d1117; border: 1px solid #30363d;
      border-radius: 6px; padding: 10px 12px; overflow-x: auto;
      font-size: 0.82rem; margin: 6px 0;
    }
    .msg.assistant code { font-family: 'Cascadia Code', 'Consolas', monospace; font-size: 0.85em; }
    .msg.assistant :not(pre) > code {
      background: #0d1117; border: 1px solid #30363d;
      border-radius: 4px; padding: 1px 5px;
    }
    .msg.assistant table { border-collapse: collapse; margin: 6px 0; font-size: 0.85rem; }
    .msg.assistant td, .msg.assistant th {
      border: 1px solid #30363d; padding: 4px 10px;
    }
    .msg.assistant th { background: #21262d; }
    .msg.assistant ul, .msg.assistant ol { padding-left: 20px; margin: 4px 0; }
    .msg.assistant li { margin: 2px 0; }
    .msg.assistant h1, .msg.assistant h2 { font-size: 1rem; font-weight: 600;
      color: #58a6ff; margin: 10px 0 4px; }
    .msg.assistant h3 { font-size: 0.93rem; font-weight: 600;
      color: #8b949e; margin: 8px 0 4px; }
    .msg.assistant blockquote {
      border-left: 3px solid #30363d; margin: 6px 0;
      padding: 4px 12px; color: #8b949e; }
    .msg.assistant hr { border: none; border-top: 1px solid #30363d; margin: 10px 0; }
    .msg.assistant strong { color: #e6edf3; }
    .msg.assistant a { color: #58a6ff; }

    .cursor {
      display: inline-block; width: 7px; height: 1em;
      background: #58a6ff; margin-left: 2px;
      vertical-align: text-bottom;
      animation: blink 1s step-end infinite;
    }
    @keyframes blink { 50% { opacity: 0; } }

    /* ── Input row ── */
    #input-row {
      display: flex; gap: 8px; padding: 12px 20px;
      background: #161b22; border-top: 1px solid #30363d; flex-shrink: 0;
    }
    #msg-input {
      flex: 1; background: #0d1117; color: #c9d1d9;
      border: 1px solid #30363d; border-radius: 8px;
      padding: 10px 14px; font-size: 0.92rem;
      resize: none; line-height: 1.4; max-height: 130px;
      overflow-y: auto; outline: none;
      font-family: inherit;
      transition: border-color 0.15s;
    }
    #msg-input:focus { border-color: #58a6ff; }
    #msg-input:disabled { opacity: 0.5; }
    #send-btn {
      background: #238636; color: #fff; border: none;
      border-radius: 8px; padding: 10px 22px; cursor: pointer;
      font-size: 0.92rem; font-weight: 500; align-self: flex-end;
      transition: background 0.15s;
    }
    #send-btn:hover:not(:disabled) { background: #2ea043; }
    #send-btn:disabled { background: #21262d; color: #8b949e; cursor: default; }

    /* ── Confirmation overlay ── */
    #overlay {
      display: none; position: fixed; inset: 0;
      background: rgba(0,0,0,0.75); z-index: 200;
      align-items: center; justify-content: center;
    }
    #overlay.visible { display: flex; }
    #modal {
      background: #161b22; border: 1px solid #f85149;
      border-radius: 12px; padding: 24px; width: min(90vw, 560px);
      box-shadow: 0 8px 32px rgba(0,0,0,0.6);
    }
    #modal h2 {
      color: #f85149; font-size: 0.9rem; font-weight: 600;
      text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 14px;
    }
    #modal-description {
      background: #0d1117; border: 1px solid #30363d;
      border-radius: 8px; padding: 12px 14px;
      white-space: pre-wrap; font-family: 'Cascadia Code', 'Consolas', monospace;
      font-size: 0.82rem; line-height: 1.5;
      max-height: 320px; overflow-y: auto; margin-bottom: 18px;
    }
    #modal-buttons { display: flex; gap: 10px; justify-content: flex-end; }
    .btn-cancel  {
      background: transparent; color: #c9d1d9;
      border: 1px solid #30363d; border-radius: 6px;
      padding: 8px 20px; cursor: pointer; font-size: 0.88rem;
    }
    .btn-cancel:hover { background: #21262d; }
    .btn-confirm {
      background: #238636; color: #fff; border: none;
      border-radius: 6px; padding: 8px 20px; cursor: pointer;
      font-size: 0.88rem; font-weight: 500;
    }
    .btn-confirm:hover { background: #2ea043; }
  </style>
</head>
<body>
  <header>
    <div class="status-dot" id="dot"></div>
    <span class="logo">Finance Assistant</span>
    <span class="model-tag" id="model-tag">%%MODEL%%</span>
  </header>

  <div id="chat"></div>

  <div id="input-row">
    <textarea id="msg-input" rows="1"
      placeholder="Ask about your finances… (Shift+Enter for newline)"></textarea>
    <button id="send-btn">Send</button>
  </div>

  <!-- Confirmation modal -->
  <div id="overlay">
    <div id="modal">
      <h2>Action Requires Your Approval</h2>
      <pre id="modal-description"></pre>
      <div id="modal-buttons">
        <button class="btn-cancel"  id="modal-cancel">Cancel</button>
        <button class="btn-confirm" id="modal-confirm">Proceed</button>
      </div>
    </div>
  </div>

  <script>
    marked.setOptions({ breaks: true, gfm: true });

    const chat     = document.getElementById('chat');
    const input    = document.getElementById('msg-input');
    const sendBtn  = document.getElementById('send-btn');
    const overlay  = document.getElementById('overlay');
    const modalDesc   = document.getElementById('modal-description');
    const btnConfirm  = document.getElementById('modal-confirm');
    const btnCancel   = document.getElementById('modal-cancel');
    const dot         = document.getElementById('dot');

    let ws, pendingConfirmId = null;
    let assistantDiv = null, rawText = '';

    // ── WebSocket ──────────────────────────────────────────────────────────
    function connect() {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/ws`);

      ws.onopen  = () => { dot.classList.remove('offline'); };
      ws.onclose = () => {
        dot.classList.add('offline');
        systemMsg('Disconnected from server. Reload to reconnect.');
        setInputEnabled(false);
      };
      ws.onerror = () => systemMsg('WebSocket error — check the server console.');

      ws.onmessage = ({ data }) => {
        const msg = JSON.parse(data);
        switch (msg.type) {
          case 'token':
            if (!assistantDiv) startAssistant();
            rawText += msg.text;
            renderAssistant();
            break;

          case 'done':
            if (assistantDiv) {
              const cursor = assistantDiv.querySelector('.cursor');
              if (cursor) cursor.remove();
              assistantDiv = null; rawText = '';
            }
            setInputEnabled(true);
            break;

          case 'notify':
            systemMsg('\u2699\ufe0f ' + msg.text);
            break;

          case 'confirm_request':
            pendingConfirmId = msg.id;
            modalDesc.textContent = msg.description;
            overlay.classList.add('visible');
            break;

          case 'error':
            if (assistantDiv) {
              assistantDiv.querySelector('.cursor')?.remove();
              assistantDiv = null; rawText = '';
            }
            systemMsg('\u26a0\ufe0f Error: ' + msg.text);
            setInputEnabled(true);
            break;
        }
      };
    }

    // ── Chat helpers ───────────────────────────────────────────────────────
    function startAssistant() {
      assistantDiv = document.createElement('div');
      assistantDiv.className = 'msg assistant';
      chat.appendChild(assistantDiv);
      rawText = '';
    }

    function renderAssistant() {
      assistantDiv.innerHTML =
        marked.parse(rawText) + '<span class="cursor"></span>';
      scrollDown();
    }

    function systemMsg(text) {
      const d = document.createElement('div');
      d.className = 'msg system';
      d.textContent = text;
      chat.appendChild(d);
      scrollDown();
    }

    function scrollDown() {
      chat.scrollTop = chat.scrollHeight;
    }

    function setInputEnabled(on) {
      sendBtn.disabled = !on;
      input.disabled   = !on;
      if (on) input.focus();
    }

    // ── Send ───────────────────────────────────────────────────────────────
    function sendMessage() {
      const text = input.value.trim();
      if (!text || sendBtn.disabled) return;

      const d = document.createElement('div');
      d.className = 'msg user';
      d.textContent = text;
      chat.appendChild(d);
      scrollDown();

      ws.send(JSON.stringify({ type: 'message', text }));
      input.value = '';
      input.style.height = 'auto';
      setInputEnabled(false);
    }

    sendBtn.addEventListener('click', sendMessage);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
    });
    input.addEventListener('input', () => {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 130) + 'px';
    });

    // ── Confirmation modal ─────────────────────────────────────────────────
    function respondConfirm(approved) {
      overlay.classList.remove('visible');
      ws.send(JSON.stringify({
        type: 'confirm_response', id: pendingConfirmId, approved
      }));
      pendingConfirmId = null;
    }

    btnConfirm.addEventListener('click', () => respondConfirm(true));
    btnCancel.addEventListener ('click', () => respondConfirm(false));

    // close modal on backdrop click
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) respondConfirm(false);
    });

    // ── Boot ───────────────────────────────────────────────────────────────
    connect();
    systemMsg('Connected — ask about your finances or type "help" for ideas.');
  </script>
</body>
</html>
"""

_HTML = _HTML.replace("%%MODEL%%", _OLLAMA_MODEL)


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse(_HTML)


# ---------------------------------------------------------------------------
# Per-connection chat session
# ---------------------------------------------------------------------------

class ChatSession:
    """Holds all mutable state for one WebSocket connection."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.history: list = []
        self._confirm_queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue()

    async def send(self, payload: dict) -> None:
        await self.ws.send_text(json.dumps(payload))

    # ── AgentDeps callbacks ─────────────────────────────────────────────────

    async def confirm(self, description: str) -> bool:
        """Send a confirm_request and wait for the matching response."""
        cid = str(uuid.uuid4())
        await self.send({"type": "confirm_request", "id": cid, "description": description})
        while True:
            resp_id, approved = await self._confirm_queue.get()
            if resp_id == cid:
                return approved
            # Stale/out-of-order response — return it and yield to the event loop.
            await self._confirm_queue.put((resp_id, approved))
            await asyncio.sleep(0)

    async def notify(self, message: str) -> None:
        await self.send({"type": "notify", "text": message})


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    session = ChatSession(ws)
    message_queue: asyncio.Queue[str] = asyncio.Queue()

    deps = AgentDeps(
        confirm=session.confirm,
        notify=session.notify,
        is_web=True,
    )

    async def receive_task() -> None:
        """Read frames and route them to the appropriate queue."""
        try:
            while True:
                raw = await ws.receive_text()
                data: dict = json.loads(raw)
                match data.get("type"):
                    case "message":
                        await message_queue.put(data["text"])
                    case "confirm_response":
                        await session._confirm_queue.put((data["id"], data["approved"]))
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            try:
                await session.send({"type": "error", "text": str(exc)})
            except Exception:
                pass

    async def agent_task() -> None:
        """Pop user messages, run the agent, stream tokens back."""
        try:
            while True:
                user_text = await message_queue.get()
                try:
                    async with agent.run_stream(
                        user_text,
                        deps=deps,
                        message_history=session.history,
                    ) as result:
                        async for chunk in result.stream_text(delta=True):
                            await session.send({"type": "token", "text": chunk})
                        session.history = result.all_messages()
                    await session.send({"type": "done"})
                except Exception as exc:
                    await session.send({"type": "error", "text": str(exc)})
                    await session.send({"type": "done"})
        except asyncio.CancelledError:
            pass

    recv = asyncio.create_task(receive_task())
    proc = asyncio.create_task(agent_task())

    try:
        await asyncio.gather(recv, proc)
    except Exception:
        pass
    finally:
        recv.cancel()
        proc.cancel()
        await asyncio.gather(recv, proc, return_exceptions=True)


# ---------------------------------------------------------------------------
# Entry point (called from cli.py)
# ---------------------------------------------------------------------------

def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Start the uvicorn server (blocking).  Opens the browser after 1.5 s."""
    if open_browser:
        import threading
        url = f"http://{host}:{port}/"
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    print(f"\n  Web chat running at  http://{host}:{port}/")
    print(  "  Press Ctrl+C to stop.\n")
    uvicorn.run(app, host=host, port=port, log_level="warning")
