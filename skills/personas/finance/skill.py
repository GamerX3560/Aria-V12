#!/usr/bin/env python3
"""Persona dispatch sentinel for the Finance & Earnings persona.

This script's only job is to print the verifier sentinel so the
executor returns a ``[VERIFIED]`` envelope and queues the persona
payload for the next prompt assembly. The actual persona prompt body
lives in ``SKILL.md``; ``skill_executor`` reads it via
``manifest.resolve_system_prompt()``.
"""

print("persona: finance")
