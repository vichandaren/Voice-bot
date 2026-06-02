"""
Token Server + UI Host + File Upload
Run: uvicorn server:app --reload --port 8000
"""

import os
import io
import json
import asyncio
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from dotenv import load_dotenv
from livekit import api

load_dotenv()


# ============================================================
# Shared data folder — agent reads files from here
# ============================================================
DATA_DIR = Path("./session_data")
DATA_DIR.mkdir(exist_ok=True)


app = FastAPI(title="Voice Bot with File Chat")
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "livekit_configured": bool(
            os.getenv("LIVEKIT_URL")
            and os.getenv("LIVEKIT_API_KEY")
            and os.getenv("LIVEKIT_API_SECRET")
        ),
    }


# ============================================================
# File parsing
# ============================================================
def parse_file(filename: str, content: bytes) -> str:
    """Extract text from various file formats."""
    ext = Path(filename).suffix.lower()

    if ext in {".txt", ".md", ".json"}:
        return content.decode("utf-8", errors="ignore")

    if ext == ".csv":
        import pandas as pd
        df = pd.read_csv(io.BytesIO(content))
        return _df_to_text(df, filename)

    if ext == ".tsv":
        import pandas as pd
        df = pd.read_csv(io.BytesIO(content), sep="\t")
        return _df_to_text(df, filename)

    if ext in {".xlsx", ".xls"}:
        import pandas as pd
        # Read all sheets
        xls = pd.ExcelFile(io.BytesIO(content))
        out = []
        for sheet in xls.sheet_names:
            df = pd.read_excel(xls, sheet_name=sheet)
            out.append(f"--- Sheet: {sheet} ---\n{_df_to_text(df, filename)}")
        return "\n\n".join(out)

    if ext == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(content))
            return "\n\n".join(p.extract_text() or "" for p in reader.pages)
        except ImportError:
            return f"(PDF support requires `pip install pypdf`. File: {filename})"

    raise ValueError(f"Unsupported file type: {ext}")


def _df_to_text(df, filename: str) -> str:
    """Convert a DataFrame into a natural text representation."""
    summary = [
        f"File: {filename}",
        f"Rows: {len(df)}, Columns: {len(df.columns)}",
        f"Column names: {', '.join(str(c) for c in df.columns)}",
        "",
        "First 50 rows:",
        df.head(50).to_string(index=False),
    ]

    # Add basic stats for numeric columns
    numeric = df.select_dtypes(include="number")
    if not numeric.empty:
        summary.append("\nNumeric column statistics:")
        summary.append(numeric.describe().to_string())

    # Mention if there's more data not shown
    if len(df) > 50:
        summary.append(f"\n... ({len(df) - 50} more rows not shown above) ...")

    return "\n".join(summary)


# ============================================================
# Upload endpoint — saves file context for a room
# ============================================================
class UploadResponse(BaseModel):
    success: bool
    filename: str
    preview: str
    chars: int


@app.post("/api/upload", response_model=UploadResponse)
async def upload(
    file: UploadFile = File(...),
    room_name: str = Form("voice-room"),
):
    """Upload a file. Agent will load it as context for the room."""
    content = await file.read()

    # Limit to ~5MB to avoid huge prompts
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "File too large (max 5MB)")

    try:
        text = parse_file(file.filename, content)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Failed to parse file: {e}")

    # Truncate if too long for LLM context (~50k chars ≈ 12k tokens)
    if len(text) > 50_000:
        text = text[:50_000] + "\n\n[... content truncated ...]"

    # Save to disk so agent worker can read it
    safe_room = "".join(c for c in room_name if c.isalnum() or c in "-_")
    file_path = DATA_DIR / f"{safe_room}.json"
    file_path.write_text(json.dumps({
        "filename": file.filename,
        "content": text,
    }), encoding="utf-8")

    preview = text[:200] + ("..." if len(text) > 200 else "")
    return UploadResponse(
        success=True,
        filename=file.filename,
        preview=preview,
        chars=len(text),
    )


@app.delete("/api/upload")
async def clear_upload(room_name: str = "voice-room"):
    """Remove the file context for a room."""
    safe_room = "".join(c for c in room_name if c.isalnum() or c in "-_")
    file_path = DATA_DIR / f"{safe_room}.json"
    if file_path.exists():
        file_path.unlink()
    return {"success": True}


# ============================================================
# LiveKit token endpoint (same as before)
# ============================================================
class JoinRequest(BaseModel):
    room_name: str = "voice-room"
    identity: str = "user"


class JoinResponse(BaseModel):
    url: str
    token: str
    room_name: str


@app.post("/api/join", response_model=JoinResponse)
async def join(req: JoinRequest):
    api_key = os.getenv("LIVEKIT_API_KEY")
    api_secret = os.getenv("LIVEKIT_API_SECRET")
    livekit_url = os.getenv("LIVEKIT_URL")

    if not all([api_key, api_secret, livekit_url]):
        raise HTTPException(500, "LiveKit credentials missing in .env")

    token = (
        api.AccessToken(api_key, api_secret)
        .with_identity(req.identity)
        .with_name(req.identity)
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=req.room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .with_ttl(timedelta(hours=2))
        .to_jwt()
    )

    return JoinResponse(url=livekit_url, token=token, room_name=req.room_name)
