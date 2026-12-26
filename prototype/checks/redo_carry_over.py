"""Match the lesions of existing cases again (unaccepted carried-over outlines are looked for afresh) and rewrite their reports: redo_carry_over.py <case> [<case> ...]"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recist_assistant.models import SegVolClient, load_config
from recist_assistant.pipeline import Case, rematch
from recist_assistant.report import write_report
cfg = load_config(); client = SegVolClient(cfg)
try:
    for name in sys.argv[1:]:
        case = Case(os.path.join(cfg["cases_dir"], name), cfg)
        rematch(case, client=client)
        write_report(case.dir)
        print(name, "->", case.data["counts"], "| targets", case.data["targets"]["selected"], "| draft", case.data["response_preview"].get("category"),
              case.data["response_preview"].get("change_vs_baseline_pct"))
finally:
    client.close()
