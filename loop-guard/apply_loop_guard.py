#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_loop_guard.py — применяет патч loop-guard к Telegram-адаптеру Hermes.

Идемпотентный: если маркер-якорь уже в файле — пропускает (exit 0, "already").
Вставка в _handle_text_message сразу ПОСЛЕ auth-проверки (return на unauthorized),
ДО _should_process_message / создания хода агента:

    # --- Bot loop guard (applied 14.08.2026) ---
    fu = getattr(msg, "from_user", None)
    if fu is not None and getattr(fu, "is_bot", False):
        txt = (msg.text or "").strip()
        if _loop_guard_should_drop(fu.id, txt):
            logger.info("[Telegram] loop-guard dropped bot msg %s in chat %s: %r",
                        fu.id, getattr(getattr(msg, "chat", None), "id", None), txt[:60])
            return

Плюс модульная функция _loop_guard_should_drop + rate-limit стейт (словарь
{bot_id: deque(timestamps)}): пустые маркеры («—», «.», «Молчу», «Жду», одиночные
эмодзи, <=2 симв) дропаются ВСЕГДА; одинаковое сообщение от бота >4 раз за 60 с —
тоже дроп (circuit breaker). Деловые сообщения с префиксами (📋🔍⚡🏁⚠️🚨ℹ️) не
трогаются.

Usage:
  python apply_loop_guard.py <path-to-adapter.py>
"""
import re
import sys

GUARD = r'''
        # --- Bot loop guard (applied 14.08.2026) ---
        fu = getattr(msg, "from_user", None)
        if fu is not None and getattr(fu, "is_bot", False):
            txt = (msg.text or "").strip()
            if _loop_guard_should_drop(fu.id, txt):
                logger.info("[Telegram] loop-guard dropped bot msg from %s in chat %s: %r",
                            fu.id, getattr(getattr(msg, "chat", None), "id", None), txt[:60])
                return
'''

FUNC = r'''

_LOOP_GUARD_WORDS = frozenset(
    w.strip().lower().strip(".!…-—")
    for w in ("молчу жду ок принял принято понял поняла понятно соблюдаю "
              "на связи жду сигнала жду указаний жду указания жду команды "
              "жду задачи тишина молчание стоп стоп принят").split()
    if w.strip()
)
_LOOP_GUARD_RATE = 4          # одинаковых сообщений от бота за окно
_LOOP_GUARD_WINDOW = 60.0     # секунд
_loop_guard_state = {}


def _loop_guard_should_drop(bot_id, text):
    """True для пустых маркеров бота и для rate-limit повторов."""
    text = (text or "").strip()
    if not text:
        return True
    # пустые маркеры: нет ни одной буквы/цифры (пунктуация, тире, эмодзи) <= 4 симв
    if len(text) <= 4 and not re.search(r"[A-Za-zА-Яа-я0-9]", text):
        return True
    # слова-маркеры (точное совпадение после чистки)
    if text.lower().strip(".!…-— ") in _LOOP_GUARD_WORDS:
        return True
    # фразы-маркеры: короткая фраза, ВСЕ слова которой — маркеры («на связи»,
    # «жду указаний», «жду сигнала»)
    words = [w.strip(".!…-— ").lower() for w in text.split()]
    if 1 < len(words) <= 3 and all(w in _LOOP_GUARD_WORDS for w in words if w):
        return True
    # circuit breaker: >N одинаковых подряд за окно
    import time as _t
    now = _t.monotonic()
    deq = _loop_guard_state.setdefault((bot_id, text), [])
    while deq and now - deq[0] > _LOOP_GUARD_WINDOW:
        deq.pop(0)
    deq.append(now)
    return len(deq) > _LOOP_GUARD_RATE
'''

ANCHOR = "        if not self._is_user_authorized_from_message(msg):"


def main():
    path = sys.argv[1]
    with open(path, encoding="utf-8") as f:
        src = f.read()
    if "# --- Bot loop guard (applied 14.08.2026) ---" in src:
        print("already patched:", path)
        return 0
    if src.count(ANCHOR) < 1:
        print("ANCHOR not found in %s" % path)
        return 1

    # вставляем GUARD перед _ensure_forum_commands — эта строка есть только
    # в _handle_text_message (после observe-ветки); уникальна.
    anchor2 = "        await self._ensure_forum_commands(update.message)"
    assert src.count(anchor2) == 1, "anchor2 not unique: %d" % src.count(anchor2)
    src = src.replace(anchor2, GUARD + anchor2, 1)

    # функция-хелпер — перед первым вхождением "class "
    idx = src.find("\nclass ")
    assert idx > 0, "no class anchor"
    src = src[:idx] + FUNC + src[idx:]

    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    print("patched:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
