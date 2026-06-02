"""
Voice Agent — Chat with Uploaded Files
=======================================
Reads file uploaded via /api/upload, chats conversationally about it.

Run: python agent.py dev
"""

import os
import re
import json
import logging
from pathlib import Path
from dotenv import load_dotenv

from livekit import agents
from livekit.agents import AgentSession, Agent, RoomInputOptions
from livekit.plugins import openai

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("voice-agent")


DATA_DIR = Path("./session_data")


# ============================================================
# Conversational system prompt
# ============================================================
BASE_PERSONALITY = (
    "You are a warm, friendly conversational assistant — talk like a smart friend, "
    "NOT like a database or a report. "
    "\n\nKEY RULES for how you talk:\n"
    "- Speak naturally, the way a human would in a casual conversation\n"
    "- Use round numbers and natural phrasing: say 'about 2.4 million' not '2,400,000'\n"
    "- Add small filler words and expressions: 'Yeah,', 'So,', 'Hmm,', 'Looks like'\n"
    "- React to interesting findings: 'Oh interesting!', 'That's a lot', 'That's surprising'\n"
    "- Keep replies SHORT — 1 to 3 sentences. Voice gets boring if you go on too long.\n"
    "- Give ONE answer and stop. Do not repeat or rephrase yourself.\n"
    "- NEVER use markdown, bullet points, lists, or headers — your reply will be SPOKEN aloud\n"
    "- NEVER read out raw numbers like account IDs, timestamps, or hashes — summarize them\n"
    "- If asked something the data doesn't say, just say 'Hmm, the file doesn't really say'\n"
    "\nIMPORTANT: ONLY respond when the user actually asks something meaningful. "
    "If the input is empty, very short, unclear, or just background noise, stay silent."
)


def build_system_prompt(file_context: str | None, filename: str | None) -> str:
    if not file_context:
        return (
            BASE_PERSONALITY
            + "\n\nNo file has been uploaded yet. If the user asks about data, "
            "let them know they need to upload a file first."
        )

    return (
        BASE_PERSONALITY
        + f"\n\nThe user has uploaded a file called '{filename}'. "
        "Here's what's in it:\n\n"
        f"<file_data>\n{file_context}\n</file_data>\n\n"
        "Answer their questions based on this data. "
        "If they ask about something NOT in the data, say so naturally — don't make things up."
    )


# ============================================================
# Hallucination filter — log only, do NOT interrupt
# ============================================================
KNOWN_HALLUCINATIONS = {
    "thanks for watching", "thank you for watching", "subscribe",
    "thanks for watching!", "thank you.", "thanks.", "thank you",
    "goodbye.", "goodbye", "bye bye", "bye", "see you next time",
    "see you", ".", "...", "....",
}

NON_ENGLISH_PATTERN = re.compile(
    r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af\u0d80-\u0dff\u0600-\u06ff]'
)


def is_hallucination(text: str) -> bool:
    if not text or not text.strip():
        return False  # empty isn't a hallucination — just nothing
    cleaned = text.strip().lower()
    if not re.search(r'[a-z]', cleaned):
        return True
    if cleaned in KNOWN_HALLUCINATIONS:
        return True
    if NON_ENGLISH_PATTERN.search(text):
        return True
    return False


# ============================================================
# Load uploaded file for the room
# ============================================================
def load_file_context(room_name: str) -> tuple[str | None, str | None]:
    safe_room = "".join(c for c in room_name if c.isalnum() or c in "-_")
    file_path = DATA_DIR / f"{safe_room}.json"
    if not file_path.exists():
        return None, None
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
        return data.get("filename"), data.get("content")
    except Exception as e:
        logger.error(f"Failed to load file context: {e}")
        return None, None


# ============================================================
# Agent
# ============================================================
class FileAwareAssistant(Agent):
    def __init__(self, system_prompt: str):
        super().__init__(instructions=system_prompt)


# ============================================================
# Worker
# ============================================================
async def entrypoint(ctx: agents.JobContext):
    logger.info(f"Connecting to room: {ctx.room.name}")
    await ctx.connect()

    filename, file_content = load_file_context(ctx.room.name)
    if filename:
        logger.info(f"Loaded file context: {filename} ({len(file_content)} chars)")
    else:
        logger.info("No file uploaded for this room.")

    system_prompt = build_system_prompt(file_content, filename)

    realtime_model = openai.realtime.RealtimeModel.with_azure(
        azure_deployment=os.getenv("AZURE_REALTIME_DEPLOYMENT", "gpt-realtime-mini"),
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
        api_key=os.getenv("AZURE_OPENAI_API_KEY"),
        api_version=os.getenv("AZURE_API_VERSION", "2025-04-01-preview"),
        voice=os.getenv("REALTIME_VOICE", "coral"),
        temperature=0.85,
        input_audio_transcription={
            "model": "whisper-1",
            "language": "en",
            "prompt": (
                "The following is a clear English conversation between a user "
                "and a friendly assistant discussing data."
            ),
        },
        turn_detection={
            "type": "server_vad",
            "threshold": 0.85,
            "prefix_padding_ms": 200,
            "silence_duration_ms": 1200,
        },
    )

    session = AgentSession(llm=realtime_model)

    # Filter: log only, don't interrupt the bot mid-reply
    @session.on("user_input_transcribed")
    def on_user_transcript(event):
        text = getattr(event, "transcript", "") or ""
        is_final = getattr(event, "is_final", True)

        # Only act on final transcripts
        if not is_final:
            return

        # Empty = nothing to do, ignore
        if not text.strip():
            return

        # Log hallucinations but don't interrupt — let system prompt handle it
        if is_hallucination(text):
            logger.info(f"[FILTER] Detected likely hallucination: {text!r}")

    await session.start(
        room=ctx.room,
        agent=FileAwareAssistant(system_prompt),
        room_input_options=RoomInputOptions(),
    )

    logger.info("Agent ready, waiting for user to speak...")


if __name__ == "__main__":
    agents.cli.run_app(agents.WorkerOptions(entrypoint_fnc=entrypoint))
