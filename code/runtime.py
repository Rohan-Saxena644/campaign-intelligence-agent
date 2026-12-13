import base64
import hashlib
import json
import os
import random
import sqlite3
import time
from decimal import Decimal
from pathlib import Path

import httpx
from dotenv import dotenv_values

from evidence import DATA, ROOT

RUNS = ROOT / ".runs"
MODELS = {"groq": "openai/gpt-oss-120b", "gemini": "gemini-3.1-flash-lite"}


def encode(obj):
    def number(value):
        if isinstance(value, Decimal):
            return int(value) if value == int(value) else float(value)
        raise TypeError(type(value))
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False, default=number)


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def version(sample):
    files = [*Path(__file__).parent.glob("*.py"), *DATA.glob("*.sqlite"),
             *DATA.glob("campaign_briefs/*.md"), *DATA.glob("media/*/*"),
             DATA / ("sample_marketing_requests.csv" if sample else "marketing_requests.csv")]
    return digest([(f.name, hashlib.sha256(f.read_bytes()).hexdigest()) for f in sorted(files)])


class Runtime:
    """Single worker. Persist reservations before network I/O, including aborted calls."""
    def __init__(self, directory=RUNS, max_calls=12):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "state.sqlite")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS calls (
                id INTEGER PRIMARY KEY, started REAL, model TEXT, case_id TEXT, tokens INTEGER, info TEXT);
        """)
        self.config = {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}
        self.remaining = max_calls
        self.calls = []
        self.blocked = set()
        self.begin_case()

    def begin_case(self):
        self.deadline = time.monotonic() + 360
        self.case_calls = 0

    def get(self, key):
        row = self.db.execute("SELECT data FROM cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        try:
            saved = json.loads(row[0])
            if "checksum" in saved:
                if digest([key, saved["value"]]) != saved["checksum"]:
                    return None
                return saved["value"]
            # Legacy checkpoints are validated against release evidence by main.
            return saved
        except (KeyError, ValueError, TypeError):
            return None

    def put(self, key, result):
        with self.db:
            data = dict(value=result, checksum=digest([key, result]))
            self.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?)", (key, encode(data)))

    def model(self, provider):
        return self.config.get(provider.upper() + "_MODEL") or MODELS[provider]

    def reserve(self, provider, case_id, estimate):
        if self.remaining <= 0 or self.case_calls >= 12:
            raise RuntimeError("invocation call budget exhausted")
        prefix = provider.upper() + "_"
        model = self.model(provider)
        rpm, tpm, rpd, tpd = (int(self.config.get(prefix + k, default)) for k, default in
                              zip(("RPM", "TPM", "RPD", "TPD"), (6, 7000, 30, 40000)))
        if min(rpm, tpm, rpd, tpd) <= 0 or estimate > tpm:
            raise ValueError("request exceeds local token limit")
        while True:
            if time.monotonic() + 35 > self.deadline:
                raise RuntimeError("case deadline reached")
            now = time.time()
            self.db.execute("BEGIN IMMEDIATE")
            rows = self.db.execute(
                "SELECT started,tokens FROM calls WHERE model=? AND started>? ORDER BY started",
                (model, now - 86400)).fetchall()
            if len(rows) >= rpd or sum(t for _, t in rows) + estimate > tpd:
                self.db.rollback()
                raise RuntimeError("local daily quota reached")
            if provider in self.blocked:
                self.db.rollback()
                raise RuntimeError(f"{provider} unavailable for this run")
            recent = [(s, t) for s, t in rows if s > now - 60]
            if len(recent) < rpm and sum(t for _, t in recent) + estimate <= tpm:
                cursor = self.db.execute("INSERT INTO calls VALUES(NULL,?,?,?,?,NULL)",
                                         (now, model, case_id, estimate))
                self.db.commit()
                self.remaining -= 1
                self.case_calls += 1
                return cursor.lastrowid
            self.db.rollback()
            time.sleep(min(max(0.1, 60 + recent[0][0] - now), max(0, self.deadline-time.monotonic())))

    def generate(self, provider, case_id, system, prompt, limit=720, images=(), schema=None):
        key = self.config.get(provider.upper() + "_API_KEY")
        if not key:
            raise RuntimeError(f"missing {provider} credentials")
        model = self.model(provider)
        if len(prompt) > 15000 or len(images) > 8:
            raise ValueError("tool context too large")
        if provider == "groq":
            if images:
                raise ValueError("vision requires Gemini")
            url = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": "Bearer " + key}
            body = dict(model=model, messages=[dict(role="system", content=system),
                                               dict(role="user", content=prompt)],
                        max_completion_tokens=limit, temperature=0)
            if schema:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "tools", "strict": True, "schema": schema}}
            if "gpt-oss" in model:
                body["reasoning_effort"] = "low"
        else:
            if not model.replace(".", "").replace("-", "").isalnum():
                raise ValueError("invalid model")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            headers = {"x-goog-api-key": key}
            parts = [{"text": prompt}]
            for image in images:
                parts.append({"inlineData": {"mimeType": "image/jpeg",
                                             "data": base64.b64encode(image).decode()}})
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"parts": parts}],
                    "generationConfig": {"temperature": 0, "maxOutputTokens": limit,
                                         "responseMimeType": "application/json"}}
            if schema:
                body["generationConfig"]["responseJsonSchema"] = schema
        estimate = 100 + len((prompt + system + encode(schema)).encode()) // 3 + limit + len(images) * 1600
        for attempt in range(2):
            ident = self.reserve(provider, case_id, estimate)
            start = time.monotonic()
            info = dict(id=ident, provider=provider, model=model, attempt=attempt, status="network",
                        modality="vision" if images else "text", prompt_hash=digest(system))
            retry_after = 0
            retryable = True
            try:
                response = httpx.post(url, headers=headers, json=body, timeout=35)
                info["status"] = response.status_code
                info["limits"] = {k: v for k, v in response.headers.items() if "ratelimit" in k}
                if response.is_success:
                    data = response.json()
                    usage = data.get("usage", data.get("usageMetadata", {}))
                    total = usage.get("total_tokens", usage.get("totalTokenCount"))
                    inputs = usage.get("prompt_tokens", usage.get("promptTokenCount"))
                    info.update(input=inputs, total=total, output=total - inputs if
                                total is not None and inputs is not None else None)
                    if provider == "groq":
                        return data["choices"][0]["message"].get("content") or ""
                    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    return "".join(x.get("text", "") for x in parts if not x.get("thought"))
                retryable = response.status_code in (429, 500, 502, 503, 504)
                if response.status_code == 429:
                    delay = response.headers.get("retry-after", "")
                    daily = any(t in response.text.lower() for t in ("perday", "per_day", "per day", "daily", "tpd", "rpd"))
                    if daily or not delay.replace(".", "", 1).isdigit():
                        retryable = False
                        info["daily"] = daily
                    else:
                        retry_after = float(delay)
            except httpx.TransportError:
                pass
            finally:
                info["seconds"] = round(time.monotonic() - start, 3)
                self.calls.append(info)
                with self.db:
                    self.db.execute("UPDATE calls SET tokens=?,info=? WHERE id=?",
                                    (info.get("total") or estimate, encode(info), ident))
            if not retryable or attempt or retry_after > 60:
                if info["status"] in (401,403,429,"network") or retry_after > 60:
                    self.blocked.add(provider)
                raise RuntimeError(f"{provider} failed ({info['status']}). Usage saved, resume later.")
            time.sleep(max(retry_after, 2 ** attempt + random.random()))
