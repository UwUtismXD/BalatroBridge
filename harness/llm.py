"""Client for any OpenAI-compatible server (TabbyAPI, LM Studio, vLLM, llama.cpp, ...)."""
import json
import os
import re
import time
import urllib.error
import urllib.request

from game import Stop


class LLMDown(Exception):
    """Server unreachable or overloaded: wait and try again."""


class LLMBadRequest(Exception):
    """The server refused this particular request (e.g. too long)."""


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg
        self.url = cfg["base_url"].rstrip("/")
        self.key = os.environ.get(cfg.get("api_key_env") or "", "")
        self.model = cfg.get("model", "")

    def _call(self, path, body=None, timeout=20):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body else None)
        req.add_header("Content-Type", "application/json")
        if self.key:
            req.add_header("Authorization", "Bearer " + self.key)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:300]
            if e.code in (401, 403):
                raise Stop("LLM server refused the API key (%d). Set %s." % (e.code, self.cfg.get("api_key_env")))
            if e.code == 404:
                raise Stop("LLM server says 404 for %s (wrong base_url or model?): %s" % (self.url + path, text))
            if e.code in (408, 429) or e.code >= 500:
                raise LLMDown("HTTP %d: %s" % (e.code, text))
            raise LLMBadRequest("HTTP %d: %s" % (e.code, text))
        except (OSError, ValueError) as e:
            raise LLMDown("%s: %s" % (type(e).__name__, e))

    def pick_model(self):
        """Use the configured model, or whatever single model the server has loaded."""
        if self.model:
            return self.model
        try:  # TabbyAPI reports the loaded model here; its /models lists everything on disk
            self.model = self._call("/model").get("id") or ""
        except (Stop, LLMBadRequest, LLMDown):
            pass
        if not self.model:
            ids = [m["id"] for m in self._call("/models").get("data", [])]
            if len(ids) != 1:
                raise Stop("Set llm.model in config.toml. The server offers: " + (", ".join(ids) or "nothing"))
            self.model = ids[0]
        return self.model

    def chat(self, messages):
        c = self.cfg
        body = {"model": self.model, "messages": messages, "stream": False,
                "max_tokens": c.get("max_tokens", 4096), "temperature": c.get("temperature", 0.6)}
        body.update(c.get("extra_body") or {})
        t0 = time.time()
        r = self._call("/chat/completions", body, c.get("timeout_s", 300))
        try:
            ch = r["choices"][0]
            msg = ch["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMDown("unexpected reply: " + json.dumps(r)[:200])
        use = r.get("usage") or {}
        return {"text": msg.get("content") or "", "cut": ch.get("finish_reason") == "length",
                "reasoning": msg.get("reasoning_content") or msg.get("reasoning") or "",
                "prompt_tokens": use.get("prompt_tokens") or 0,
                "completion_tokens": use.get("completion_tokens") or 0, "seconds": round(time.time() - t0, 2)}


def visible(text):
    """Reply without its <think> block."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.split("<think>")[0].strip()


def find_action(text):
    """Last JSON object in the reply that has an "action", or None."""
    text, found, pos = visible(text), None, 0
    dec = json.JSONDecoder()
    while (pos := text.find("{", pos)) >= 0:
        try:
            obj, end = dec.raw_decode(text, pos)
        except ValueError:
            pos += 1
            continue
        if isinstance(obj, dict) and obj.get("action"):
            found = obj
        pos = end
    return found
