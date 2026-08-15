#!/usr/bin/env python3
"""Привратник — РЕЛЕ между техгруппами двух агентов.

Схема:
  tech_gera  <— агент А (пишет всё, это его лог)
  tech_barry <— агент Б (пишет всё, это его лог)
  alert      <— только для человека (алерты)

Привратник = модель-классификатор + код-пересыльщик. НЕ агент:
  • текст от себя НЕ генерирует (только forwardMessage, дословно);
  • модель выдаёт структурное решение {business | alert | ignore};
  • business → forwardMessage в ДРУГУЮ техгруппу (если сообщение адресовано коллеге);
  • alert    → forwardMessage в alert-группу;
  • ignore   → ничего;
  • fail-closed: не распарсилось → ignore (молчим).

Конфиг: chats.json (рядом со скриптом)
  {"tech_gera": 123, "tech_barry": 456, "alert": 789}
Токен: .env → GATEKEEPER_BOT_TOKEN
"""
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
from classifier import classify3  # noqa: E402

GERA_ID = 111111111            # ← замените на Telegram user_id бота агента А
BARRY_ID = 222222222           # ← замените на Telegram user_id бота агента Б
OFF_FLAG = HERE / "off"
STATE_FILE = HERE / "state.json"
LOG_FILE = HERE / "gatekeeper.log"
CHATS_FILE = HERE / "chats.json"

# Мои (Бэрри) заглушки — ignore (не пересылаем как business)
MY_JUNK = re.compile(
    r"^(жду|принято|принял|ок|ok|понял|готово|отлично|хорошо|да|спасибо|"
    r"поддерживаю|согласен|осталось)[\s.!…]*$|^жду\s+(доклад|решения|ответа)",
    re.I,
)

# Адресация: в другую техгруппу уходит ТОЛЬКО явно адресованное
# (ответы человеку в своей группе НЕ пересылаются коллеге)
TO_GERA = re.compile(r"\b(?:Гера|Gera)\b", re.I)
TO_BARRY = re.compile(r"\b(?:Бэрри|Барри|Barry)\b", re.I)


def load_token() -> str:
    env = (HERE / ".env").read_text()
    m = re.search(r"^GATEKEEPER_BOT_TOKEN=(\S+)", env, re.M)
    if not m:
        m = re.search(r"^SECRETARY_BOT_TOKEN=(\S+)", env, re.M)
    return m.group(1) if m else ""


def load_chats() -> dict:
    if not CHATS_FILE.exists():
        return {}
    try:
        return json.loads(CHATS_FILE.read_text())
    except Exception:
        return {}


def api(token: str, method: str, **params) -> dict:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=data
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def log(line: str):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {line}\n")


def forward(token: str, from_chat: int, msg_id: int, to_chat: int) -> bool:
    try:
        r = api(token, "forwardMessage",
                chat_id=to_chat, from_chat_id=from_chat, message_id=msg_id)
        return bool(r.get("ok"))
    except Exception as e:
        log(f"forward error {to_chat}: {e}")
        return False


def main() -> int:
    token = load_token()
    if not token:
        print("GATEKEEPER_BOT_TOKEN not found in " + str(HERE / ".env"))
        return 1

    chats = load_chats()
    tech_gera, tech_barry, alert = (
        chats.get("tech_gera"), chats.get("tech_barry"), chats.get("alert"),
    )
    recon = not tech_gera or not tech_barry
    if recon:
        print("РЕЖИМ РАЗВЕДКИ: chats.json не заполнен — логирую все чаты, ничего не пересылаю")

    # свой id — чтобы не пересылать собственные сообщения (защита от петель)
    me = api(token, "getMe").get("result", {}).get("id", 0)

    offset = 0
    if STATE_FILE.exists():
        try:
            offset = json.loads(STATE_FILE.read_text()).get("offset", 0)
        except Exception:
            pass

    log(f"привратник-реле запущен: tech_gera={tech_gera} tech_barry={tech_barry} alert={alert} me={me}")
    print("привратник-реле запущен")

    while True:
        if OFF_FLAG.exists():
            time.sleep(10)
            continue
        try:
            r = api(token, "getUpdates", timeout=25, offset=offset,
                    allowed_updates='["message"]')
        except Exception as e:
            log(f"getUpdates error: {e}")
            time.sleep(5)
            continue
        if not r.get("ok"):
            log(f"getUpdates not ok: {r}")
            time.sleep(5)
            continue

        for upd in r["result"]:
            offset = upd["update_id"] + 1
            msg = upd.get("message") or {}
            chat_id = msg.get("chat", {}).get("id")
            from_id = msg.get("from", {}).get("id")
            mid = msg.get("message_id")
            text = msg.get("text") or msg.get("caption") or ""
            if not mid or from_id in (None, me):
                continue  # свои и служебные — игнор

            # 1) Гера в своей техгруппе → реле
            if not recon and chat_id == tech_gera and from_id == GERA_ID:
                if not text:
                    continue
                reply_from = (msg.get("reply_to_message") or {}).get("from", {}).get("id")
                v = classify3(text)
                if v == "business" and tech_barry:
                    if TO_BARRY.search(text) or reply_from == me:
                        ok = forward(token, tech_gera, mid, tech_barry)
                        log(f"business Геры mid={mid} → техБэрри:{ok} | {text[:80]}")
                    else:
                        log(f"business Геры mid={mid} без адресации → не переслано | {text[:80]}")
                elif v == "alert" and alert:
                    ok = forward(token, tech_gera, mid, alert)
                    log(f"alert Геры mid={mid} → ALERT:{ok} | {text[:80]}")
                else:
                    log(f"ignore Геры mid={mid} | {text[:80]}")
                continue

            # 2) Бэрри в своей техгруппе → реле
            if not recon and chat_id == tech_barry and from_id == BARRY_ID:
                if not text:
                    continue
                if MY_JUNK.search(text.strip()):
                    log(f"ignore Бэрри mid={mid} (заглушка) | {text[:80]}")
                    continue
                reply_from = (msg.get("reply_to_message") or {}).get("from", {}).get("id")
                v = classify3(text)
                if v == "business" and tech_gera:
                    if TO_GERA.search(text) or reply_from == me:
                        ok = forward(token, tech_barry, mid, tech_gera)
                        log(f"business Бэрри mid={mid} → техГера:{ok} | {text[:80]}")
                    else:
                        log(f"business Бэрри mid={mid} без адресации → не переслано | {text[:80]}")
                elif v == "alert" and alert:
                    ok = forward(token, tech_barry, mid, alert)
                    log(f"alert Бэрри mid={mid} → ALERT:{ok} | {text[:80]}")
                else:
                    log(f"ignore Бэрри mid={mid} | {text[:80]}")
                continue

            # 3) разведка или чужие чаты — логируем (id для chats.json)
            log(f"игнор/разведка: chat={chat_id} from={from_id} | {text[:60]}")

        STATE_FILE.write_text(json.dumps({"offset": offset}))
        time.sleep(0.5)

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("остановлен")
