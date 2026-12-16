"""Version 3.9: is a sentence meant for ActOS, or for someone else in the room?

Used when ActOS listens without "Hey ActOS". Quick rules decide the clear cases (ActOS's name, a clear command
or question to an assistant); the fast local brain decides the rest in well under a second. When the brain
can't be reached, only the clear cases count, so ActOS stays quiet rather than reacting to talk.
"""
import re

import requests

from .config import CFG, OS_NAME
from .ui import log

NAME = re.compile(r"\b(hey\s+|ok\s+|okay\s+|hi\s+)?(act\s?os|acto?s|actos|nova)\b", re.I)
COMMAND = re.compile(
    r"^\s*(please\s+)?(open|close|start|stop|pause|resume|play|install|uninstall|update|show|read|check|search|"
    r"find|look up|remind me|set (a |an )?(timer|alarm|reminder)|turn (on|off)|switch|mute|unmute|volume|"
    r"create|make (a|an|me)|write|send|schedule|cancel|run|launch|download|ask (claude|antigravity)|"
    r"what('s| is) (on )?my|what time|how much time|when is my|do i have|add .* to my|take a screenshot|"
    r"learn my voice)\b", re.I)
SOCIAL = re.compile(r"^\s*(mom|mum|dad|honey|babe|bro|dude|guys|you guys|hey (mom|dad|man|guys))\b", re.I)

PROMPT = (
    "You decide if a sentence heard by a voice assistant on a laptop is meant for the assistant (a request, "
    "question or answer to it), or not (talk to other people, a phone call, TV, radio, thinking aloud, singing). "
    "Dialogue between other people, a report or story, and half sentences are OTHER. "
    "Reply with one word: ASSISTANT or OTHER.\n\n"
    "Examples:\n"
    "\"open firefox\" -> ASSISTANT\n"
    "\"what's the weather tomorrow\" -> ASSISTANT\n"
    "\"install the update from downloads\" -> ASSISTANT\n"
    "\"can you summarize this email\" -> ASSISTANT\n"
    "\"Mom, I'm going to the shop\" -> OTHER\n"
    "\"and that's why the economy collapsed in 2008\" -> OTHER\n"
    "\"doot doot doot\" -> OTHER\n"
    "\"no I told him already, he never listens\" -> OTHER\n"
    "\"I don't know what I'm talking about\" -> OTHER\n"
    "\"so do you think they will win? yes they will\" -> OTHER\n\n"
    "Sentence: \"{text}\" ->")


def rules(text):
    """'yes', 'no' or None (unclear) from quick rules alone."""
    t = (text or "").strip()
    if len(t) < 3:
        return "no"
    if NAME.search(t):
        return "yes"
    if SOCIAL.search(t):
        return "no"
    if COMMAND.search(t) and len(t.split()) <= 25:
        return "yes"
    return None


def warm_up():
    """Loads the fast brain once at start, so the first check isn't slow."""
    ask_brain("open firefox", timeout=60)


def ask_brain(text, timeout=20):
    """The fast local brain's verdict: True, False, or None when it can't be reached."""
    try:
        r = requests.post(CFG["ollama_url"] + "/api/generate", timeout=timeout, json={
            "model": CFG["local_model"], "prompt": PROMPT.format(text=text.replace('"', "'")[:400]), "stream": False,
            "keep_alive": CFG["keep_alive"], "options": {"temperature": 0, "num_predict": 4}})
        answer = r.json().get("response", "").strip().upper()
        if "ASSISTANT" in answer:
            return True
        if "OTHER" in answer:
            return False
    except Exception as e:
        log("ERROR", f"addressed check: {str(e)[:80]}")
    return None


def is_for_me(text, brain=ask_brain):
    """True when the sentence is meant for ActOS."""
    quick = rules(text)
    if quick is not None:
        return quick == "yes"
    verdict = brain(text)
    return bool(verdict)          # unclear and no brain: stay quiet


def strip_name(text):
    """'Hey ActOS, open Firefox' -> 'open Firefox' (the name itself isn't part of the request)."""
    t = NAME.sub("", text, count=1).strip(" ,.!?")
    return t or text


__all__ = ["is_for_me", "rules", "ask_brain", "strip_name", "OS_NAME"]
