import os
import pptx
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE

PPTX_PATH = r"c:\Users\DeviPavithraR\Documents\arffy-ai-rj\docs\presentation\ai_rj_technologies_presentation.pptx"
os.makedirs(os.path.dirname(PPTX_PATH), exist_ok=True)

# Color Palette
COLOR_NAVY = RGBColor(11, 61, 145)      # Primary Arffy Navy #0b3d91
COLOR_DARK = RGBColor(30, 41, 59)       # Slate 800 #1e293b
COLOR_GRAY = RGBColor(100, 116, 139)    # Slate 500 #64748b
COLOR_LIGHT_BG = RGBColor(248, 250, 252)# Slate 50 #f8fafc
COLOR_CARD_BG = RGBColor(241, 245, 249) # Slate 100 #f1f5f9
COLOR_ACCENT = RGBColor(3, 105, 161)    # Sky 700 #0369a1
COLOR_WHITE = RGBColor(255, 255, 255)
COLOR_BORDER = RGBColor(203, 213, 225)  # Slate 300 #cbd5e1

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)

blank_layout = prs.slide_layouts[6]

def add_header(slide, title_text, category_text="ARFFY AI-RJ TECHNOLOGY ARCHITECTURE"):
    # Header bar
    cat_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.4), Inches(11.7), Inches(0.3))
    tf_cat = cat_box.text_frame
    tf_cat.word_wrap = True
    p_cat = tf_cat.paragraphs[0]
    p_cat.text = category_text.upper()
    p_cat.font.size = Pt(10)
    p_cat.font.bold = True
    p_cat.font.color.rgb = COLOR_ACCENT

    title_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.65), Inches(11.7), Inches(0.7))
    tf_title = title_box.text_frame
    tf_title.word_wrap = True
    p_title = tf_title.paragraphs[0]
    p_title.text = title_text
    p_title.font.size = Pt(22)
    p_title.font.bold = True
    p_title.font.color.rgb = COLOR_NAVY

    # Divider line
    line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(1.4), Inches(11.733), Inches(0.02))
    line.fill.solid()
    line.fill.fore_color.rgb = COLOR_BORDER
    line.line.color.rgb = COLOR_BORDER

def add_card(slide, left, top, width, height, title, items, badge=""):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = COLOR_CARD_BG
    shape.line.color.rgb = COLOR_BORDER
    shape.line.width = Pt(1)

    tf = shape.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.2)
    tf.margin_right = Inches(0.2)
    tf.margin_top = Inches(0.2)
    tf.margin_bottom = Inches(0.2)

    # Title
    p0 = tf.paragraphs[0]
    p0.text = f"{title}  [{badge}]" if badge else title
    p0.font.bold = True
    p0.font.size = Pt(13)
    p0.font.color.rgb = COLOR_NAVY
    p0.space_after = Pt(8)

    # Items
    for item in items:
        p = tf.add_paragraph()
        p.text = f"• {item}"
        p.font.size = Pt(10.5)
        p.font.color.rgb = COLOR_DARK
        p.space_after = Pt(4)

# -------------------------------------------------------------
# SLIDE 1: Title Slide
# -------------------------------------------------------------
slide1 = prs.slides.add_slide(blank_layout)

bg1 = slide1.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
bg1.fill.solid()
bg1.fill.fore_color.rgb = COLOR_NAVY
bg1.line.fill.background()

tbox = slide1.shapes.add_textbox(Inches(1.2), Inches(2.0), Inches(10.9), Inches(3.2))
tf = tbox.text_frame
tf.word_wrap = True

p = tf.paragraphs[0]
p.text = "ARFFY AI-RJ"
p.font.size = Pt(40)
p.font.bold = True
p.font.color.rgb = COLOR_WHITE
p.space_after = Pt(10)

p2 = tf.add_paragraph()
p2.text = "Autonomous 24×7 AI Radio Jockey Station"
p2.font.size = Pt(24)
p2.font.color.rgb = RGBColor(186, 230, 253)
p2.space_after = Pt(20)

p3 = tf.add_paragraph()
p3.text = "Technical Architecture: Google ADK Multi-Agent, MCP Tool Fabric, RAG Knowledge Grounding, Audio DSP Ducking, and Local/K8s Model Hosting"
p3.font.size = Pt(13)
p3.font.color.rgb = RGBColor(226, 232, 240)
p3.space_after = Pt(15)

p4 = tf.add_paragraph()
p4.text = "Arffy Product Ecosystem | Engineering Deep-Dive | Repository: https://gitlab.arffys.com/arffy-products/arffy-ai-rj"
p4.font.size = Pt(11)
p4.font.color.rgb = RGBColor(148, 163, 184)

# -------------------------------------------------------------
# SLIDE 2: Playout Pipeline & Architectural Flow
# -------------------------------------------------------------
slide2 = prs.slides.add_slide(blank_layout)
add_header(slide2, "End-to-End Playout Architecture & Pipeline Flow")

add_card(slide2, Inches(0.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "1. Clock & Scheduling",
         [
             "Deterministic Clock: link, plain, break, plain, plain rotation pattern.",
             "Lookahead Buffer: Continuous 600s (10-min) audio queue in Liquidsoap.",
             "Track Selection: Selector with no-repeat artist and track rules.",
             "Context Assembler: Formats track metadata, facts, weather, and time.",
             "Source: orchestrator/station.py & library.py"
         ], badge="Core Engine")

add_card(slide2, Inches(4.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "2. AI Agentic Script Generation",
         [
             "Google ADK Multi-Agent: dj_agent, break_agent, moderation_agent.",
             "MCP Tool Standard: Music catalog, weather, and dedication servers.",
             "RAG Grounding: TF-IDF cosine similarity index for persona & trivia.",
             "Defense-in-Depth: Word budget, banned words, and song title check.",
             "Source: orchestrator/adk/ & rj_poc.py"
         ], badge="Intelligence")

add_card(slide2, Inches(8.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "3. Audio DSP & Live Broadcast",
         [
             "Neural TTS: Edge-TTS (en-IN-NeerjaNeural) / Piper local ONNX.",
             "Sidechain Ducking: FFmpeg filtergraph drops music -14dB during speech.",
             "EBU R128: -16 LUFS integrated broadcast normalization.",
             "Liquidsoap: Telnet dynamic queue (:1234) + safe fallback playlist.",
             "Icecast 2: MP3 stream mount on :8000/live.mp3."
         ], badge="Playout")

# -------------------------------------------------------------
# SLIDE 3: Google ADK Multi-Agent Architecture
# -------------------------------------------------------------
slide3 = prs.slides.add_slide(blank_layout)
add_header(slide3, "Google Agent Development Kit (ADK) Multi-Agent System")

add_card(slide3, Inches(0.8), Inches(1.7), Inches(5.6), Inches(2.5),
         "dj_agent (Song Intro Segment)",
         [
             "Writes the spoken line played over the song instrumental intro.",
             "Word budget computed dynamically from track's intro_ms.",
             "Emotional modulation: excited, warm, calm, playful.",
             "Structured Output: Pydantic DjLine schema (text, emotion, used_facts).",
             "Source: orchestrator/adk/agents/dj_agent.py"
         ], badge="On-Air")

add_card(slide3, Inches(6.9), Inches(1.7), Inches(5.6), Inches(2.5),
         "break_agent (Station ID & Dedications)",
         [
             "Produces station ID breaks with time, weather, and shout-outs.",
             "Queries Weather MCP server for current station temperature & sky.",
             "Consumes approved listener dedications from Listener MCP.",
             "Structured Output: Pydantic BreakLine schema.",
             "Source: orchestrator/adk/agents/break_agent.py"
         ], badge="On-Air")

add_card(slide3, Inches(0.8), Inches(4.5), Inches(5.6), Inches(2.5),
         "moderation_agent (Least-Privilege Guard)",
         [
             "Dedicated content filtering sub-agent.",
             "Enforces zero-tolerance policies on profanity, hate speech, and sensitive topics.",
             "Least-privilege isolation: has only moderate_text tool.",
             "dj_agent/break_agent invoke it as AgentTool before airing listener text.",
             "Source: orchestrator/adk/agents/moderation_agent.py"
         ], badge="Security")

add_card(slide3, Inches(6.9), Inches(4.5), Inches(5.6), Inches(2.5),
         "station_supervisor (Producer Ops Assistant)",
         [
             "Conversational interface for human station producers/admins.",
             "Reports live buffer depth, safe mode state, and now-playing metadata.",
             "Demonstrates Agent-as-Tool pattern: routes to dj_agent/break_agent.",
             "Can queue dedications into the moderation queue via submit_request.",
             "Source: orchestrator/adk/agents/station_supervisor.py"
         ], badge="Ops UI")

# -------------------------------------------------------------
# SLIDE 4: Model Context Protocol (MCP) Server Fabric
# -------------------------------------------------------------
slide4 = prs.slides.add_slide(blank_layout)
add_header(slide4, "Model Context Protocol (MCP) Standardized Tool Fabric")

add_card(slide4, Inches(0.8), Inches(1.7), Inches(2.7), Inches(5.2),
         "music_server.py",
         [
             "Stdio JSON-RPC MCP service.",
             "search_tracks: Free-text search by title, artist, or mood.",
             "get_track_facts: Returns verified trivia facts.",
             "pick_next_track: Enforces rotation rules (no repeat artist/song).",
             "Dynamic reload on disk file additions."
         ], badge="Catalog")

add_card(slide4, Inches(3.8), Inches(1.7), Inches(2.7), Inches(5.2),
         "weather_server.py",
         [
             "Stdio JSON-RPC MCP service.",
             "get_weather: Formats real-time conditions.",
             "Reads temperature, weather text, and humidity.",
             "Offline static fallback when internet/API is disconnected.",
             "Grounded injection into break_agent."
         ], badge="Context")

add_card(slide4, Inches(6.8), Inches(1.7), Inches(2.7), Inches(5.2),
         "listener_server.py",
         [
             "Stdio JSON-RPC MCP service.",
             "moderate_text: Evaluates dedication safety.",
             "next_dedication: Atomic FIFO queue consumer.",
             "submit_request: Producers queue listener requests.",
             "Backed by atomic data/requests.jsonl."
         ], badge="Interactivity")

add_card(slide4, Inches(9.8), Inches(1.7), Inches(2.7), Inches(5.2),
         "playout_server.py",
         [
             "Stdio JSON-RPC MCP service.",
             "station_status: Live telemetry inspector.",
             "Exposes buffered_s vs target_buffer_s.",
             "Safe mode and error counters.",
             "Used by station_supervisor for monitoring."
         ], badge="Telemetry")

# -------------------------------------------------------------
# SLIDE 5: Retrieval-Augmented Generation (RAG) Grounding
# -------------------------------------------------------------
slide5 = prs.slides.add_slide(blank_layout)
add_header(slide5, "Retrieval-Augmented Generation (RAG) & Zero-Hallucination")

add_card(slide5, Inches(0.8), Inches(1.7), Inches(5.6), Inches(5.2),
         "TF-IDF Vector Index Architecture (rag_store.py)",
         [
             "Zero-Dependency Math: Pure Python TF-IDF vector space with cosine similarity.",
             "Deterministic & Offline: No external embedding API calls, zero GPU requirement, instant testability.",
             "Knowledge Corpus: Indexes station persona bible (Nila), regional trivia, and track facts.",
             "Retrieval Interface: add(doc_id, text, **meta) and search(query, k=3, min_score=0.05).",
             "L2 Normalized Vectors: Guarantees cosine similarity computation in sub-millisecond time.",
             "Source: orchestrator/adk/rag_store.py"
         ], badge="RAG Store")

add_card(slide5, Inches(6.9), Inches(1.7), Inches(5.6), Inches(5.2),
         "Defense-in-Depth Fact Verification",
         [
             "Structured Output Citation: Agents return used_facts list in output schema.",
             "Independent Validator: rj_poc.check_script() checks output against context before approval.",
             "Hallucination Rejection: If an agent cites a fact not present in RAG or MCP, script is rejected.",
             "Retry Loop with Feedback: Up to 3 retries with specific error messages.",
             "Safe Template Fallback: If 3 retries fail, deterministic safe template is used.",
             "Zero Dead-Air Guarantee: Air-ready content is guaranteed under all failure modes."
         ], badge="Guardrails")

# -------------------------------------------------------------
# SLIDE 6: Broadcast Audio DSP & Sidechain Ducking
# -------------------------------------------------------------
slide6 = prs.slides.add_slide(blank_layout)
add_header(slide6, "Broadcast Audio DSP: Sidechain Ducking & EBU R128")

add_card(slide6, Inches(0.8), Inches(1.7), Inches(5.6), Inches(5.2),
         "Sidechain Compression Ducking",
         [
             "Instrumental Intro Speech: RJ speaks over intro before vocals begin.",
             "Sidechain Filter: FFmpeg sidechaincompress monitors TTS vocal track.",
             "Dynamic Attenuation: Drops music level by -14 dB (threshold: 0.125, ratio: 4).",
             "Smooth Enveloping: 15ms attack time prevents clicks; 250ms release restores music.",
             "Amix Stream Concat: amix=inputs=2:duration=first blends speech and music seamlessly.",
             "Source: orchestrator/rj_poc.py:duck_intro()"
         ], badge="DSP Filter")

add_card(slide6, Inches(6.9), Inches(1.7), Inches(5.6), Inches(5.2),
         "EBU R128 Loudness Broadcast Normalization",
         [
             "Broadcast Compliance: Commercial radio requires uniform perceptual loudness.",
             "loudnorm Filter: Target integrated loudness I = -16.0 LUFS.",
             "True Peak Limit: TP = -1.5 dBFS prevents inter-sample clipping on digital DACs.",
             "Loudness Range: LRA = 11.0 preserves musical dynamic contrast without ear fatigue.",
             "Format: FLAC 16-bit 44.1kHz lossless audio queued to Liquidsoap telnet.",
             "Result: Perfectly level transitions between speech, jingles, and songs."
         ], badge="Normalization")

# -------------------------------------------------------------
# SLIDE 7: AI Models & Local vs Kubernetes Hosting
# -------------------------------------------------------------
slide7 = prs.slides.add_slide(blank_layout)
add_header(slide7, "AI Models and Hosting Topology (Local Dev vs Kubernetes)")

add_card(slide7, Inches(0.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "Model Selection Matrix",
         [
             "Agentic LLM: Gemini 2.5 Flash / Pro (Google ADK) & Claude 3.5 Sonnet.",
             "Local Open LLM: Mistral 7B / Llama 3.1 8B / Qwen 2.5.",
             "Offline Deterministic: TemplateLLM (built-in, zero key).",
             "Neural TTS: Edge-TTS (en-IN-NeerjaNeural).",
             "Local Neural TTS: Piper ONNX (sub-second local synthesis).",
             "Audio Encoder: FFmpeg FLAC 44.1kHz."
         ], badge="Taxonomy")

add_card(slide7, Inches(4.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "Local Developer Hosting",
         [
             "Cloud API: GOOGLE_API_KEY in local.env for Gemini Flash.",
             "Local Ollama: docker run -p 11434:11434 ollama/ollama for Mistral 7B.",
             "Offline Template: LLM=template for zero-key instant local execution.",
             "Docker Compose: 3 containers (Icecast, Liquidsoap, Orchestrator).",
             "Fast Feedback: Automated pytest suite (60/60 tests)."
         ], badge="Workstation")

add_card(slide7, Inches(8.8), Inches(1.7), Inches(3.7), Inches(5.2),
         "Kubernetes (K8s) Production",
         [
             "GPU Node Pool: vLLM & Piper TTS on NVIDIA A10G / L4 GPUs.",
             "Autoscaling: KEDA autoscaler based on lookahead buffer depth.",
             "Liquidsoap StatefulSet: Dedicated audio pod with safe fallback.",
             "Ingress & TLS: /live.mp3 streaming mount on public 80/443.",
             "Secrets: External Secrets Operator / HashiCorp Vault integration."
         ], badge="Cloud Native")

# -------------------------------------------------------------
# SLIDE 8: Unified Product CLI (./airj, airj.ps1, airj.cmd)
# -------------------------------------------------------------
slide8 = prs.slides.add_slide(blank_layout)
add_header(slide8, "Unified Product CLI Architecture (./airj, airj.ps1, airj.cmd)")

add_card(slide8, Inches(0.8), Inches(1.7), Inches(5.6), Inches(5.2),
         "Arffy Unified Tri-Wrapper Pattern",
         [
             "Cross-Platform Parity: Identical commands across Windows, Linux, and macOS.",
             "Primary POSIX Bash (./airj): Strict set -euo pipefail for Linux/macOS/CI.",
             "PowerShell (airj.ps1): Native Windows process, background job, and PID control.",
             "Windows CMD (airj.cmd): Zero-config 3-line trampoline for Command Prompt.",
             "Status Banner: Uniform AIRJ_STATUS_WRAP logs exit code, time, and duration.",
             "Service Registry: scripts/service-names.txt centralizes port allocations."
         ], badge="CLI Architecture")

add_card(slide8, Inches(6.9), Inches(1.7), Inches(5.6), Inches(5.2),
         "Standardized Command Matrix",
         [
             "clean: Deletes __pycache__, .pytest_cache, and temporary build files.",
             "clean-sweep: Deep wipe of venv, caches, logs, and PID files.",
             "build: Initializes Python virtual environment & installs dependencies.",
             "start: Launches station stack in background via Docker Compose.",
             "run: Runs orchestrator in foreground for live dev & debugging.",
             "status: Probes TCP ports, running PIDs, and data/status.json buffer depth.",
             "test: Executes pytest automated test suites.",
             "web: Serves local web player UI on port 3000.",
             "deploy: Builds production Docker containers or applies K8s manifests."
         ], badge="Commands")

# -------------------------------------------------------------
# SLIDE 9: AI Multi-Agent Boilerplate Architecture
# -------------------------------------------------------------
slide_bp = prs.slides.add_slide(blank_layout)
add_header(slide_bp, "Reusable AI Multi-Agent Boilerplate Core (adk/core/)")

add_card(slide_bp, Inches(0.8), Inches(1.7), Inches(5.6), Inches(5.2),
         "Boilerplate Core Primitives (adk/core/)",
         [
             "agent_builder.py: Standardized create_agent() factory with Pydantic output schemas, model fallback, and as_agent_tool() wrappers.",
             "mcp_builder.py: Reusable create_mcp_server() for publishing domain microservices over stdio JSON-RPC.",
             "rag_engine.py: Domain-agnostic GenericVectorStore with TF-IDF cosine similarity and sub-millisecond retrieval.",
             "guardrails.py: OutputGuardrail & run_with_retry() harness for automated retry-with-feedback and deterministic safe fallback.",
             "Architecture Guide: docs/architecture/AI_MULTI_AGENT_BOILERPLATE.md.",
             "Automated Testing: tests/test_core_boilerplate.py verifies all primitives in 3 seconds."
         ], badge="Core Primitives")

add_card(slide_bp, Inches(6.9), Inches(1.7), Inches(5.6), Inches(5.2),
         "Cross-Product Reusability (Arffy Ecosystem)",
         [
             "HRMS AI Assistant: Plug HR policy docs into GenericVectorStore; bind leave DB tools via MCP; create leave_approval_agent.",
             "HMS Healthcare Agent: Ground clinical guidelines with RAG; expose bed/lab tools via MCP; enforce strict patient safety guardrails.",
             "FOWMS Field Operations: Ingest equipment manuals into RAG; query IoT telemetry via MCP; route alerts to supervisor.",
             "HRSAAS Talent Matcher: Resume ranking via TF-IDF vector similarity; interview question generation via specialized agents.",
             "Zero Replica Code: Shared core primitives eliminate copy-paste boilerplate across product repositories."
         ], badge="Extensibility")

# -------------------------------------------------------------
# SLIDE 10: Technical Summary & Key Milestones
# -------------------------------------------------------------
slide9 = prs.slides.add_slide(blank_layout)
add_header(slide9, "Technical Summary & Production Readiness")

add_card(slide9, Inches(0.8), Inches(1.7), Inches(11.733), Inches(5.2),
         "Key Architectural Achievements & Production Metrics",
         [
             "Decoupled Agent Reasoning: Specialized dj_agent, break_agent, and moderation_agent under Google ADK.",
             "Standardized Tool Protocol: Model Context Protocol (MCP) stdio servers decouple database/runtime state from LLM logic.",
             "Zero-Hallucination Guarantee: Offline TF-IDF RAG knowledge base + defense-in-depth citation verification.",
             "Professional Radio DSP: Sub-second FFmpeg sidechain ducking and EBU R128 (-16 LUFS) broadcast normalization.",
             "Resilient Playout: Continuous 600s lookahead buffer feeding Liquidsoap telnet dynamic queue with safe fallback loop.",
             "Multi-Cloud & Air-Gapped Portability: Seamless switching between Cloud APIs (Gemini/Claude), Local LLMs (Ollama/vLLM), and Offline Templates.",
             "Production Verification: 60/60 automated pytest test cases passing covering DSP ducking, ADK integration, and health checks.",
             "Universal DevOps Entry Point: Unified ./airj CLI aligned with the Arffy product ecosystem (HRMS, HMS, FOWMS, HRSAAS).",
             "GitLab Repository: https://gitlab.arffys.com/arffy-products/arffy-ai-rj"
         ], badge="Enterprise Ready")

prs.save(PPTX_PATH)
print(f"Presentation successfully generated at: {PPTX_PATH}")
