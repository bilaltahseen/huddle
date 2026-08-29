"""Recap generation: a separate model call over the transcript.

Not wired into the job runner yet — the build order is transcript first, and a
recap over a transcript anyone would need to hand-fix is not worth generating.
The schema and prompt live here because they are the contract that work will be
built against.
"""
