# mini_metagpt_demo.py — FINAL VERSION
# Multi-agent style pipeline using: PM -> Architect -> Engineer -> QA
# Outputs go to demo_output/

import os, textwrap, re
from openai import OpenAI

client = OpenAI()

if not os.getenv("OPENAI_API_KEY"):
    raise SystemExit("Set OPENAI_API_KEY before running this script.")

def call_model(prompt, system="You are a helpful, precise assistant.", model="gpt-4o-mini", temperature=0.15, max_tokens=800):
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content

OUTDIR = "demo_output"
os.makedirs(OUTDIR, exist_ok=True)

# ---------------- PM Agent ----------------
requirement = "Build a tiny todo REST API with endpoints to create, list, and delete todos (in-memory)."

pm_prompt = f"""Act as a Product Manager. Turn this requirement into:
1. One-line summary
2. Three user stories
3. Acceptance criteria

Requirement: {requirement}
"""
spec = call_model(pm_prompt)
with open(f"{OUTDIR}/spec.txt", "w") as f:
    f.write(spec)

# ---------------- Architect Agent ----------------
arch_prompt = f"""You are a Software Architect. Given:
{requirement}

Provide:
1. File layout
2. Short design notes
"""
layout = call_model(arch_prompt)
with open(f"{OUTDIR}/layout.txt", "w") as f:
    f.write(layout)

# ---------------- Engineer Agent ----------------
eng_prompt = """
You are an Engineer. Write a single-file Flask app named app.py implementing:

- GET /todos
- POST /todos
- DELETE /todos/<id>

Use in-memory list storage. Include inline comments and a short README at the top.
"""
app_code = call_model(eng_prompt)

# Extract code block if wrapped in backticks
if "```" in app_code:
    parts = re.split(r"```(?:python)?", app_code)
    candidates = [p.strip() for p in parts if len(p.strip()) > 0]
    code = max(candidates, key=len)
else:
    code = app_code

with open(f"{OUTDIR}/app.py", "w") as f:
    f.write(code)

# ---------------- QA Agent ----------------
qa_prompt = f"""You are a QA Engineer. Review the following code:

Identify:
1. Functional issues
2. Potential edge cases
3. One concrete improvement

CODE:
{code[:3500]}
"""
qa_feedback = call_model(qa_prompt)
with open(f"{OUTDIR}/qa_feedback.txt", "w") as f:
    f.write(qa_feedback)

# ---------------- Runner ----------------
run_sh = textwrap.dedent(f"""\
#!/bin/bash
python3 -m pip install flask >/dev/null 2>&1 || true
python3 {OUTDIR}/app.py
""")

with open("run_demo.sh", "w") as f:
    f.write(run_sh)
os.chmod("run_demo.sh", 0o755)

print("DONE. Files written to demo_output/")