#!/usr/bin/env python3
"""Классификатор шума для BG chat — уровень 1 (правила) + уровень 2 (LLM).

Уровень 1: regex-правила по реальным паттернам Геры (дёшево, 0 задержки).
Уровень 2: GigaChat (бесплатный Freemium) для неоднозначных случаев,
           фолбэк — DeepSeek, при недоступности — «keep» (не удаляем).

Возвращает: 'noise' (удалять) | 'keep' (оставить).
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import uuid

HERMES_HOME = os.environ.get("HERMES_HOME", str(pathlib.Path.home() / ".hermes"))
ENV_PATH = pathlib.Path(HERMES_HOME) / ".env"

# ---------------------------------------------------------------- правила ----
NOISE_PATTERNS = [
    r"⚙️", r"⏳", r"↪", r"💾", r"📖", r"📝", r"🔍", r"🧠", r"📚", r"💻",
    r"iteration\s*\d+\s*/\s*\d+",
    r"working\s*[—–-]\s*\d+\s*min",
    r"redirected current run",
    r"computer_use",
    r"capture\s*\+?\s*клик|клик\s+прошёл|клик\s+по\s+",
    r"self[- ]improvement review",
    r"recovered reply",
    r"(updating|reading|patched|creating|wrote)\s+skill",
    r"\[this response was interrupted",
    r"письмо отработано",
    r"обмениваю код на токен",
    r"жду (загрузку|доклад|решение|ответ|новых)",
    r"копаю\s+дальше",
    r"^\[replying to:.*\]\s*\[?this response",
    # шаги выполнения: глагол 1-го лица в начале сообщения
    r"^(жд|копаю|проверяю|смотрю|читаю|добавляю|удаляю|записываю|фиксирую|освобождаю|"
    r"изучаю|отрабатываю|перехожу|продолжаю|выделяю|копирую|открываю|кликаю|жму|"
    r"отмечаю|переключаюсь|запускаю|ожидаю|ищу|получаю|извлекаю|применяю|ставлю|"
    r"пробую|пытаюсь|снимаю|обновляю|иду|делаю|пишу)\b",
]

# Короткие статусы-заглушки (без ценности)
SHORT_NOISE = re.compile(
    r"^(жду|копаю|проверяю|смотрю|делаю|работаю|ок|ok|принято|принял|понял|отлично|"
    r"хорошо|готово|да|нет|спасибо|осталось|продолжаю|начал)[\s.!…]*$",
    re.I,
)

# Что НИКОГДА не удаляем
KEEP_MARKERS = [
    "👤 ДЛЯ МАКСИМА",
    "ДЛЯ МАКСИМА",
]

# Явные признаки «дела» (для maybe)
KEEP_PATTERNS = [
    r"\?",                                  # вопрос
    r"\n\s*\|", r"\n\s*[-—]",              # таблицы / списки
    r"ДЛЯ_ГЕРЫ|ОТ_ГЕРЫ",                   # ссылки на файловый ящик
    r"\b(прошу|предлагаю|итог|отчёт|результат|решение|вопрос|план|ошибка|сбой|"
    r"не работает|сломал(ся)?|нужно|утверди|одобри|проверь|подтверди|доложу|"
    r"готово|сделано|завершено|закрыт[оа]?|выполнено|разрешаю|одобряю|добро)\b",
]


def _env(key: str) -> str:
    m = re.search(rf"^{key}=(\S+)", ENV_PATH.read_text(), re.M)
    return m.group(1) if m else ""


def classify_rules(text: str) -> str:
    """Уровень 1. Возвращает 'noise' | 'keep' | 'maybe'."""
    t = (text or "").strip()
    if not t:
        return "noise"
    # 1) спасители
    for m in KEEP_MARKERS:
        if m in t:
            return "keep"
    # 2) явные паттерны шума
    for p in NOISE_PATTERNS:
        if re.search(p, t, re.I):
            return "noise"
    # 3) явные признаки «дела»
    for p in KEEP_PATTERNS:
        if re.search(p, t, re.I):
            return "keep"
    # 4) короткие заглушки
    if len(t) < 40 and SHORT_NOISE.search(t):
        return "noise"
    # 5) служебные reply-обёртки без контента
    if t.startswith("[Replying to") and len(t) < 60:
        return "noise"
    return "maybe"


# ------------------------------------------------------------- LLM-уровень ----
_GC_TOKEN_CACHE = {"token": "", "ts": 0.0}

# HTTP(S)-прокси до Сбера (geo-block bypass; напр. reverse-туннель ПК→VPS).
# Если пусто — GigaChat недоступен.
GIGA_PROXY = os.environ.get("GIGA_PROXY", "http://127.0.0.1:8081")


def _proxy_alive() -> bool:
    """Проверка: жив ли прокси ПК (быстрая, ~1с). Без него GigaChat не пробуем."""
    import socket
    from urllib.parse import urlparse
    try:
        u = urlparse(GIGA_PROXY)
        host, port = u.hostname, u.port or 80
        s = socket.create_connection((host, port), timeout=1.5)
        s.close()
        return True
    except Exception:
        return False


def _gigachat_token() -> str:
    """OAuth2 client_credentials → access_token (GigaChat API Сбера). Кэш 25 мин.
    Идёт через прокси ПК (российский IP) — напрямую с VPS Сбер заблокирован."""
    import time
    now = time.time()
    if _GC_TOKEN_CACHE["token"] and now - _GC_TOKEN_CACHE["ts"] < 1500:
        return _GC_TOKEN_CACHE["token"]
    if not _proxy_alive():
        return ""
    cid = _env("GIGACHAT_CLIENT_ID")
    sec = _env("GIGACHAT_CLIENT_SECRET")
    if not cid or not sec:
        return ""
    import base64
    auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    body = "scope=GIGACHAT_API_PERS"  # актуальный scope (с 2025: без префикса SBER_)
    cmd = [
        "curl", "-sk", "-x", GIGA_PROXY, "-X", "POST",
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        "-H", f"Authorization: Basic {auth}",
        "-H", f"RqUID: {uuid.uuid4()}",
        "-H", "Content-Type: application/x-www-form-urlencoded",
        "-d", body, "--max-time", "25",
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        tok = json.loads(out.stdout).get("access_token", "")
        if tok:
            _GC_TOKEN_CACHE["token"] = tok
            _GC_TOKEN_CACHE["ts"] = now
        return tok
    except Exception:
        return ""


def _llm_call(url: str, headers: dict, payload: dict, proxy: str = "", insecure: bool = False) -> str:
    """Универсальный вызов OpenAI-совместимого чата через curl.

    proxy — HTTP-прокси (для GigaChat: reverse-туннель ПК → рос. IP);
    insecure — -k (сертификат Сбера от российского УЦ).
    """
    cmd = ["curl", "-s", "-X", "POST", url, "--max-time", "30"]
    if proxy:
        cmd += ["-x", proxy]
    if insecure:
        cmd += ["-k"]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    cmd += ["-d", json.dumps(payload, ensure_ascii=False)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
        data = json.loads(out.stdout)
        return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return ""


SYSTEM_PROMPT = (
    "Ты — строгий классификатор сообщений ИИ-агента в технической группе. "
    "Верни РОВНО ОДНО слово: business или ignore. НИКОГДА не возвращай alert — "
    "сообщения для человека помечаются префиксом отдельно, твоя задача только business/ignore.\n"
    "- business — деловое: вопрос, итог, решение, отчёт о завершённом, запрос действия, "
    "информация для коллеги-агента.\n"
    "- ignore — шум: шаги выполнения, tool-вызовы, «working», «iteration N/M», "
    "«жду», «принято», «ок», статусы, команды терминала, прогресс без финального итога.\n"
    "Примеры ignore:\n"
    "- \"Кликаю аккаунт (#33)\"\n"
    "- \"Жду редирект с новым кодом\"\n"
    "- \"cd /c/Users/MAG/AppData/Local/hermes/...\"\n"
    "- \"Промежуточно: 5/5 OK. Жду 6-ю попытку\"\n"
    "- \"Токен сохранён. Проверяю и отправляю тестовое письмо\"\n"
    "Примеры business:\n"
    "- \"Итог: задача завершена, gmail.send работает\"\n"
    "- \"Предлагаю включить фильтр с 18:00\"\n"
    "- \"Вопрос: кто отвечает за OpenSSH на ПК?\"\n"
    "НЕ рассуждай вслух. Только одно слово: business / ignore."
)


def classify_llm3(text: str) -> str:
    """LLM-уровень для трёхклассовой схемы. Fail-closed: не распознано → ignore.
    Цепочка: GigaChat (бесплатно, через прокси ПК) → DeepSeek (фолбэк)."""
    # 1) GigaChat через прокси ПК (если жив) — бесплатно, рубли
    gc = classify_gigachat(text)
    if gc:
        return gc
    # 2) Фолбэк: DeepSeek
    key = _env("DEEPSEEK_API_KEY")
    if not key:
        return "ignore"
    user_msg = f"Классифицируй сообщение:\n---\n{text[:1500]}\n---"
    ans = _llm_call(
        "https://api.deepseek.com/chat/completions",
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        {"model": "deepseek-v4-flash",
         "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                      {"role": "user", "content": user_msg}],
         "temperature": 0, "max_tokens": 512},
    )
    a = ans.upper().strip()
    if "BUSINESS" in a:
        return "business"
    if "ALERT" in a:
        return "alert"
    return "ignore"  # в т.ч. IGNORE и всё нераспознанное (fail-closed)


def classify_gigachat(text: str) -> str:
    """GigaChat-классификация через прокси ПК. Возвращает business|alert|ignore или '' при недоступности."""
    if not _proxy_alive():
        return ""
    tok = _gigachat_token()
    if not tok:
        return ""
    user_msg = f"Классифицируй сообщение:\n---\n{text[:1500]}\n---"
    ans = _llm_call(
        "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
        {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        {"model": "GigaChat-Pro",
         "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                      {"role": "user", "content": user_msg}],
         "temperature": 0, "max_tokens": 512},
        proxy=GIGA_PROXY, insecure=True,
    )
    a = ans.upper().strip()
    if "BUSINESS" in a:
        return "business"
    if "ALERT" in a:
        return "alert"
    if a:  # распознанный IGNORE или что-то иное
        return "ignore"
    return ""  # ответа нет → пусть пробует DeepSeek


def classify3(text: str) -> str:
    """Полный цикл: маркеры alert → правила → LLM. Возвращает business|alert|ignore."""
    t = (text or "").strip()
    if not t:
        return "ignore"
    # 1) явное личное для Максима — ТОЛЬКО по маркерам (LLM не решает alert!)
    if t.startswith(("👤 ДЛЯ МАКСИМА", "ДЛЯ МАКСИМА")) or "@Максим" in t or "@максим" in t:
        return "alert"
    # 2) правила
    r = classify_rules(t)
    if r == "noise":
        return "ignore"
    if r == "keep":
        return "business"
    # 3) неоднозначное → LLM, но LLM может вернуть только business|ignore:
    #    alert от LLM НЕ принимаем (ложные срабатывания) — трактуем как business
    llm = classify_llm3(t)
    return "business" if llm == "alert" else llm


if __name__ == "__main__":
    # CLI-режим для тестов: echo "текст" | python3 classifier.py [--no-llm]
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    text = sys.stdin.read().strip()
    if args.no_llm:
        r = classify_rules(text)
        print({"noise": "ignore", "keep": "business", "maybe": "maybe"}[r])
    else:
        print(classify3(text))
