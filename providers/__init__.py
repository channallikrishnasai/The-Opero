# Adapted from "Mark 57" by FatihMakes, licensed under CC BY-NC 4.0
# (https://creativecommons.org/licenses/by-nc/4.0/). Used with the owner's permission.
# Non-commercial use only. Modified for OPERO. See THIRD_PARTY_NOTICES.md.
"""Optional providers — local STT/LLM/TTS and non-Gemini APIs.

Nothing in the app imports this package unless the configuration selects a
provider, so an install that uses Gemini pays nothing for its presence. See
providers/base.py for the contract and why it points the way it does.
"""
