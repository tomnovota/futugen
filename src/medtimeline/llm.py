"""Client for a local model served by Ollama. It knows nothing about medication.

Data must not leave the building: only an address on this computer or in the private network
is accepted, proxies from the environment are ignored, and a model that Ollama would forward
to its cloud is refused. Errors never contain the question, the facts or the reply.
"""

import ipaddress
import json
from dataclasses import dataclass

import httpx

CONTEXT_TOKENS = 8192  # facts of one patient and the instructions need about 1,700
ANSWER_TOKENS = 1000
THINKING_TOKENS = 3000
# Loading the model alone takes several seconds.
TIMEOUT = httpx.Timeout(120, connect=5)


class ModelError(Exception):
    """The model gave no usable reply. This must never look like "no data"."""


class ModelUnavailable(ModelError):
    pass


class ModelTimeout(ModelError):
    pass


class InvalidReply(ModelError):
    pass


@dataclass(frozen=True)
class Reply:
    content: object  # parsed JSON. The schema is only a request, so the caller must check it.
    prompt_tokens: int | None


class LocalModel:
    def __init__(
        self,
        base_url: str,
        name: str,
        think: bool = False,
        transport: httpx.BaseTransport | None = None,  # tests put a fake here
    ):
        require_local(base_url)
        self.base_url = base_url
        self.name = name
        self.think = think
        # trust_env=False: a proxy from the environment would receive the patient's data.
        self._client = httpx.Client(
            base_url=base_url, timeout=TIMEOUT, trust_env=False, transport=transport
        )

    def ask(self, system: str, user: str, schema: dict, seed: int = 0) -> Reply:
        """Return the reply as parsed JSON, or raise a ModelError."""
        if not self.name:
            raise ModelUnavailable("LLM_MODEL is not set")
        body = {
            "model": self.name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,
            "stream": False,
            "options": {
                "temperature": 0,
                "seed": seed,
                "num_ctx": CONTEXT_TOKENS,
                "num_predict": ANSWER_TOKENS + (THINKING_TOKENS if self.think else 0),
            },
        }
        if self._check_model():
            body["think"] = self.think
        reply = self._post("/api/chat", body)
        if reply.get("done_reason") != "stop":
            raise InvalidReply("the reply of the model is not complete")
        try:
            content = json.loads(reply["message"]["content"])
        except (KeyError, TypeError, ValueError):
            raise InvalidReply("the reply of the model is not JSON") from None
        return Reply(content, reply.get("prompt_eval_count"))

    def _check_model(self) -> bool:
        """Refuse a cloud model before any data is sent. Return whether the model can think."""
        info = self._post("/api/show", {"model": self.name})
        if info.get("remote_host") or info.get("remote_model"):
            raise ModelUnavailable("the model does not run locally")
        return "thinking" in (info.get("capabilities") or [])

    def _post(self, path: str, body: dict) -> dict:
        # "from None" everywhere: the original error could carry the request or the reply.
        try:
            response = self._client.post(path, json=body)
        except httpx.ConnectTimeout:
            raise ModelUnavailable("the model server is not reachable") from None
        except httpx.TimeoutException:
            raise ModelTimeout("the model did not answer in time") from None
        except httpx.HTTPError:
            raise ModelUnavailable("the model server is not reachable") from None
        if response.status_code == 404:
            raise ModelUnavailable("the model is not installed")
        if response.status_code != 200:
            raise ModelUnavailable(f"the model server returned status {response.status_code}")
        try:
            reply = response.json()
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            raise InvalidReply("the reply of the model server is not a JSON object")
        return reply


def require_local(base_url: str) -> None:
    """Accept only localhost or a private IP address. Other names could lead anywhere."""
    try:
        url = httpx.URL(base_url)
        local = url.scheme in ("http", "https") and (
            url.host == "localhost" or ipaddress.ip_address(url.host).is_private
        )
    except (httpx.InvalidURL, ValueError):
        local = False
    if not local:
        raise ValueError("LLM_BASE_URL must be http(s) on localhost or a private IP address")
