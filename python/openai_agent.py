"""A small agent that answers three questions as one run, with spending limits from Xpenvo.

1. Save this file and xpenvo.py (https://agents.xpenvo.com/sdk/xpenvo.py) in the same folder.
2. pip install openai
3. Set XPENVO_KEY (your Xpenvo key) and OPENAI_API_KEY (your own OpenAI key), then: python openai_agent.py
"""
import os

from openai import OpenAI, APIStatusError
from xpenvo import Xpenvo, new_run_id, reason, REASONS

x = Xpenvo(key=os.environ["XPENVO_KEY"], run=new_run_id("demo"), customer="example-customer-1")
client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], base_url=x.base_url("openai"), default_headers=x.headers())

for i, q in enumerate(["What is a budget?", "Name three colours.", "Say hello in French."], start=1):
    try:
        r = x.with_approval(lambda: client.chat.completions.create(
            model="gpt-5-mini",
            max_completion_tokens=2000,  # gpt-5-mini thinks before it answers, and thinking counts toward this limit
            messages=[{"role": "user", "content": q}],
            extra_headers={"X-Xpenvo-Step": f"question-{i}"},
        ))
        print(f"{q}\n  {r.choices[0].message.content}\n")
    except APIStatusError as e:
        why = reason(e)
        if not why:
            raise
        print(f"Xpenvo stopped this request: {REASONS.get(why, why)}")
        break
