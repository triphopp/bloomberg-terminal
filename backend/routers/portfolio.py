"""
Portfolio research notes (Obsidian) — extracted from main.py.
"""
import json
import logging
import re
from datetime import datetime

import requests
import yaml
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from cache import TTLCache
from config import (
    SOURCES_DIR,
    OBSIDIAN_WIKI_DIR,
    OLLAMA_URL,
    CLAUDE_API_KEY,
    CLAUDE_MODEL,
    CLAUDE_MAX_TOKENS,
)
from db import get_db

logger = logging.getLogger("portfolio")

router = APIRouter()

_sources_cache = TTLCache(ttl=300, maxsize=50)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split YAML frontmatter from body. Returns ({}, text) if no frontmatter."""
    if not text.startswith("---"):
        return {}, text
    lines = text.split("\n")
    try:
        end = next(i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---")
    except StopIteration:
        return {}, text
    fm_raw = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1:]).lstrip("\n")
    try:
        fm = yaml.safe_load(fm_raw) or {}
    except Exception:
        fm = {}
    return fm if isinstance(fm, dict) else {}, body


def _parse_thesis_sections(body: str) -> dict[str, str]:
    """Split thesis markdown body into labelled sections by ## headers."""
    sections: dict[str, str] = {}
    current_key = "preamble"
    current_lines: list[str] = []

    for line in body.split("\n"):
        if line.startswith("## "):
            if current_lines:
                sections[current_key] = "\n".join(current_lines).strip()
            title = line[3:].strip().lower()
            if "claim" in title:
                key = "claim"
            elif "condition" in title or "killer" in title:
                key = "condition_killers"
            elif "catalyst" in title:
                key = "catalysts"
            elif "valuation" in title:
                key = "valuation"
            elif "compelling" in title or "น่าสนใจ" in title:
                key = "compelling"
            elif "supporting" in title or "evidence" in title:
                key = "supporting_evidence"
            elif "challenge" in title:
                key = "challenges"
            elif "key risk" in title or "risk" in title:
                key = "key_risks"
            elif "related" in title:
                key = "related"
            elif "source" in title:
                key = "sources"
            else:
                key = re.sub(r"[^a-z0-9_]", "_", title)[:40]
            current_key = key
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        sections[current_key] = "\n".join(current_lines).strip()
    return sections


def _parse_condition_killers(text: str) -> list[dict]:
    """Parse Condition Killers section into structured KO cards."""
    kos = []
    # Split on H3 headers: "### KO #N: Title" or "### ❌ N. Title"
    blocks = re.split(r"\n(?=### (?:KO #\d+|❌ \d+\.|❌ \w+\.))", text)
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        header_match = re.match(
            r"### (?:KO #(\d+)[:\s]+|❌ (\d+)\.\s+|❌ (\w+)\.\s*)(.+)", block
        )
        if not header_match:
            continue
        ko_id = (
            header_match.group(1)
            or header_match.group(2)
            or header_match.group(3)
            or "?"
        )
        title = header_match.group(4).strip()
        content = block[header_match.end():].strip()

        prob_match = re.search(
            r"\*\*ความน่าจะเป็น[^*]*\*\*[:\s]*(.+?)(?:\n|$)", content
        )
        probability = prob_match.group(1).strip() if prob_match else ""

        monitor_match = re.search(
            r"\*\*(?:เงื่อนไขที่ต้องสังเกต|Monitor)[^*]*\*\*[:\s]*(.+?)(?:\n\n|$)",
            content,
            re.DOTALL,
        )
        monitor = monitor_match.group(1).strip() if monitor_match else ""

        kos.append(
            {
                "id": ko_id,
                "title": title,
                "content": content,
                "probability": probability,
                "monitor": monitor,
            }
        )
    return kos


def _find_relevant_sources(symbol: str, max_total_chars: int = 10_000) -> list[dict]:
    """Find source .md files relevant to a symbol (matches tags or filename).

    Returns list of dicts sorted by date (newest first), each containing:
      file, title, source_type, original_date, authors, excerpt
    Total excerpt chars are capped at max_total_chars to fit Ollama context windows.
    """
    sym = symbol.upper()
    cache_key = f"sources:{sym}"
    cached = _sources_cache.get(cache_key)
    if cached is not None:
        return cached

    if not SOURCES_DIR.exists():
        return []

    candidates = []
    for path in SOURCES_DIR.glob("*.md"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            fm, body = _parse_frontmatter(text)
            tags_upper = [str(t).upper() for t in (fm.get("tags") or [])]

            # Include if symbol is in tags OR file stem contains symbol
            if sym not in tags_upper and sym not in path.stem.upper():
                continue

            # Extract the most useful sections for research context
            sections = _parse_thesis_sections(body)
            excerpt_parts = []
            for sec_key in ("abstract", "key_claims", "investment_relevance", "investment_thesis"):
                content = sections.get(sec_key, "").strip()
                if content:
                    # Cap each section at 2 000 chars to prevent single-source domination
                    excerpt_parts.append(content[:2_000])

            # Fallback: first 1 500 chars of body if no structured sections found
            if not excerpt_parts:
                excerpt_parts.append(body[:1_500])

            original_date = str(
                fm.get("original_date") or fm.get("date_ingested") or ""
            )
            candidates.append({
                "file":          path.name,
                "title":         fm.get("title") or path.stem,
                "source_type":   fm.get("source_type") or fm.get("type") or "",
                "original_date": original_date,
                "authors":       fm.get("authors") or [],
                "tags":          fm.get("tags") or [],
                "excerpt":       "\n\n".join(excerpt_parts),
                "char_count":    len(body),
            })
        except Exception as exc:
            logger.warning(f"sources: {path.name}: {exc}")

    # Newest first
    candidates.sort(key=lambda x: x["original_date"], reverse=True)

    # Budget: add sources until we exceed max_total_chars
    result: list[dict] = []
    total = 0
    for c in candidates:
        size = len(c["excerpt"])
        if total + size > max_total_chars and result:
            break
        result.append(c)
        total += size

    _sources_cache.set(cache_key, result)
    return result


def _build_sources_block(sources: list[dict]) -> str:
    """Format sources list into a readable context block for the LLM prompt."""
    if not sources:
        return ""
    parts = []
    for i, s in enumerate(sources, 1):
        date_str = f" ({s['original_date']})" if s["original_date"] else ""
        author_str = f" — {', '.join(s['authors'][:2])}" if s.get("authors") else ""
        header = f"--- SOURCE {i}: {s['title']}{date_str}{author_str} ---"
        parts.append(f"{header}\n{s['excerpt']}")
    return (
        "=== RESEARCH SOURCES (Claude-analyzed notes from Obsidian vault) ===\n"
        "Use these as PRIMARY evidence. Prioritise recent sources over general knowledge.\n\n"
        + "\n\n".join(parts)
        + "\n\n"
    )


def _thesis_from_db(symbol: str) -> dict | None:
    """Most recently touched non-deleted thesis for a symbol (the THESES tab's source)."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM theses WHERE UPPER(symbol) = ? AND deleted_at IS NULL "
            "ORDER BY COALESCE(updated_at, created_at) DESC LIMIT 1",
            (symbol.upper(),),
        ).fetchone()
    return dict(row) if row else None


def _save_research_note(
    symbol: str,
    content: str,
    date: str,
    sources_meta: list[dict] | None = None,
) -> None:
    """Save AI research output as a markdown note in Obsidian vault."""
    try:
        research_dir = OBSIDIAN_WIKI_DIR / "research"
        research_dir.mkdir(parents=True, exist_ok=True)
        # Security: symbol/date are user-influenced — strip anything that could
        # escape research_dir (path separators, '..', etc.) before building name.
        safe_symbol = re.sub(r"[^A-Za-z0-9._-]", "", symbol)[:32] or "UNKNOWN"
        safe_date = re.sub(r"[^0-9-]", "", date)[:10]
        filename = f"{safe_symbol}-KO-Research-{safe_date}.md"
        note_path = (research_dir / filename).resolve()
        if research_dir.resolve() not in note_path.parents:
            logger.warning(f"research: Rejected unsafe note path: {note_path}")
            return

        # Build sources citation block
        sources_section = ""
        if sources_meta:
            citations = "\n".join(
                f"- [[{s['file'].replace('.md', '')}]] ({s['date']})"
                for s in sources_meta
            )
            sources_section = f"\n\n## Sources Used\n{citations}\n"

        header = f"""---
title: "KO Research: {symbol} — {date}"
type: research
symbol: {symbol}
date: {date}
sources_count: {len(sources_meta) if sources_meta else 0}
tags: [research, condition-killers, {symbol.lower()}]
---

# Condition Killer Analysis: {symbol}
*Generated: {date} | Sources: {len(sources_meta) if sources_meta else 0} Obsidian notes*
{sources_section}
## Analysis

"""
        note_path.write_text(header + content, encoding="utf-8")
        logger.info(f"research: Saved note: {note_path}")
    except Exception as exc:
        logger.warning(f"research: Failed to save note: {exc}")


# ── Pydantic models ──────────────────────────────────────────────────────────

class ResearchRequest(BaseModel):
    symbol: str
    model: str = "llama3.2"
    provider: str = "ollama"   # "ollama" | "claude"
    claude_api_key: str = ""   # override ANTHROPIC_API_KEY if provided
    save_to_obsidian: bool = True
    use_sources: bool = True   # inject Obsidian source notes as context


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.post("/api/portfolio/research")
def portfolio_research(req: ResearchRequest):
    """Stream a multi-KO condition-killer analysis via Ollama or Claude API (SSE).

    When use_sources=True (default), relevant source notes from SOURCES_DIR are
    fetched and injected into the prompt as primary evidence, giving Ollama access
    to recent Claude-analyzed research instead of relying on training data alone.
    """
    sym = req.symbol.upper()
    thesis = _thesis_from_db(sym)
    if not thesis:
        return StreamingResponse(
            iter([f"data: {json.dumps({'error': f'No thesis found for {sym}', 'done': True})}\n\n"]),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    body = thesis.get("body") or ""
    sections = _parse_thesis_sections(body)
    kos = _parse_condition_killers(sections.get("condition_killers", ""))

    # A DB-native thesis rarely has a "## Claim" header — fall back to the body.
    thesis_claim = sections.get("claim", "") or f"{thesis.get('title') or ''}\n{body}"
    ko_list = "\n".join(
        f"KO #{ko['id']}: {ko['title']}\n  Monitor signals: {ko['monitor']}"
        for ko in kos
    ) if kos else "(no condition killers found in thesis)"

    # ── Gather relevant Obsidian source notes ─────────────────────────────
    sources: list[dict] = []
    if req.use_sources:
        sources = _find_relevant_sources(sym)

    sources_block = _build_sources_block(sources)
    sources_guidance = (
        "Base your analysis **primarily on the provided sources** above. "
        "Cite source titles when referencing specific data points. "
        "Only fall back to general knowledge when sources do not cover a KO."
        if sources else
        "No Obsidian source notes found for this symbol. "
        "Base your analysis on your training knowledge and flag where recent data is needed."
    )

    today = datetime.now().strftime("%Y-%m-%d")
    prompt = f"""You are an investment analyst. Today is {today}.

{sources_block}=== INVESTMENT THESIS: {sym} ===
{thesis_claim[:800]}

=== CONDITION KILLERS TO ANALYZE ===
{ko_list}

=== YOUR TASK ===
{sources_guidance}

For each Condition Killer, provide:
1. **Current Status**: Has this condition been triggered or shown early warning signs?
2. **Probability Change**: Higher / Lower / Unchanged vs. original estimate — and why?
3. **Evidence**: Specific data points from the sources (or training data) that support your view.
4. **Watch List**: 2-3 concrete signals to monitor next quarter.

Format as a section per KO (e.g., "## KO #1 — [Title]").
Be direct and evidence-based. Flag uncertainty clearly rather than speculating."""

    # Metadata event — sent once before tokens so the UI can show which sources were loaded
    sources_meta = [{"file": s["file"], "title": s["title"], "date": s["original_date"]} for s in sources]

    def _stream_ollama():
        # First event: sources metadata
        yield f"data: {json.dumps({'sources': sources_meta, 'token': '', 'done': False})}\n\n"
        try:
            with requests.post(
                f"{OLLAMA_URL}/api/generate",
                json={"model": req.model, "prompt": prompt, "stream": True},
                stream=True,
                timeout=300,
            ) as r:
                if not r.ok:
                    yield f"data: {json.dumps({'error': f'Ollama {r.status_code}', 'done': True})}\n\n"
                    return
                full_response: list[str] = []
                for line in r.iter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    token = chunk.get("response", "")
                    done = chunk.get("done", False)
                    full_response.append(token)
                    yield f"data: {json.dumps({'token': token, 'done': done})}\n\n"
                    if done:
                        if req.save_to_obsidian:
                            _save_research_note(sym, "".join(full_response), today, sources_meta)
                        break
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc), 'done': True})}\n\n"

    def _stream_claude():
        yield f"data: {json.dumps({'sources': sources_meta, 'token': '', 'done': False})}\n\n"
        try:
            import anthropic  # type: ignore
            api_key = req.claude_api_key or CLAUDE_API_KEY
            if not api_key:
                yield f"data: {json.dumps({'error': 'ANTHROPIC_API_KEY not set', 'done': True})}\n\n"
                return
            client = anthropic.Anthropic(api_key=api_key)
            full_response: list[str] = []
            with client.messages.stream(
                model=CLAUDE_MODEL,
                max_tokens=CLAUDE_MAX_TOKENS,
                messages=[{"role": "user", "content": prompt}],
            ) as stream:
                for token in stream.text_stream:
                    full_response.append(token)
                    yield f"data: {json.dumps({'token': token, 'done': False})}\n\n"
            yield f"data: {json.dumps({'token': '', 'done': True})}\n\n"
            if req.save_to_obsidian:
                _save_research_note(sym, "".join(full_response), today, sources_meta)
        except ImportError:
            yield f"data: {json.dumps({'error': 'anthropic package not installed. Run: pip install anthropic', 'done': True})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc), 'done': True})}\n\n"

    stream_fn = _stream_claude if req.provider == "claude" else _stream_ollama
    return StreamingResponse(
        stream_fn(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/portfolio/sources/{symbol}")
def list_sources_for_symbol(symbol: str):
    """List all Obsidian source notes relevant to a given stock symbol."""
    sym = symbol.upper()
    sources = _find_relevant_sources(sym)
    return {
        "symbol": sym,
        "sources": [
            {
                "file":          s["file"],
                "title":         s["title"],
                "source_type":   s["source_type"],
                "original_date": s["original_date"],
                "authors":       s["authors"],
                "char_count":    s["char_count"],
            }
            for s in sources
        ],
        "sources_dir": str(SOURCES_DIR),
    }


