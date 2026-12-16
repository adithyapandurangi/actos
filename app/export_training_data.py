#!/usr/bin/env python3
"""
Turns the learning log into fine-tuning data for the three jobs the local model does.

  router.jsonl   request -> which mode (answer, act, plan, skill)
  planner.jsonl  request -> the step plan that worked
  act.jsonl      request -> the tool calls that worked

Only tasks that succeeded and were not rated bad are used. Train with LoRA (for
example Unsloth in a free Google Colab notebook), then load the result into Ollama.
"""
import json
from pathlib import Path

folder = Path.home() / ".actos" / "learning"
episodes = [json.loads(l) for l in (folder / "episodes.jsonl").read_text().splitlines() if l.strip()]
files = {name: open(folder / f"{name}.jsonl", "w") for name in ("router", "planner", "act")}
counts = dict.fromkeys(files, 0)

for ep in episodes:
    if ep.get("rating") == "bad" or not ep.get("reply"):
        continue
    if not all(s.get("ok") for s in ep.get("steps", [])):
        continue
    mode = ep.get("mode")
    if mode in ("answer", "act", "plan", "skill"):
        files["router"].write(json.dumps({"messages": [
            {"role": "user", "content": ep["user"]},
            {"role": "assistant", "content": json.dumps({"mode": mode})}]}, ensure_ascii=False) + "\n")
        counts["router"] += 1
    if mode == "plan" and ep.get("plan"):
        files["planner"].write(json.dumps({"messages": [
            {"role": "user", "content": ep["user"]},
            {"role": "assistant", "content": json.dumps(ep["plan"], ensure_ascii=False)}]}, ensure_ascii=False) + "\n")
        counts["planner"] += 1
    if mode == "act" and ep.get("steps"):
        calls = [{"type": "function", "function": {"name": s["tool"], "arguments": s["args"]}} for s in ep["steps"]]
        files["act"].write(json.dumps({"messages": [
            {"role": "user", "content": ep["user"]},
            {"role": "assistant", "content": "", "tool_calls": calls},
            {"role": "assistant", "content": ep["reply"]}]}, ensure_ascii=False) + "\n")
        counts["act"] += 1

for f in files.values():
    f.close()
print("Wrote " + ", ".join(f"{n} {k} examples" for k, n in counts.items()) + f" to {folder}")
