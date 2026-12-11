"""The local AI: choosing the model, reading a card, setting up Ollama (pretend server)."""
import json
import threading

import numpy as np
import pytest

from mtg_scanner import identify as I
from mtg_scanner import setup_ai as SA


def fake_ollama(server, models, version="0.13.1"):
    state = {"models": list(models), "version": version, "deleted": [], "chats": []}

    def pull(body, h):
        h.send_response(200)
        h.end_headers()
        for line in [{"status": "pulling manifest"}, {"status": "x", "digest": "a", "total": 100, "completed": 50},
                     {"status": "x", "digest": "a", "total": 100, "completed": 100}, {"status": "success"}]:
            h.wfile.write((json.dumps(line) + "\n").encode())
        state["models"].append(body["model"])
        return 200, None

    def chat(body, h):
        state["chats"].append(body)
        return 200, {"message": {"content": json.dumps({"name": "Lightning Bolt", "set_code": "m10",
                                                        "collector_number": "146", "language": "en",
                                                        "foil": False, "confidence": "high"})}}

    def delete(body, h):
        state["deleted"].append(body["model"])
        state["models"].remove(body["model"])
        return 200, {}

    s = server({("GET", "/api/tags"): lambda b, h: (200, {"models": [{"name": m} for m in state["models"]]}),
                ("GET", "/api/version"): lambda b, h: (200, {"version": state["version"]}),
                ("POST", "/api/pull"): pull, ("POST", "/api/chat"): chat,
                ("POST", "/api/generate"): lambda b, h: (200, {}),
                ("DELETE", "/api/delete"): delete})
    return s, state


def test_model_choice():
    assert [m for _, m, _ in SA.MODELS] == ["qwen3-vl:8b-instruct", "qwen3-vl:4b-instruct"]
    assert I.OllamaReader._pick_model(None, ["qwen2.5vl:7b", "qwen3-vl:8b-instruct"]) == "qwen3-vl:8b-instruct"
    assert I.OllamaReader._pick_model("qwen2.5vl", ["qwen2.5vl:7b"]) == "qwen2.5vl:7b"
    with pytest.raises(RuntimeError):
        I.OllamaReader._pick_model(None, ["llama3:8b"])
    assert SA.old_models(["qwen2.5vl:7b", "qwen3-vl:4b-instruct", "gemma3:4b"]) == ["qwen2.5vl:7b"]


def test_reading_a_card(server):
    s, state = fake_ollama(server, ["qwen3-vl:8b-instruct"])
    reader = I.OllamaReader(None, s.url)
    reading = reader.read(np.zeros((880, 630, 3), np.uint8))
    assert reading.name == "Lightning Bolt" and reading.confidence == "high"
    sent = state["chats"][-1]
    assert sent["think"] is False and sent["keep_alive"] == I.KEEP_ALIVE and "notes" not in sent["format"]["properties"]


def test_version_parsing(server):
    s, state = fake_ollama(server, [], "0.12.7-rc1")
    assert SA.ollama_version(s.url) == (0, 12, 7)
    assert SA.ollama_version("http://127.0.0.1:9") is None


def test_setup_downloads_the_model(server):
    s, state = fake_ollama(server, [])
    steps = []
    name = SA.run_setup(s.url, I.DEFAULT_LOCAL_MODEL, 0.01, threading.Event(), lambda m, f: steps.append(f))
    assert name == I.DEFAULT_LOCAL_MODEL and name in state["models"] and 1.0 in steps


def test_old_ollama_on_mac_or_linux_explains(server, monkeypatch):
    s, state = fake_ollama(server, [], "0.11.4")
    monkeypatch.setattr(SA.sys, "platform", "linux")
    opened = []
    with pytest.raises(SA.SetupError, match="0.12.7"):
        SA.run_setup(s.url, I.DEFAULT_LOCAL_MODEL, 0.01, threading.Event(), lambda *a: None,
                     open_page=lambda: opened.append(1))
    assert opened and I.DEFAULT_LOCAL_MODEL not in state["models"]


def test_old_ollama_on_windows_is_updated_first(server, monkeypatch):
    s, state = fake_ollama(server, [], "0.11.4")
    monkeypatch.setattr(SA.sys, "platform", "win32")
    updated = []
    monkeypatch.setattr(SA, "install_windows",
                        lambda url, stop, prog, what: (updated.append(what), state.update(version="0.13.0")))
    SA.run_setup(s.url, I.DEFAULT_LOCAL_MODEL, 0.01, threading.Event(), lambda *a: None)
    assert updated and "Updating Ollama" in updated[0] and I.DEFAULT_LOCAL_MODEL in state["models"]


def test_removing_the_old_model(server):
    s, state = fake_ollama(server, ["qwen2.5vl:7b"])
    SA.delete_model(s.url, "qwen2.5vl:7b")
    assert state["deleted"] == ["qwen2.5vl:7b"]
