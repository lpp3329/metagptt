# agent_orchestrator.py
"""
Single-file LLM Agent Orchestrator
Usage:
  export OPENAI_API_KEY="sk-..."   # ensure set
  python agent_orchestrator.py "Build a single-file Snake game that runs in the browser"
"""
import os, sys, json, time, re, hashlib
from datetime import datetime
from pathlib import Path
from openai import OpenAI
from typing import Dict, Any

# Optional pretty printing
try:
    from rich.console import Console
    from rich.markdown import Markdown
    console = Console()
    def pretty_print(prefix, text):
        console.rule(f"[bold]{prefix}")
        console.print(Markdown(text if isinstance(text, str) else str(text)))
except Exception:
    console = None
    def pretty_print(prefix, text):
        print(f"\n--- {prefix} ---")
        print(text)

# ------------ Config ------------
LLM_DEFAULT = "gpt-4o-mini"   # change to one you have access to
MAX_CODER_RETRIES = 2
OUTPUT_ROOT = Path("agent_outputs")
TIMEOUT_SECONDS = 120  # not used directly but for later extensions

# Initialize client (reads OPENAI_API_KEY from env)
if not os.getenv("OPENAI_API_KEY", "").startswith("sk-"):
    print("ERROR: OPENAI_API_KEY not found. Export your key and re-run.")
    sys.exit(1)
client = OpenAI()

# ------------- Utilities -------------
def now_ts():
    return datetime.utcnow().strftime("%Y%m%dT%H%M%S")

def run_id_from_req(requirement: str):
    h = hashlib.sha1(requirement.encode()).hexdigest()[:8]
    return f"run-{now_ts()}-{h}"

def save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2))

def write_file(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def call_llm(messages, model=LLM_DEFAULT, temperature=0.12, max_tokens=1600) -> str:
    """
    Robust wrapper around client.chat.completions.create
    Returns the assistant text content (string).
    """
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        # Access content
        content = resp.choices[0].message.content
        return content
    except Exception as e:
        # Return explicit error string so calling code can handle retries
        return f"<<LLM_ERROR: {repr(e)}>>"

# ------------- Agent prompts -------------
def planner_prompt(requirement: str) -> list:
    system = (
        "You are Planner, an expert product manager and technical planner. "
        "You must take a raw requirement and produce a short specification, "
        "a concise 4-step plan with deliverables, and suggest an output filename "
        "(single file) and the expected runtime/validation method. Be precise."
    )
    user = f"Requirement: {requirement}\n\nOutput format (JSON): {{'summary':'...', 'user_stories':[...],'plan':['step1','step2'], 'filename':'index.html'|'app.py', 'validation':'html'|'python'}}"
    return [{"role":"system","content":system}, {"role":"user","content":user}]

def coder_prompt(spec: Dict[str,Any], filename_hint: str) -> list:
    system = (
        "You are Coder: a pragmatic, concise engineer. Produce production-ready single-file code "
        "matching the specification. Return only the raw file content (no extra commentary)."
    )
    user = (
        f"SPEC:\n{json.dumps(spec, indent=2)}\n\n"
        f"Filename hint: {filename_hint}\n\n"
        "If generating HTML, include inline CSS and JS. If generating Python (Flask), produce a runnable single-file app. "
        "Keep code clear and include short inline comments. Do not include any non-code text outside the file."
    )
    return [{"role":"system","content":system}, {"role":"user","content":user}]

def qa_prompt(code_text: str, validation: str) -> list:
    system = "You are QA: find bugs, edge-cases, and security issues in the provided code. Provide a concise JSON with keys: 'ok':bool, 'issues':[...], 'fix_advice':'short text'."
    user = f"Validation target: {validation}\n\nCODE:\n{code_text[:8000]}"
    return [{"role":"system","content":system}, {"role":"user","content":user}]

# --------------- Validators ----------------
def validate_html(content: str) -> (bool, str):
    if "<html" in content.lower() and "<script" in content.lower():
        # quick smoke checks
        return True, ""
    return False, "Missing <html> or <script> tags."

def validate_python(content: str) -> (bool, str):
    # attempt to compile (safely)
    try:
        compile(content, "<string>", "exec")
        return True, ""
    except Exception as e:
        return False, f"Python compile error: {e}"

# --------------- Main orchestrator ---------------
def orchestrate(requirement: str, run_name: str=None):
    run_name = run_name or run_id_from_req(requirement)
    outdir = OUTPUT_ROOT / run_name
    outdir.mkdir(parents=True, exist_ok=True)

    transcript = {"requirement": requirement, "steps": [], "run_name": run_name}
    # 1) Planner
    pretty_print("[Planner] Starting", requirement)
    plan_msgs = planner_prompt(requirement)
    planner_out = call_llm(plan_msgs, max_tokens=800)
    # attempt to parse JSON from planner output
    parsed = None
    try:
        # find first JSON-like block
        jmatch = re.search(r"\{.*\}", planner_out, flags=re.DOTALL)
        if jmatch:
            parsed = json.loads(jmatch.group(0))
    except Exception:
        parsed = None

    if parsed is None:
        # fallback: create a minimal spec
        parsed = {
            "summary": requirement[:200],
            "user_stories": ["Auto-generated user story."],
            "plan": ["spec","code","qa","deliver"],
            "filename": "index.html",
            "validation": "html"
        }

    transcript["planner"] = {"raw": planner_out, "parsed": parsed}
    write_file(outdir / "planner.txt", planner_out)
    pretty_print("[Planner] Produced spec", json.dumps(parsed, indent=2))

    # decide filename and validation
    filename = parsed.get("filename") or ("index.html" if parsed.get("validation","").lower()=="html" else "app.py")
    validation = parsed.get("validation","html").lower()

    # 2) Coder (with retries)
    code_text = None
    coder_attempt = 0
    last_qa = None
    while coder_attempt <= MAX_CODER_RETRIES:
        coder_attempt += 1
        pretty_print("[Coder]", f"Attempt {coder_attempt}: generating {filename} ...")
        coder_msgs = coder_prompt(parsed, filename)
        coder_out = call_llm(coder_msgs, max_tokens=2400)
        # try to extract code block if wrapped
        if "```" in coder_out:
            parts = re.split(r"```(?:\w+)?", coder_out)
            candidates = [p.strip() for p in parts if len(p.strip())>0]
            code_text = max(candidates, key=len) if candidates else coder_out.strip()
        else:
            code_text = coder_out.strip()

        write_file(outdir / f"raw_coder_attempt_{coder_attempt}.txt", coder_out)
        write_file(outdir / filename, code_text)
        transcript.setdefault("coder_attempts", []).append({"attempt": coder_attempt, "raw": coder_out})

        pretty_print("[Coder] Generated code (truncated preview)", code_text[:1000])

        # 3) QA
        pretty_print("[QA] Running checks", f"Validation: {validation}")
        qa_msgs = qa_prompt(code_text, validation)
        qa_out = call_llm(qa_msgs, max_tokens=800)
        # try to parse QA json
        qa_parsed = None
        try:
            jmatch = re.search(r"\{.*\}", qa_out, flags=re.DOTALL)
            if jmatch:
                qa_parsed = json.loads(jmatch.group(0))
        except Exception:
            qa_parsed = None

        if qa_parsed is None:
            # heuristic: if QA says "ok" in text
            qa_parsed = {"ok": ("ok" in qa_out.lower() or "no issues" in qa_out.lower()), "issues": [qa_out[:800]], "fix_advice": qa_out[:400]}

        last_qa = qa_parsed
        transcript.setdefault("qa", []).append({"attempt": coder_attempt, "raw": qa_out, "parsed": qa_parsed})
        write_file(outdir / f"qa_attempt_{coder_attempt}.txt", qa_out)
        pretty_print("[QA] Report", json.dumps(qa_parsed, indent=2))

        # local validation (fast)
        local_ok, local_msg = (True, "")
        if validation == "html":
            local_ok, local_msg = validate_html(code_text)
        elif validation == "python":
            local_ok, local_msg = validate_python(code_text)
        else:
            local_ok, local_msg = True, ""

        if qa_parsed.get("ok", False) and local_ok:
            pretty_print("[SYSTEM]", f"Code accepted on attempt {coder_attempt}")
            break

        # else, if we have retries left, call fixer/coder again with advice
        if coder_attempt <= MAX_CODER_RETRIES:
            advice = qa_parsed.get("fix_advice") or qa_parsed.get("issues", ["Please improve code"])[0]
            pretty_print("[Fixer]", f"Applying fix advice: {advice[:300]}")
            # Create a guidance message to coder: include previous code and advice
            fix_prompt = {
                "role":"user",
                "content": f"Previous code:\n{code_text[:8000]}\n\nQA advice: {advice}\n\nPlease produce a corrected version of the file only."
            }
            fix_msgs = [{"role":"system","content":"You are Coder. Apply the following QA advice to the previous code and output corrected file only."}, fix_prompt]
            fix_out = call_llm(fix_msgs, max_tokens=2400)
            # treat as next coder_out (loop continues)
            coder_out = fix_out
            if "```" in coder_out:
                parts = re.split(r"```(?:\w+)?", coder_out)
                candidates = [p.strip() for p in parts if len(p.strip())>0]
                code_text = max(candidates, key=len) if candidates else coder_out.strip()
            else:
                code_text = coder_out.strip()
            write_file(outdir / f"fixed_attempt_{coder_attempt}.txt", coder_out)
            write_file(outdir / filename, code_text)
            # continue loop (QA will run again)
        else:
            pretty_print("[SYSTEM]","Max retries exhausted. Marking as failed.")
            break

    # End coder loop
    write_file(outdir / f"final_{filename}", code_text or "")
    transcript["final"] = {"filename": filename, "code_preview": (code_text or "")[:2000], "qa": last_qa}
    save_json(outdir / "transcript.json", transcript)
    pretty_print("[SYSTEM]","Run complete. Artifacts saved to: " + str(outdir.resolve()))
    return outdir.resolve()

# ----------------- CLI -----------------
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python agent_orchestrator.py \"<requirement>\"")
        sys.exit(1)
    requirement = " ".join(sys.argv[1:]).strip()
    rundir = orchestrate(requirement)
    print("\nFinal artifacts at:", rundir)
    print("You can inspect the planner, coder and qa outputs in that folder.")