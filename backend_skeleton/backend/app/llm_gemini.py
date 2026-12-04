import json
import urllib.request

from app.config import settings

DEFAULT_MODEL = "gemini-2.5-flash"


def generate_json(system, user, timeout=30, key=None, model=None):
    """One Gemini call that returns the model's JSON text. Raises on any failure."""
    key = key or settings.GEMINI_API_KEY
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    model = model or settings.AI_MODEL
    if not str(model).startswith("gemini"):
        model = DEFAULT_MODEL
    url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data["candidates"][0]["content"]["parts"][0]["text"]
