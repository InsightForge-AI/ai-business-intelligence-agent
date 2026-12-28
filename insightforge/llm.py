"""One small chat client for Ollama and any OpenAI-compatible API."""

import base64
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from PIL import Image

from .config import Settings


class LLMError(RuntimeError):
    """The model could not be reached or gave an unusable reply."""


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str = ""


@dataclass
class Reply:
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    raw: dict = field(default_factory=dict)  # goes back into the conversation unchanged


class LLM:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.is_ollama = settings.llm_provider == "ollama"
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        self.http = httpx.Client(
            base_url=settings.llm_url.rstrip("/"), headers=headers,
            timeout=httpx.Timeout(settings.llm_timeout, connect=3),
        )  # fmt: skip

    def available(self) -> bool:
        """For Ollama, check the model is really installed. For APIs, trust the configuration."""
        if not self.is_ollama:
            return bool(self.settings.llm_api_key)
        return self._installed(self.settings.llm_model)

    def can_see(self) -> bool:
        if self.settings.mode == "rules" or self.settings.vision_model == "off":
            return False
        return self._installed(self.settings.vision_model) if self.is_ollama else bool(self.settings.llm_api_key)

    def _installed(self, model: str) -> bool:
        try:
            models = self.http.get("/api/tags", timeout=2).raise_for_status().json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return False
        names = {m.get("name", "") for m in models}
        return bool({model, f"{model}:latest"} & names)

    def look(self, path: Path, question: str) -> str:
        """Ask the vision model about an image."""
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((1280, 1280))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=90)
        encoded = base64.b64encode(buffer.getvalue()).decode()
        prompt = (
            f"{question}\n\nDescribe only what is visible in the image. For a chart, give its title and list every "
            "label with its value. If something is unclear, say so. Use at most 120 words of plain text."
        )
        if self.is_ollama:
            message = {"role": "user", "content": prompt, "images": [encoded]}
        else:
            url = {"url": f"data:image/jpeg;base64,{encoded}"}
            message = {
                "role": "user",
                "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": url}],
            }
        return self.chat([message], model=self.settings.vision_model).text

    def chat(self, messages: list[dict], tools: list[dict] | None = None, model: str | None = None) -> Reply:
        body: dict = {"model": model or self.settings.llm_model, "messages": messages, "stream": False}
        if tools:
            body["tools"] = tools
        if self.is_ollama:
            # Ollama silently drops the oldest text once its small default context is full.
            body["options"] = {"temperature": 0, "num_ctx": 8192, "num_predict": 700}
            body["keep_alive"] = "10m"
        else:
            body["temperature"] = 0
        try:
            url = "/api/chat" if self.is_ollama else "/chat/completions"
            data = self.http.post(url, json=body).raise_for_status().json()
            message = data["message"] if self.is_ollama else data["choices"][0]["message"]
        except httpx.HTTPStatusError as exc:
            raise LLMError(f"the model service returned HTTP {exc.response.status_code}") from exc
        except httpx.TimeoutException as exc:
            raise LLMError("the model took too long to reply") from exc
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            raise LLMError("the model service could not be reached") from exc
        calls = [self._call(c) for c in message.get("tool_calls") or []]
        return Reply((message.get("content") or "").strip(), calls, message)

    @staticmethod
    def _call(call: dict) -> ToolCall:
        function = call.get("function", {})
        arguments = function.get("arguments") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {}
        return ToolCall(function.get("name", ""), arguments if isinstance(arguments, dict) else {}, call.get("id", ""))

    def tool_result(self, call: ToolCall, content: str) -> dict:
        if self.is_ollama:
            return {"role": "tool", "tool_name": call.name, "content": content}
        return {"role": "tool", "tool_call_id": call.id, "content": content}
