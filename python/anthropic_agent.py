"""A small agent that asks Claude a question, with spending limits from Xpenvo.

1. Save this file and xpenvo.py (https://agents.xpenvo.com/sdk/xpenvo.py) in the same folder.
2. pip install anthropic
3. Set XPENVO_KEY and ANTHROPIC_API_KEY (your own Anthropic key), then: python anthropic_agent.py
"""
import os

import anthropic
from xpenvo import Xpenvo, new_run_id, reason, REASONS

x = Xpenvo(key=os.environ["XPENVO_KEY"], run=new_run_id("demo"), step="summary")
client = anthropic.Anthropic(
    api_key=os.environ["ANTHROPIC_API_KEY"],
    base_url=x.base_url("anthropic"),
    default_headers=x.headers(),
)

try:
    msg = x.with_approval(lambda: client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=300,
        messages=[{"role": "user", "content": "In two sentences, why do AI agents need spending limits?"}],
    ))
    print("".join(b.text for b in msg.content if b.type == "text"))
except anthropic.APIStatusError as e:
    why = reason(e)
    if not why:
        raise
    print(f"Xpenvo stopped this request: {REASONS.get(why, why)}")
