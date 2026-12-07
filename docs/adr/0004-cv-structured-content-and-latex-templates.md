# ADR-0004: Structured CV content + Jinja-LaTeX templates + sandboxed Tectonic
**Status:** Accepted · **Date:** 2026-12-07

## Context
The brief requires separating content, personalisation and templates, forbids invented facts, wants the user's design preserved and wants LaTeX → PDF. Arbitrary user LaTeX isn't reliably parseable and is unsafe to compile.

## Decision
- `CvContent` / `LetterContent` Pydantic models are the only input to rendering. Every bullet carries `source_fact_ids`.
- Templates are Jinja2 with LaTeX-friendly delimiters (`\VAR{}`, `\BLOCK{}`, `\#{}`) and a mandatory escape filter.
- "Preserve my design" is a one-time, human-validated template conversion (P2), not per-application raw-LaTeX editing by the LLM.
- Compilation uses Tectonic in an isolated container: no network, no shell-escape, read-only FS, resource limits, pre-cached bundle.

## Alternatives
- LLM edits the user's .tex directly: rejected (fact drift, compile breakage, injection).
- HTML → PDF (WeasyPrint/Chromium): easier, but loses LaTeX quality and the user's existing assets. Kept as a possible second renderer behind `DocumentCompilerPort`.

## Consequences
+ Truthfulness is verifiable by construction. Templates are reusable and testable.
− Users' unusual designs need the conversion step. Some may map imperfectly.
