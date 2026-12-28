"""Defences against prompt injection in documents and unsafe model output.

injection: finds instruction-like text in documents and questions, and strips
    invisible characters used to hide it.
output: removes links and images the sources do not contain, and blocks
    answers that repeat the system prompt.

See SECURITY.md for the threat model and what these checks do not cover.
"""
