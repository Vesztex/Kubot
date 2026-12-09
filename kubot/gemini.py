"""Google native REST adapter; public model IDs include the API mode.

No SDK retries or automatic tool execution. Only Google's fixed origins receive
the key. Tools continue through KuBot's registry and governed request wrapper.
"""

import base64
import copy
import json
import math
import os
import re
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx

DEVELOPER_ORIGIN = "https://generativelanguage.googleapis.com/v1beta/"
CLOUD_ORIGIN = "https://aiplatform.googleapis.com/v1/"
PRICE_SOURCES = {
    "cloud": "https://cloud.google.com/model-garden/pricing",
    "developer": "https://aistudio.google.com/docs/pricing",
}
# Standard online text/image rates checked 2026-12-03, USD / 1M tokens.
# No built-in Google grounding, audio, explicit cache writes or batch requests.
MODELS = {
    "gemini-3.8-flash": ("Gemini 3.8 Flash", "1.5", "7.5", 1048576, 65536),
    "gemini-3.5-flash-lite": ("Gemini 3.5 Flash-Lite", "0.30", "2.50", 1048576, 65536),
    "gemini-4-hydrogen": ("Gemini 4 Hydrogen", "1.50", "7.50", 1048576, 65536),
    "gemini-embedding-001": ("Gemini Embedding", "0.15", "0", 2048, 0),
}


def default_mode(environ=None):
    env = os.environ if environ is None else environ
    mode = env.get("GEMINI_API_MODE", "cloud").strip().lower()
    if mode not in {"cloud", "developer"}:
        raise ValueError("GEMINI_API_MODE must be cloud or developer")
    return mode


def split_gemini_model(model):
    mode, sep, name = model.partition("/")
    if not sep:
        mode, name = default_mode(), model
    if mode not in {"cloud", "developer"} or name not in MODELS:
        raise ValueError("Gemini 模型或 API 模式尚未驗證")
    return mode, name


def canonical_model(model):
    mode, name = split_gemini_model(model)
    return f"{mode}/{name}"


def catalog(environ=None):
    env = os.environ if environ is None else environ
    location = env.get("GOOGLE_CLOUD_LOCATION", "global").strip() or "global"
    parts = {"models": {}, "embeddings/models": {}}
    for mode in ("cloud", "developer"):
        for model, (label, prompt, completion, context, output) in MODELS.items():
            if model == "gemini-3.8-flash" and date.today() < date(2027, 1, 1):
                prompt, completion = "0.75", "3.75"
            multiplier = (
                Decimal("1.1")
                if mode == "cloud" and location != "global" and output
                else Decimal(1)
            )
            price = {
                "prompt": str(Decimal(prompt) * multiplier / 1000000),
                "completion": str(Decimal(completion) * multiplier / 1000000),
            }
            key = f"{mode}/{model}"
            embedding = output == 0
            parts["embeddings/models" if embedding else "models"][key] = {
                "id": key,
                "name": f"{label} · {'Google Cloud' if mode == 'cloud' else 'AI Studio'}",
                "context_length": context,
                "output_limit": output,
                "pricing": price,
                "architecture": {
                    "input_modalities": ["text"] if embedding else ["text", "image"],
                    "output_modalities": ["embedding"] if embedding else ["text"],
                },
                "supported_parameters": []
                if embedding
                else ["tools", "response_format"],
                "api_mode": mode,
                "price_source": PRICE_SOURCES[mode],
                "price_checked": "2026-12-03",
                "capability_source": "google_documentation",
                "capability_verified": False,
            }
    return parts


class GeminiError(RuntimeError):
    def __init__(self, response):
        super().__init__(f"Google Gemini request failed (HTTP {response.status_code})")
        self.status_code, self.response = response.status_code, response
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get("error", {}) if isinstance(body, dict) else {}
        self.body = {
            "error": {
                "code": error.get("status", "GOOGLE_API_ERROR"),
                "message": error.get("message", "Google API request failed"),
            }
        }


class GeminiConfigurationError(ValueError):
    status_code = 400  # local validation: no inference was dispatched

    def __init__(self, message):
        super().__init__(message)
        self.body = {"error": {"code": "GEMINI_CONFIG", "message": message}}


def _content_parts(content):
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    parts = []
    for item in content:
        if item.get("type") == "text":
            parts.append({"text": item["text"]})
        elif item.get("type") == "image_url":
            image = item["image_url"]
            url = image if isinstance(image, str) else image["url"]
            match = re.fullmatch(
                r"data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\r\n]+)", url
            )
            if not match:
                raise ValueError("Gemini 圖片須由 KuBot 下載後以 inline data 傳送")
            base64.b64decode(match[2], validate=True)
            parts.append({"inlineData": {"mimeType": match[1], "data": match[2]}})
        else:
            raise ValueError("Gemini 不支援此訊息內容類型")
    return parts


def chat_payload(kwargs):
    contents, system, calls = [], [], {}
    for message in kwargs.get("messages", []):
        role = message["role"]
        if role in {"system", "developer"}:
            system.extend(_content_parts(message.get("content")))
            continue
        if role == "tool":
            call = calls.get(message.get("tool_call_id"))
            if call is None:
                raise ValueError("Gemini 工具結果缺少對應呼叫")
            content = message.get("content") or ""
            try:
                result = json.loads(content)
            except (ValueError, TypeError):
                result = content
            native_id = call.get("_native_id")
            parts = [
                {
                    "functionResponse": {
                        **({"id": native_id} if native_id else {}),
                        "name": call["function"]["name"],
                        "response": result
                        if isinstance(result, dict)
                        else {"result": result},
                    }
                }
            ]
        else:
            parts = _content_parts(message.get("content"))
            # Preserve Google's entire model turn, including opaque signatures.
            # This is per-request history, never a shared cross-conversation cache.
            original = message.get("_gemini_parts")
            if original is not None:
                if message.get("_gemini_model") != canonical_model(kwargs["model"]):
                    raise ValueError("Gemini 工具簽章不可跨模型或 API 模式重用")
                parts = copy.deepcopy(original)
            native_calls = [
                part["functionCall"]
                for part in (original or [])
                if "functionCall" in part
            ]
            for index, call in enumerate(message.get("tool_calls", [])):
                native = native_calls[index] if index < len(native_calls) else {}
                calls[call["id"]] = {**call, "_native_id": native.get("id")}
                if original is None:
                    arguments = json.loads(call["function"].get("arguments") or "{}")
                    parts.append(
                        {
                            "functionCall": {
                                "id": call["id"],
                                "name": call["function"]["name"],
                                "args": arguments,
                            }
                        }
                    )
        target_role = "model" if role == "assistant" else "user"
        if parts:
            if contents and contents[-1]["role"] == target_role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": target_role, "parts": parts})
    config = {"maxOutputTokens": kwargs.get("max_tokens", 6000), "candidateCount": 1}
    if kwargs.get("temperature") is not None:
        config["temperature"] = kwargs["temperature"]
    if kwargs.get("response_format"):
        config["responseMimeType"] = "application/json"
        schema = kwargs["response_format"].get("json_schema", {}).get("schema")
        if schema:
            config["responseJsonSchema"] = schema
        model_name = (
            split_gemini_model(kwargs["model"])[1]
            if kwargs.get("model")
            else ""
        )
        config["thinkingConfig"] = {
            "thinkingLevel": (
                "MINIMAL" if model_name == "gemini-3.5-flash-lite" else "LOW"
            )
        }
    body = {"contents": contents, "generationConfig": config}
    if system:
        body["systemInstruction"] = {"parts": system}
    if kwargs.get("tools"):
        declarations = []
        for tool in kwargs["tools"]:
            function = tool["function"]
            declarations.append(
                {
                    "name": function["name"],
                    "description": function.get("description", ""),
                    "parametersJsonSchema": function.get(
                        "parameters", {"type": "object"}
                    ),
                }
            )
        body["tools"] = [{"functionDeclarations": declarations}]
        choice = kwargs.get("tool_choice", "auto")
        mode = (
            {"auto": "AUTO", "none": "NONE", "required": "ANY"}.get(choice)
            if isinstance(choice, str)
            else "ANY"
        )
        if not mode:
            raise ValueError("Gemini tool_choice 無效")
        calling = {"mode": mode}
        if isinstance(choice, dict):
            calling["allowedFunctionNames"] = [choice["function"]["name"]]
        body["toolConfig"] = {"functionCallingConfig": calling}
    return body


def usage_data(data, meta):
    usage = data.get("usageMetadata") or {}
    detail = {
        "google_usage": usage,
        "cost_source": "google_usage_estimate",
        "api_mode": meta["api_mode"],
        "price_source": meta["price_source"],
        "price_checked": meta["price_checked"],
    }
    fields = (
        "promptTokenCount",
        "candidatesTokenCount",
        "thoughtsTokenCount",
        "cachedContentTokenCount",
    )
    if not usage or "promptTokenCount" not in usage:
        return {**detail, "cost_source": "unknown"}
    if data.get("candidates") and "candidatesTokenCount" not in usage:
        return {**detail, "cost_source": "unknown"}
    counts = {}
    for field in fields:
        value = usage.get(field, 0)
        if type(value) is not int or value < 0:
            return {**detail, "cost_source": "unknown"}
        counts[field] = value
    # No explicit caches are created. Conservatively use full input rates for
    # implicit cache hits; mark this as an estimate, never a provider invoice.
    output = counts["candidatesTokenCount"] + counts["thoughtsTokenCount"]
    cost = Decimal(counts["promptTokenCount"]) * Decimal(meta["pricing"]["prompt"])
    cost += Decimal(output) * Decimal(meta["pricing"]["completion"])
    return {
        **detail,
        "cost": float(cost),
        "prompt_tokens": counts["promptTokenCount"],
        "completion_tokens": output,
        "cached_tokens": counts["cachedContentTokenCount"],
    }


class GeminiClient:
    def __init__(self, http, api_key, *, environ=None):
        self.http, self.api_key = http, api_key
        self.env = os.environ if environ is None else environ
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.complete))
        self.embeddings = SimpleNamespace(create=self.embed)

    def endpoint(self, mode, model, method):
        if mode == "developer":
            return f"{DEVELOPER_ORIGIN}models/{model}:{method}"
        project = self.env.get("GOOGLE_CLOUD_PROJECT", "").strip()
        location = self.env.get("GOOGLE_CLOUD_LOCATION", "global").strip() or "global"
        if self.env.get("GEMINI_CLOUD_EXPRESS", "false").lower() == "true":
            return f"{CLOUD_ORIGIN}publishers/google/models/{model}:{method}"
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:.-]{0,127}", project):
            raise GeminiConfigurationError(
                "請在 Railway 設定 GOOGLE_CLOUD_PROJECT（專案 ID）"
            )
        if not re.fullmatch(r"[a-z0-9-]+", location):
            raise GeminiConfigurationError("GOOGLE_CLOUD_LOCATION 格式無效")
        origin = (
            CLOUD_ORIGIN
            if location == "global"
            else f"https://{location}-aiplatform.googleapis.com/v1/"
        )
        return f"{origin}projects/{project}/locations/{location}/publishers/google/models/{model}:{method}"

    async def post(self, mode, model, method, body):
        response = await self.http.post(
            self.endpoint(mode, model, method),
            json=body,
            headers={"x-goog-api-key": self.api_key},
            timeout=None,
        )
        if not response.is_success:
            raise GeminiError(response)
        return response.json()

    async def complete(self, **kwargs):
        mode, model = split_gemini_model(kwargs["model"])
        body = chat_payload(kwargs)
        # Structured JSON/evaluator calls use LOW/MINIMAL thinkingLevel in chat_payload
        # to avoid evaluator timeouts and excess thinking tokens; chat uses default.
        data = await self.post(mode, model, "generateContent", body)
        candidates = data.get("candidates") or []
        if not candidates:
            return SimpleNamespace(
                id=data.get("responseId"),
                usage=usage_data(data, catalog(self.env)["models"][f"{mode}/{model}"]),
                choices=[],
            )
        candidate = candidates[0]
        parts = candidate.get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        tool_calls = []
        for part in parts:
            call = part.get("functionCall")
            if call:
                tool_calls.append(
                    SimpleNamespace(
                        id=call.get("id") or uuid.uuid4().hex,
                        type="function",
                        function=SimpleNamespace(
                            name=call["name"],
                            arguments=json.dumps(
                                call.get("args", {}), ensure_ascii=False
                            ),
                        ),
                    )
                )
        message = SimpleNamespace(
            content=text,
            tool_calls=tool_calls,
            gemini_parts=copy.deepcopy(parts),
            gemini_model=f"{mode}/{model}",
        )
        return SimpleNamespace(
            id=data.get("responseId"),
            usage=usage_data(data, catalog(self.env)["models"][f"{mode}/{model}"]),
            choices=[
                SimpleNamespace(
                    message=message, finish_reason=candidate.get("finishReason")
                )
            ],
        )

    async def embed(self, **kwargs):
        mode, model = split_gemini_model(kwargs["model"])
        if model != "gemini-embedding-001" or not isinstance(kwargs.get("input"), str):
            raise ValueError("Gemini embedding 目前只接受單筆文字")
        content = {"parts": [{"text": kwargs["input"]}]}
        if mode == "cloud":
            data = await self.post(
                mode, model, "predict", {"instances": [{"content": kwargs["input"]}]}
            )
            result = data["predictions"][0]["embeddings"]
            vector = result["values"]
            if result.get("statistics", {}).get("truncated"):
                raise ValueError("Gemini embedding 輸入被截斷，未保存向量")
            data["usageMetadata"] = {
                "promptTokenCount": result.get("statistics", {}).get("token_count")
            }
        else:
            data = await self.post(
                mode,
                model,
                "embedContent",
                {"model": f"models/{model}", "content": content},
            )
            vector = data["embedding"]["values"]
        if not vector or any(
            not isinstance(v, (int, float)) or not math.isfinite(v) for v in vector
        ):
            raise ValueError("Gemini embedding 回傳無效向量")
        meta = catalog(self.env)["embeddings/models"][f"{mode}/{model}"]
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=vector)],
            usage=usage_data(data, meta),
            id=None,
        )
