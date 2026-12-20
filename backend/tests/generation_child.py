"""Fixed subprocess for process-boundary and failure tests. No model calls."""
import json
from pathlib import Path
import sys
from time import sleep

mode, = sys.argv[1:]
payload = Path("input.txt").read_text("utf8")
facts = json.loads(payload[payload.index("{"):])["材料"]
if mode == "exit":
    raise SystemExit(7)
if mode == "timeout":
    sleep(15)
if mode == "flood":
    sys.stdout.write("x"*100000)
    sys.stdout.flush()
if mode == "missing":
    raise SystemExit(0)

content = [row["原文"] for row in facts]
ids = [row["编号"] for row in facts]
if mode == "wrong":
    ids[-1] += 1
elif mode == "omit":
    content = [facts[-1]["原文"]]
elif mode == "claim":
    content[-1] += "，保证提分"
raw = json.dumps({"facts": content, "citations": ids}, ensure_ascii=False)
log = Path("response.txt")
log.write_bytes(("User:\n"+payload+"\n\n").encode())
if mode == "delay":
    sleep(.5)
sys.stdout.buffer.write(raw.encode())
sys.stdout.buffer.flush()
with log.open("ab") as fp:
    if mode == "partial":
        fp.write(b'Assistant:\n{"')
    elif mode == "broken":
        fp.write(b'Assistant:\n\xff\n\n')
    else:
        fp.write(("Assistant:\n"+raw+"\n\n").encode())
