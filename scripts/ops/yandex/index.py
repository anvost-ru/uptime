"""Private Yandex Cloud timer handler. No notification on direct CLI execution."""
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import time
import urllib.parse

HOST = "anvost.ru"
API = "/api/v1/dict/category"
AGENT = "Local" if __name__ == "__main__" else "Yandex"
STATE = Path("/function/storage/uptime/state.json")


def probe(path):
    conn = http.client.HTTPSConnection(HOST, timeout=5)
    phase = "подключение"
    try:
        conn.connect()
        expires = ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"])
        phase = "HTTP"
        conn.request("GET", path, headers={"User-Agent": f"Anvost-Uptime/{AGENT}"})
        with conn.getresponse() as response:
            if response.status != 200:
                return f"HTTP {response.status}"
            if path == API and response.getheader("X-Anvost-Reference-Route", "").lower() != "go":
                return "отсутствует X-Anvost-Reference-Route: go"
            if path == "/" and expires <= time.time() + 7 * 86400:
                return "TLS – сертификат истекает через 7 дней или раньше"
    except socket.gaierror:
        return "DNS"
    except ssl.SSLCertVerificationError as exc:
        return f"TLS – проверка сертификата ({exc.verify_code})"
    except ssl.SSLError:
        return "TLS handshake"
    except TimeoutError:
        return f"таймаут ({phase})"
    except http.client.HTTPException as exc:
        return f"HTTP ({type(exc).__name__})"
    except OSError as exc:
        return f"TCP ({exc.errno})"
    finally:
        conn.close()


def check():
    return [f"{path} – {error}" for path in ("/", API) if (error := probe(path))]


def notify(text):
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=5)
    body = urllib.parse.urlencode(dict(chat_id=os.environ["TELEGRAM_CHAT_ID"],
                                       text=f"{HOST} · Yandex Cloud\n{text}"))
    try:
        conn.request("POST", f'/bot{os.environ["TELEGRAM_BOT_TOKEN"]}/sendMessage',
                     body, {"Content-Type": "application/x-www-form-urlencoded"})
        with conn.getresponse() as response:
            if response.status != 200 or json.load(response).get("ok") is not True:
                raise RuntimeError("Telegram rejected alert")
    except Exception:
        raise RuntimeError("Telegram delivery failed") from None
    finally:
        conn.close()


def handler(event, context):
    problems = check()
    if os.getenv("DRY_RUN", "1") != "0":
        return {"problems": problems}
    # Read a pre-created object. A mount error must not reset the alert history.
    state = json.loads(STATE.read_text())
    now = int(time.time())
    if now - state.get("checked", 0) < 30:
        return {"duplicate": True}
    last = state.get("alert", 0)
    if problems:
        print(json.dumps(problems, ensure_ascii=False))
        confirmed = state.get("failed") and now - state["checked"] <= 150
        if (last or confirmed) and now - last >= 3600:
            notify("🔴 Внешняя доступность\n" + "\n".join(problems))
            last = now
    elif last:
        notify("✅ Внешняя доступность восстановлена")
        last = 0
    elif not state.get("failed") and now - state.get("checked", 0) < 600:
        # Keep a periodic checkpoint without rewriting healthy state every minute.
        return {"problems": problems}
    STATE.write_text(json.dumps(dict(checked=now, alert=last, failed=bool(problems))))
    return {"problems": problems}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False))
