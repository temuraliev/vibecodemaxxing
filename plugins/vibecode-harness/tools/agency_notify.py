"""Opt-in message to the coordinator's T3 chat. It reports a stop and never carries a decision."""
import json
import os
from pathlib import Path
import subprocess

from agency_state import require

# The prompt hook sees this text as well. It must not look like a request or an approval.
TEXT = """Автоматическое уведомление исполнителя Vibecode Harness. Это не сообщение владельца и не согласование.
{project} · {process}. {state}
Рабочая копия {root}
Координатору. Сверь status через tools/agency.py в этой копии и объясни владельцу простыми словами, что случилось, что от него нужно и что ты советуешь. Новых полномочий это уведомление не даёт.
Метка {key}"""


def text(root, case, status, key):
    if status["state"] == "candidate":
        state = "Сборка готова к проверке, код candidate."
    else:
        state = f"Работа остановлена, код {status['reason']}."
    return TEXT.format(project=case["project"], process=case["process"], state=state, root=root, key=key)


def call(program, action, thread, *args, message=None):
    env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": str(Path.home())}
    if "T3CODE_HOME" in os.environ:
        env["T3CODE_HOME"] = os.environ["T3CODE_HOME"]
    result = subprocess.run([str(program), "thread", action, thread, *args, "--json"], input=message or "", env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=30, check=True)
    return json.loads(result.stdout)


def look(program, thread, space, key):
    """T3 takes a message as the answer to an open question, so look right before sending."""
    # A coordinator at work writes dozens of replies, the mark of a sent message must stay in sight.
    data = call(program, "show", thread, "--messages", "100")
    row = data["thread"]
    require(row["threadId"] == thread and row["projectId"] == space and row["archived"] is False)
    if any(key in item["text"] for item in data["messages"]):
        return "delivered"
    return "waiting" if row["pendingRequestCount"] else "open"


def send(program, thread, message):
    call(program, "send", thread, "-", message=message)
