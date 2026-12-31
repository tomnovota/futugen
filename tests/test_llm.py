"""The client for the local model, tested against a fake Ollama that records every request."""

import json

import httpx
import pytest

from medtimeline.llm import (
    CONTEXT_TOKENS,
    InvalidReply,
    LocalModel,
    ModelTimeout,
    ModelUnavailable,
    require_local,
)

URL = "http://localhost:11434"
SCHEMA = {"type": "object"}
SECRET = "tajná otázka"


class FakeOllama(httpx.BaseTransport):
    """Answers like Ollama. A reply is JSON content, a whole response,
    an exception, or a function of the request that returns one of them."""

    def __init__(self, *replies, info=None):
        self.replies = list(replies)
        self.info = {"capabilities": ["completion", "thinking"]} if info is None else info
        self.requests = []  # (path, body)

    def handle_request(self, request):
        self.requests.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/api/show":
            reply = self.info
        else:
            reply = self.replies.pop(0)
            if callable(reply):
                reply = reply(self.chats[-1])
            if isinstance(reply, dict):
                reply = chat(json.dumps(reply))
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    @property
    def chats(self):
        return [body for path, body in self.requests if path == "/api/chat"]


def chat(content, done_reason="stop"):
    return httpx.Response(
        200,
        json={
            "message": {"role": "assistant", "content": content},
            "done_reason": done_reason,
            "prompt_eval_count": 12,
        },
    )


def ask(fake, name="test-model", **options):
    return LocalModel(URL, name, transport=fake, **options).ask("facts", SECRET, SCHEMA)


def test_request_and_reply():
    fake = FakeOllama({"parts": []})
    reply = ask(fake)
    assert (reply.content, reply.prompt_tokens) == ({"parts": []}, 12)
    [body] = fake.chats
    assert body["model"] == "test-model"
    assert [message["content"] for message in body["messages"]] == ["facts", SECRET]
    assert body["format"] == SCHEMA
    assert body["options"]["temperature"] == 0
    assert body["options"]["num_ctx"] == CONTEXT_TOKENS


@pytest.mark.parametrize("think", [True, False])
def test_think_is_sent_only_to_a_model_that_supports_it(think):
    fake = FakeOllama({}, {})
    ask(fake, think=think)
    assert fake.chats[0]["think"] is think
    fake = FakeOllama({}, info={"capabilities": ["completion"]})
    ask(fake, think=think)
    assert "think" not in fake.chats[0]


# Local only


@pytest.mark.parametrize(
    "url",
    [URL, "http://127.0.0.1:11434", "http://[::1]:11434", "http://172.20.0.1:11434"],
)
def test_local_address_is_accepted(url):
    require_local(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "localhost:11434",
        "https://api.openai.com/v1",
        "https://ollama.com",
        "http://8.8.8.8:11434",
        "http://localhost@example.com",
        "http://localhost.example.com",
        "http://127.0.0.1.example.com",
        "http://[2606:4700::1111]",
    ],
)
def test_other_address_is_refused(url):
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        LocalModel(url, "test-model")


@pytest.mark.parametrize("field", ["remote_host", "remote_model"])
def test_cloud_model_gets_no_data(field):
    fake = FakeOllama({}, info={field: "https://ollama.com", "capabilities": []})
    with pytest.raises(ModelUnavailable, match="locally"):
        ask(fake)
    assert fake.chats == []
    assert SECRET not in json.dumps(fake.requests, ensure_ascii=False)


def test_proxy_from_the_environment_is_not_used(monkeypatch):
    seen = {}
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: seen.update(options) or real(**options))
    LocalModel(URL, "test-model")
    assert seen["trust_env"] is False


def test_redirect_is_not_followed():
    fake = FakeOllama(httpx.Response(307, headers={"location": "https://example.com/api/chat"}))
    with pytest.raises(ModelUnavailable, match="307"):
        ask(fake)
    assert len(fake.chats) == 1


# Failures


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (httpx.ConnectError(SECRET), ModelUnavailable),
        (httpx.ConnectTimeout(SECRET), ModelUnavailable),
        (httpx.ReadTimeout(SECRET), ModelTimeout),
        (httpx.Response(400, json={"error": SECRET}), ModelUnavailable),
        (httpx.Response(500, text=SECRET), ModelUnavailable),
        (httpx.Response(200, text=SECRET), InvalidReply),
        (httpx.Response(200, json=[SECRET]), InvalidReply),
        (httpx.Response(200, json={"done_reason": "stop"}), InvalidReply),
        (chat(SECRET), InvalidReply),
        (chat(""), InvalidReply),
        (chat('{"parts": []}', done_reason="length"), InvalidReply),
    ],
)
def test_failure_has_its_own_error_without_any_content(reply, error):
    with pytest.raises(error) as caught:
        ask(FakeOllama(reply))
    assert SECRET not in str(caught.value)
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def test_missing_model():
    missing = httpx.Response(404, json={"error": "not found"})
    with pytest.raises(ModelUnavailable, match="not installed"):
        ask(FakeOllama(info=missing))
    fake = FakeOllama()
    with pytest.raises(ModelUnavailable, match="LLM_MODEL"):
        ask(fake, name="")
    assert fake.requests == []
