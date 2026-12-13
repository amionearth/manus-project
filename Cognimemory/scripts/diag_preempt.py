import logging
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comem.models.manager import get_manager
from comem.models.manager import Priority

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

m = get_manager()
print("warm ask", m.ask("Who visited ami yesterday?", "Nik visited ami yesterday.", max_new_tokens=20))

cancel = threading.Event()
bg = m.submit("brain",
              lambda b, c: b.chat([{"role": "user", "content": "Write a very long essay about gardens."}],
                                  max_new_tokens=400, cancel=c),
              Priority.CONSOLIDATION)
time.sleep(1.0)
t0 = time.time()
res = m.ask("Who visited ami yesterday?", "Nik visited ami yesterday.", max_new_tokens=80)
print("PREEMPT latency", round(time.time() - t0, 1), "answer", repr(res["answer"]),
      "prompt_tokens", res["prompt_tokens"], "out", res["output_tokens"])
print("bg cancelled", bg.cancelled())
try:
    print("bg result", bg.result(timeout=5))
except Exception as exc:
    print("bg exception", type(exc).__name__, exc)
print("plain ask after", repr(m.ask("Who visited ami yesterday?", "Nik visited ami yesterday.",
                                     max_new_tokens=20)["answer"]))
m.unload_all()
