"""Custo de cada chamada, a partir do consumo que o próprio provedor informa e da tabela oficial em config/precos.json."""
from __future__ import annotations
import json, os, time

ARQUIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "precos.json")


def tabela():
    try:
        with open(ARQUIVO, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _pico(agora):
    """Horário de pico da DeepSeek: segunda a sexta, 1h-4h e 6h-10h (UTC). Feriado chinês conta como pico: nunca a menos."""
    t = time.gmtime(agora)
    return t.tm_wday < 5 and (1 <= t.tm_hour < 4 or 6 <= t.tm_hour < 10)


def _num(v):
    return max(0, int(v or 0))


def _custo(p, entrada, cache, escrita, saida, agora):
    if not p:
        return 0.0
    normal = max(0, entrada - cache - escrita)
    v = (normal * p["entrada"] + cache * p["cache"] + escrita * p.get("escrita_cache", p["entrada"]) + saida * p["saida"]) / 1e6
    return v * (1.0 if _pico(agora) else p.get("fora_do_pico", 1.0))


def codex(uso, modelo=None, agora=None):
    t = tabela(); m = t.get("modelos", {})
    p = m.get(modelo) or m.get(t.get("codex_sem_modelo"))
    return _custo(p, _num(uso.get("input_tokens")), _num(uso.get("cached_input_tokens")), _num(uso.get("cache_write_input_tokens")),
                  _num(uso.get("output_tokens")), agora or time.time())


def deepseek(uso, modelo=None, agora=None):
    t = tabela(); m = t.get("modelos", {})
    p = m.get(t.get("apelidos", {}).get(modelo, modelo)) or m.get(t.get("deepseek_desconhecido"))
    entrada = _num(uso.get("prompt_tokens")) or _num(uso.get("prompt_cache_hit_tokens")) + _num(uso.get("prompt_cache_miss_tokens"))
    return _custo(p, entrada, _num(uso.get("prompt_cache_hit_tokens")), 0, _num(uso.get("completion_tokens")), agora or time.time())
