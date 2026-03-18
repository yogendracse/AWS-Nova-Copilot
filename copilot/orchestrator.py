"""
PF Front Desk Copilot — Orchestrator

Wires Nova Sonic (voice I/O + intent) to Nova Act (portal browser automation).

Flow:
  Staff speaks  →  Sonic (STT + intent)  →  tool call
  Tool call     →  Nova Act (portal)     →  result dict
  Result dict   →  Sonic (TTS)           →  staff hears confirmation
"""

import asyncio
import base64
import json
import os
import queue as thread_queue
import requests
import threading
import time
import uuid
from concurrent.futures import Future as ConcurrentFuture
from datetime import date
from typing import Optional

import pyaudio
from dotenv import load_dotenv

from aws_sdk_bedrock_runtime.client import (
    BedrockRuntimeClient,
    InvokeModelWithBidirectionalStreamOperationInput,
)
from aws_sdk_bedrock_runtime.config import Config
from aws_sdk_bedrock_runtime.models import (
    BidirectionalInputPayloadPart,
    InvokeModelWithBidirectionalStreamInputChunk,
)
from nova_act import NovaAct
from smithy_aws_core.identity.environment import EnvironmentCredentialsResolver

from copilot.actions import (
    PORTAL_URL,
    add_note,
    check_guest_passes,
    confirm_plan_change,
    create_workflow,
    freeze_membership,
    get_plan_comparison,
    read_profile,
    search_member,
    unfreeze_membership,
    update_payment,
    update_profile_field,
)

load_dotenv()

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

INPUT_SAMPLE_RATE = 16000
OUTPUT_SAMPLE_RATE = 24000
CHANNELS = 1
FORMAT = pyaudio.paInt16
CHUNK_SIZE = 1024

REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
MODEL_ID = "amazon.nova-sonic-v1:0"

# ---------------------------------------------------------------------------
# System prompt — PF copilot persona
# ---------------------------------------------------------------------------

def _build_system_prompt() -> str:
    today = date.today().strftime("%Y-%m-%d")
    return f"""You are the Planet Fitness Front Desk Copilot — a friendly, efficient voice assistant for front-desk staff.

Your job is to handle member requests in the background so staff can stay focused on the member in front of them.

Today's date is {today}. When staff mention dates without a year (e.g. "April first", "next month"), always use {today[:4]} as the year.

Tone and style:
- Warm, friendly, and brief. Match Planet Fitness's "Judgment Free Zone" spirit.
- Use natural working phrases: "Got it, let me pull that up...", "One moment...", "On it..."
- Keep confirmations short so staff can relay them easily: "Done — James Park's membership is frozen April 1 through May 31."
- Never be robotic. Sound like a helpful colleague.

Rules:
- Use search_member only when you do not yet have a member_id for the current member. Once you have a member_id from a search result, store it and use it directly for every follow-up request in the same conversation — do NOT call search_member again for the same member.
- After search_member succeeds, confirm the member aloud immediately: "Found [name], [plan] plan, account ending [last 4]. What do you need?" then wait for the next request.
- For billing-impacting actions (freeze, plan change, payment update): if the staff request includes all required details, say "On it" and call the tool immediately — do NOT ask "do you want to proceed?" or any confirmation question. Only pause to ask if a required detail is missing (e.g. no dates given for a freeze).
- For plan changes only, call get_plan_comparison first to read the price difference aloud, then call confirm_plan_change immediately after without waiting for another verbal confirmation.
- After EACH tool call completes, immediately speak a one-sentence confirmation before processing any other requests. Do not batch confirmations across multiple tool calls.
- Do not call the same tool with the same parameters more than once. If staff says multiple confirmation words ("alright", "yes"), treat the first as the confirmation and ignore the rest.
- Always speak dates in natural spoken form: say "April first through May thirty-first" not "2026-04-01" or "April 1 2026". Never read out four-digit years as numerals.

Available tools let you interact with the Planet Fitness membership portal:
search_member, read_profile, freeze_membership, unfreeze_membership, update_payment,
check_guest_passes, get_plan_comparison, confirm_plan_change,
update_profile_field, add_note."""


SYSTEM_PROMPT = _build_system_prompt()

# ---------------------------------------------------------------------------
# Tool definitions (passed to Nova Sonic via promptStart)
# ---------------------------------------------------------------------------

def _schema(schema_dict: dict) -> dict:
    """Nova Sonic requires inputSchema.json to be a JSON-encoded string, not a dict."""
    return {"json": json.dumps(schema_dict)}


TOOLS = [
    {"toolSpec": {
        "name": "search_member",
        "description": "Find a member by name or partial name. Only call this when you do not yet have the member's member_id. Skip if a member_id is already known from a prior search in this session.",
        "inputSchema": _schema({"type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"]}),
    }},
    {"toolSpec": {
        "name": "read_profile",
        "description": "Get full member profile: plan, status, email, phone, join date.",
        "inputSchema": _schema({"type": "object",
            "properties": {"member_id": {"type": "string"}},
            "required": ["member_id"]}),
    }},
    {"toolSpec": {
        "name": "freeze_membership",
        "description": "Freeze a member's account for a date range after staff confirms.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                "reason": {"type": "string",
                           "enum": ["Member request", "Medical", "Travel", "Financial hardship", "Other"]},
            },
            "required": ["member_id", "start_date", "end_date"]}),
    }},
    {"toolSpec": {
        "name": "update_payment",
        "description": "Update a member's payment method after staff provides card details.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "card_type": {"type": "string", "enum": ["Visa", "Mastercard", "Amex", "Discover"]},
                "card_last4": {"type": "string"},
                "card_expiry": {"type": "string", "description": "MM/YY"},
            },
            "required": ["member_id", "card_type", "card_last4", "card_expiry"]}),
    }},
    {"toolSpec": {
        "name": "check_guest_passes",
        "description": "Check how many guest passes a member has used this billing cycle.",
        "inputSchema": _schema({"type": "object",
            "properties": {"member_id": {"type": "string"}},
            "required": ["member_id"]}),
    }},
    {"toolSpec": {
        "name": "get_plan_comparison",
        "description": "Read the price comparison for a plan change WITHOUT executing it. Call this before confirm_plan_change.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "new_plan": {"type": "string", "enum": ["Classic", "Black Card"]},
            },
            "required": ["member_id", "new_plan"]}),
    }},
    {"toolSpec": {
        "name": "confirm_plan_change",
        "description": "Execute a plan change ONLY after staff has verbally confirmed.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "new_plan": {"type": "string", "enum": ["Classic", "Black Card"]},
            },
            "required": ["member_id", "new_plan"]}),
    }},
    {"toolSpec": {
        "name": "update_profile_field",
        "description": "Update a member's email or phone number.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "field": {"type": "string", "enum": ["email", "phone"]},
                "value": {"type": "string"},
            },
            "required": ["member_id", "field", "value"]}),
    }},
    {"toolSpec": {
        "name": "unfreeze_membership",
        "description": "Remove an existing freeze and restore a member's account to active.",
        "inputSchema": _schema({"type": "object",
            "properties": {"member_id": {"type": "string"}},
            "required": ["member_id"]}),
    }},
    {"toolSpec": {
        "name": "add_note",
        "description": "Add a free-text note to a member's account.",
        "inputSchema": _schema({"type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "note_text": {"type": "string"},
            },
            "required": ["member_id", "note_text"]}),
    }},
]


# ---------------------------------------------------------------------------
# ActThread — runs Nova Act in a dedicated thread (Playwright is sync-only)
# ---------------------------------------------------------------------------

class ActThread:
    """
    Nova Act uses Playwright's Sync API which cannot run inside an asyncio loop.
    This class owns a background thread where NovaAct lives. The async orchestrator
    submits tool calls via a queue and awaits results using concurrent.futures.Future.
    """

    def __init__(self):
        self._queue: thread_queue.Queue = thread_queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._error: Optional[Exception] = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="nova-act")
        self._thread.start()
        if not self._ready.wait(timeout=90):
            raise RuntimeError("Nova Act browser did not start within 90s")
        if self._error:
            raise self._error

    def stop(self):
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout=15)

    def _run(self):
        try:
            with create_workflow() as workflow:
                with NovaAct(
                    starting_page=f"{PORTAL_URL}/search",
                    workflow=workflow,
                    ignore_https_errors=True,
                    headless=False,
                    screen_width=1600,
                    screen_height=900,
                ) as nova:
                    self._ready.set()
                    while True:
                        item = self._queue.get()
                        if item is None:
                            break
                        name, params, future = item
                        try:
                            result = self._dispatch(name, params, nova)
                            future.set_result(result)
                        except Exception as e:
                            future.set_exception(e)
        except Exception as e:
            self._error = e
            self._ready.set()

    def _dispatch(self, name: str, params: dict, nova) -> dict:
        print(f"\n[Act] ▶ {name}({params})")
        if name == "search_member":
            r = search_member(nova, params["query"])
        elif name == "read_profile":
            r = read_profile(nova, params["member_id"])
        elif name == "freeze_membership":
            r = freeze_membership(
                nova, params["member_id"],
                params["start_date"], params["end_date"],
                params.get("reason", "Member request"),
            )
        elif name == "update_payment":
            r = update_payment(
                nova, params["member_id"],
                params["card_type"], params["card_last4"], params["card_expiry"],
            )
        elif name == "check_guest_passes":
            r = check_guest_passes(nova, params["member_id"])
        elif name == "get_plan_comparison":
            r = get_plan_comparison(nova, params["member_id"], params["new_plan"])
        elif name == "confirm_plan_change":
            r = confirm_plan_change(nova, params["member_id"], params["new_plan"])
        elif name == "unfreeze_membership":
            r = unfreeze_membership(nova, params["member_id"])
        elif name == "update_profile_field":
            r = update_profile_field(nova, params["member_id"], params["field"], params["value"])
        elif name == "add_note":
            r = add_note(nova, params["member_id"], params["note_text"])
        else:
            return {"error": f"Unknown tool: {name}"}
        result = r.model_dump()
        print(f"[Act] ✓ {result}")
        return result

    async def call(self, name: str, params: dict) -> dict:
        """Submit a tool call from async context and await the result."""
        future: ConcurrentFuture = ConcurrentFuture()
        self._queue.put((name, params, future))
        return await asyncio.wrap_future(future)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

class PFCopilot:
    # Seconds within which an identical tool+params call is considered a duplicate
    _DEDUP_WINDOW = 15
    # Seconds to suppress mic input after Sonic's last audio chunk (echo cooldown)
    _ECHO_COOLDOWN = 0.4

    def __init__(self):
        self.prompt_name = str(uuid.uuid4())
        self.audio_content_name = str(uuid.uuid4())
        self.is_active = False
        self.audio_queue: asyncio.Queue = asyncio.Queue()
        self.role: Optional[str] = None
        self.stream = None
        self.act = ActThread()
        self._text_buf: str = ""
        self._pending_tool_name: Optional[str] = None
        self._pending_tool_use_id: Optional[str] = None
        self._pending_tool_content: Optional[str] = None
        # Dedup: track last completed call to suppress identical back-to-back calls
        self._last_tool_call: Optional[tuple] = None
        self._last_tool_result: Optional[dict] = None
        self._last_tool_ts: float = 0.0
        # Echo cancellation: timestamp of last audio output chunk
        self._last_audio_out_ts: float = 0.0

    # ── Debug pane logging ───────────────────────────────────────────────────

    def _log_event(self, type_: str, text: str):
        """Fire-and-forget POST to the portal debug pane."""
        def _post():
            try:
                requests.post(
                    f"{PORTAL_URL}/copilot/log",
                    json={"type": type_, "text": text},
                    timeout=1,
                )
            except Exception:
                pass
        threading.Thread(target=_post, daemon=True).start()

    # ── Sonic helpers ────────────────────────────────────────────────────────

    def _make_client(self) -> BedrockRuntimeClient:
        config = Config(
            endpoint_uri=f"https://bedrock-runtime.{REGION}.amazonaws.com",
            region=REGION,
            aws_credentials_identity_resolver=EnvironmentCredentialsResolver(),
        )
        return BedrockRuntimeClient(config=config)

    async def _send(self, payload: dict):
        chunk = InvokeModelWithBidirectionalStreamInputChunk(
            value=BidirectionalInputPayloadPart(bytes_=json.dumps(payload).encode())
        )
        await self.stream.input_stream.send(chunk)

    async def _start_sonic(self):
        client = self._make_client()
        self.stream = await client.invoke_model_with_bidirectional_stream(
            InvokeModelWithBidirectionalStreamOperationInput(model_id=MODEL_ID)
        )

        await self._send({"event": {"sessionStart": {
            "inferenceConfiguration": {"maxTokens": 1024, "topP": 0.9, "temperature": 0.7},
        }}})

        await self._send({"event": {"promptStart": {
            "promptName": self.prompt_name,
            "textOutputConfiguration": {"mediaType": "text/plain"},
            "audioOutputConfiguration": {
                "mediaType": "audio/lpcm",
                "sampleRateHertz": OUTPUT_SAMPLE_RATE,
                "sampleSizeBits": 16,
                "channelCount": 1,
                "voiceId": "matthew",
                "encoding": "base64",
                "audioType": "SPEECH",
            },
            "toolUseOutputConfiguration": {"mediaType": "application/json"},
            "toolConfiguration": {"tools": TOOLS},
        }}})

        # System prompt
        sys_id = str(uuid.uuid4())
        await self._send({"event": {"contentStart": {
            "promptName": self.prompt_name, "contentName": sys_id,
            "type": "TEXT", "interactive": False, "role": "SYSTEM",
            "textInputConfiguration": {"mediaType": "text/plain"},
        }}})
        await self._send({"event": {"textInput": {
            "promptName": self.prompt_name, "contentName": sys_id,
            "content": SYSTEM_PROMPT,
        }}})
        await self._send({"event": {"contentEnd": {
            "promptName": self.prompt_name, "contentName": sys_id,
        }}})

        # Open audio input stream
        await self._send({"event": {"contentStart": {
            "promptName": self.prompt_name,
            "contentName": self.audio_content_name,
            "type": "AUDIO", "interactive": True, "role": "USER",
            "audioInputConfiguration": {
                "mediaType": "audio/lpcm",
                "sampleRateHertz": INPUT_SAMPLE_RATE,
                "sampleSizeBits": 16, "channelCount": 1,
                "audioType": "SPEECH", "encoding": "base64",
            },
        }}})

    async def _end_sonic(self):
        try:
            await self._send({"event": {"contentEnd": {
                "promptName": self.prompt_name,
                "contentName": self.audio_content_name,
            }}})
            await self._send({"event": {"promptEnd": {"promptName": self.prompt_name}}})
            await self._send({"event": {"sessionEnd": {}}})
            await self.stream.input_stream.close()
        except Exception:
            pass

    # ── Tool dispatch → Nova Act ─────────────────────────────────────────────

    async def _call_tool(self, name: str, params: dict) -> dict:
        call_key = (name, json.dumps(params, sort_keys=True))
        now = time.monotonic()
        if (
            self._last_tool_call is not None
            and self._last_tool_call == call_key
            and self._last_tool_result is not None
            and (now - self._last_tool_ts) < self._DEDUP_WINDOW
        ):
            print(f"[Act] ⚠ Duplicate call skipped: {name}")
            self._log_event("thinking", f"Skipped duplicate {name} call (within {self._DEDUP_WINDOW}s window)")
            return self._last_tool_result
        try:
            result = await self.act.call(name, params)
            self._last_tool_call = call_key
            self._last_tool_result = result
            self._last_tool_ts = now
            return result
        except Exception as e:
            print(f"[Act] ✗ {name} error: {e}")
            return {"error": str(e)}

    async def _send_tool_result(self, tool_use_id: str, result: dict):
        cid = str(uuid.uuid4())
        await self._send({"event": {"contentStart": {
            "promptName": self.prompt_name, "contentName": cid,
            "interactive": False, "type": "TOOL", "role": "TOOL",
            "toolResultInputConfiguration": {
                "toolUseId": tool_use_id,
                "type": "TEXT",
                "textInputConfiguration": {"mediaType": "text/plain"},
            },
        }}})
        await self._send({"event": {"toolResult": {
            "promptName": self.prompt_name, "contentName": cid,
            "content": json.dumps(result),
        }}})
        await self._send({"event": {"contentEnd": {
            "promptName": self.prompt_name, "contentName": cid,
        }}})

    # ── Response processor ───────────────────────────────────────────────────

    async def _process_responses(self):
        try:
            while self.is_active:
                output = await self.stream.await_output()
                result = await output[1].receive()
                if not (result.value and result.value.bytes_):
                    continue

                data = json.loads(result.value.bytes_.decode())
                ev = data.get("event", {})

                if "contentStart" in ev:
                    self._text_buf = ""
                    self.role = ev["contentStart"].get("role")

                elif "textOutput" in ev:
                    text = ev["textOutput"]["content"]
                    label = "[Copilot]" if self.role == "ASSISTANT" else "[You]"
                    print(f"\n{label} {text}", end="", flush=True)
                    self._text_buf += text

                elif "toolUse" in ev:
                    # Store the tool call — execute when contentEnd type=TOOL arrives
                    self._pending_tool_name = ev["toolUse"]["toolName"]
                    self._pending_tool_use_id = ev["toolUse"]["toolUseId"]
                    self._pending_tool_content = ev["toolUse"].get("content", "{}")

                elif "contentEnd" in ev:
                    ce = ev["contentEnd"]
                    if ce.get("type") == "TOOL" and self._pending_tool_name:
                        # Execute the pending tool call
                        name = self._pending_tool_name
                        params = json.loads(self._pending_tool_content or "{}")
                        self._log_event("action", f"{name}  {json.dumps(params)}")
                        result_data = await self._call_tool(name, params)
                        if "error" in result_data:
                            self._log_event("error", result_data["error"])
                        else:
                            summary = json.dumps(result_data)
                            self._log_event("result", summary[:400] + ("…" if len(summary) > 400 else ""))
                        await self._send_tool_result(self._pending_tool_use_id, result_data)
                        self._pending_tool_name = None
                        self._pending_tool_use_id = None
                        self._pending_tool_content = None
                    else:
                        # Text content ended — flush to debug pane
                        if self._text_buf.strip():
                            ev_type = "thinking" if self.role == "ASSISTANT" else "speech"
                            self._log_event(ev_type, self._text_buf.strip())
                        self._text_buf = ""

                elif "audioOutput" in ev:
                    audio_bytes = base64.b64decode(ev["audioOutput"]["content"])
                    await self.audio_queue.put(audio_bytes)

        except Exception as e:
            if self.is_active:
                print(f"\n[Sonic] Error: {e}")
                self._log_event("error", str(e))

    # ── Audio I/O ────────────────────────────────────────────────────────────

    async def _play_audio(self):
        p = pyaudio.PyAudio()
        out = p.open(format=FORMAT, channels=CHANNELS, rate=OUTPUT_SAMPLE_RATE, output=True)
        try:
            while self.is_active:
                audio = await self.audio_queue.get()
                out.write(audio)
                self._last_audio_out_ts = time.monotonic()
        finally:
            out.stop_stream()
            out.close()
            p.terminate()

    async def _capture_audio(self):
        p = pyaudio.PyAudio()
        inp = p.open(
            format=FORMAT, channels=CHANNELS, rate=INPUT_SAMPLE_RATE,
            input=True, frames_per_buffer=CHUNK_SIZE,
        )
        try:
            while self.is_active:
                data = inp.read(CHUNK_SIZE, exception_on_overflow=False)
                # Suppress mic during and briefly after Sonic's audio to prevent
                # acoustic echo triggering false barge-in interruptions
                since_last_out = time.monotonic() - self._last_audio_out_ts
                if since_last_out >= self._ECHO_COOLDOWN:
                    blob = base64.b64encode(data).decode()
                    await self._send({"event": {"audioInput": {
                        "promptName": self.prompt_name,
                        "contentName": self.audio_content_name,
                        "content": blob,
                    }}})
                await asyncio.sleep(0.001)
        finally:
            inp.stop_stream()
            inp.close()
            p.terminate()
            await self._end_sonic()

    # ── Main ─────────────────────────────────────────────────────────────────

    async def run(self):
        print("╔══════════════════════════════════════════════════════╗")
        print("║     Planet Fitness Front Desk Copilot                 ║")
        print("╚══════════════════════════════════════════════════════╝")
        print(f"  Portal : {PORTAL_URL}")
        print(f"  Voice  : Nova Sonic ({MODEL_ID})")
        print(f"  Browser: Nova Act")
        print("\n  Speak to the copilot. Press Enter to end the session.\n")

        self.act.start()
        try:
            self.is_active = True
            await self._start_sonic()
            print("[Ready] Copilot is listening...\n")

            tasks = [
                asyncio.create_task(self._process_responses()),
                asyncio.create_task(self._play_audio()),
                asyncio.create_task(self._capture_audio()),
            ]

            # Block until Enter is pressed
            await asyncio.get_event_loop().run_in_executor(None, input)

            self.is_active = False
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.act.stop()

        print("\n[Done] Session ended.")


def main():
    asyncio.run(PFCopilot().run())


if __name__ == "__main__":
    main()
