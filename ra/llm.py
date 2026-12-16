"""LLM wrapper. Providers: Gemini (free tier, default) or Anthropic Claude.
All agents call only complete() and complete_json(), so adding a provider means editing this file only."""
import base64
import json
import os
import re
import threading
import time
from pathlib import Path

import requests


def _load_env_file():
    """Reads KEY=value lines from a .env file in the project folder (next to app.py). No extra package needed."""
    f = Path(__file__).resolve().parent.parent / ".env"
    if not f.is_file():
        return
    for line in f.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
        if k and v:
            os.environ[k] = v          # the .env file wins over stale values in the terminal


_load_env_file()

MODELS = {"gemini": os.getenv("RA_MODEL_GEMINI", "gemini-2.5-flash"),
          "groq": os.getenv("RA_MODEL_GROQ", "openai/gpt-oss-120b"),
          "openrouter": os.getenv("RA_MODEL_OPENROUTER", "meta-llama/llama-3.3-70b-instruct:free"),
          "claude": os.getenv("RA_MODEL_CLAUDE", "claude-sonnet-5-5")}
_ENV_KEYS = {"gemini": os.getenv("GEMINI_API_KEY", ""), "groq": os.getenv("GROQ_API_KEY", ""),
             "openrouter": os.getenv("OPENROUTER_API_KEY", ""), "claude": os.getenv("ANTHROPIC_API_KEY", "")}
MIN_GAP = 3.0          # seconds between calls, keeps us under free-tier per-minute limits


VISION_MODELS = {"gemini": "", "claude": "",   # empty = reuse the main model (both are multimodal)
                 "groq": os.getenv("RA_VISION_GROQ", "meta-llama/llama-4-scout-17b-16e-instruct"),
                 "openrouter": os.getenv("RA_VISION_OPENROUTER", "meta-llama/llama-3.2-11b-vision-instruct:free")}


class _State(threading.local):
    """Per-session settings. Streamlit runs each user's script in its own thread, so a deployed app
    never mixes one user's API key, provider or model with another's."""
    def __init__(self):
        self.provider = os.getenv("RA_PROVIDER", "groq")
        self.models = dict(MODELS)
        self.vision = dict(VISION_MODELS)
        self.keys = dict(_ENV_KEYS)
        self.last = 0.0


_S = _State()


def configure(provider=None, api_key=None, model=None, vision_model=None):
    if provider:
        _S.provider = provider
    if api_key:
        _S.keys[_S.provider] = api_key
    if model:
        _S.models[_S.provider] = model
    if vision_model is not None:
        _S.vision[_S.provider] = vision_model


def _throttle():
    if _S.provider != "claude":
        wait = MIN_GAP - (time.time() - _S.last)
        if wait > 0:
            time.sleep(wait)
    _S.last = time.time()


def _gemini(system, prompt, max_tokens, json_mode):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{_S.models['gemini']}:generateContent")
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2}}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    for attempt in range(5):
        _throttle()
        r = requests.post(url, json=body, headers={"x-goog-api-key": _S.keys["gemini"]}, timeout=120)
        if r.status_code in (429, 500, 503):          # rate limited or busy: back off and retry
            time.sleep(10 * (attempt + 1))
            continue
        if not r.ok:
            hint = {400: "Bad request or invalid API key.", 403: "Key not allowed or wrong key.",
                    404: "Model name not found. Change the Model box in the sidebar."}.get(r.status_code, "")
            raise RuntimeError(f"Gemini error {r.status_code}. {hint} Details: {r.text[:400]}")
        parts = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)
    raise RuntimeError("Gemini kept rate-limiting. Lower results per query or wait a minute.")


ENDPOINTS = {"groq": "https://api.groq.com/openai/v1/chat/completions",
             "openrouter": "https://openrouter.ai/api/v1/chat/completions"}


def _openai_compat(system, prompt, max_tokens):
    """Groq and OpenRouter share the OpenAI chat format. No forced JSON mode (it rejects lists);
    complete_json() parses and retries instead."""
    model = _S.models[_S.provider]
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    if "gpt-oss" in model:      # reasoning model: keep thinking short so it cannot eat the whole token budget
        body["reasoning_effort"] = "low"
        body["max_tokens"] = max_tokens + 2000
    for attempt in range(5):
        _throttle()
        r = requests.post(ENDPOINTS[_S.provider], json=body, timeout=120,
                          headers={"Authorization": f"Bearer {_S.keys[_S.provider]}"})
        if r.status_code in (429, 500, 503):
            time.sleep(10 * (attempt + 1))
            continue
        if not r.ok:
            raise RuntimeError(f"{_S.provider} error {r.status_code}. Details: {r.text[:400]}")
        return r.json()["choices"][0]["message"].get("content") or ""
    raise RuntimeError(f"{_S.provider} kept rate-limiting. Lower results per query or wait a minute.")


def _claude(system, prompt, max_tokens):
    import anthropic
    client = anthropic.Anthropic(api_key=_S.keys["claude"] or None)
    r = client.messages.create(model=_S.models["claude"], max_tokens=max_tokens, system=system,
                               messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")


def complete(system: str, prompt: str, max_tokens: int = 3000, json_mode: bool = False) -> str:
    if _S.provider == "gemini":
        return _gemini(system, prompt, max_tokens, json_mode)
    if _S.provider in ENDPOINTS:
        return _openai_compat(system, prompt, max_tokens)
    return _claude(system, prompt, max_tokens)


def _parse(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
        if m:
            return json.loads(m.group(1))
        raise


def complete_json(system: str, prompt: str, max_tokens: int = 3000, retries: int = 2):
    """Ask for JSON; if the model returns something unparseable, retry with a stricter nudge."""
    nudge = ""
    for attempt in range(retries + 1):
        text = complete(system + "\nReturn ONLY valid JSON, no commentary." + nudge,
                        prompt, max_tokens, json_mode=True)
        try:
            return _parse(text)
        except json.JSONDecodeError:
            nudge = "\nYour previous reply was not valid JSON. Reply with strictly valid JSON only."
    raise ValueError("Model did not return valid JSON after retries.")


def vision(prompt: str, png: bytes, system: str = "", max_tokens: int = 700) -> str:
    """Send one image plus a prompt to a vision-language model. Raises on failure."""
    b64 = base64.b64encode(png).decode()
    vm = _S.vision.get(_S.provider) or _S.models[_S.provider]
    _throttle()
    if _S.provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{vm}:generateContent"
        body = {"systemInstruction": {"parts": [{"text": system or "You are a careful figure reviewer."}]},
                "contents": [{"role": "user", "parts": [{"text": prompt},
                                                         {"inlineData": {"mimeType": "image/png", "data": b64}}]}],
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.1}}
        r = requests.post(url, json=body, headers={"x-goog-api-key": _S.keys["gemini"]}, timeout=120)
        if not r.ok:
            raise RuntimeError(f"vision error {r.status_code}: {r.text[:200]}")
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
    if _S.provider == "claude":
        import anthropic
        client = anthropic.Anthropic(api_key=_S.keys["claude"] or None)
        r = client.messages.create(model=vm, max_tokens=max_tokens, system=system or "You review figures.",
                                   messages=[{"role": "user", "content": [
                                       {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                                       {"type": "text", "text": prompt}]}])
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
    body = {"model": vm, "max_tokens": max_tokens, "temperature": 0.1,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": (system + "\n" if system else "") + prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}}]}]}
    r = requests.post(ENDPOINTS[_S.provider], json=body, timeout=120,
                      headers={"Authorization": f"Bearer {_S.keys[_S.provider]}"})
    if not r.ok:
        raise RuntimeError(f"vision error {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"]


def vision_json(prompt: str, png: bytes, system: str = ""):
    return _parse(vision(prompt + "\nReturn ONLY valid JSON.", png, system))