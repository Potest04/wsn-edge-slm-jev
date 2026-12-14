"""Translate an operator note into a bounded telemetry handling profile."""

from dataclasses import dataclass
from http.client import HTTPException
import json
import re
import time
from urllib.request import Request, urlopen


DURATIONS = (2, 4, 6, 8, 10, 12)
NUMBER_WORDS = dict(zip(("two", "four", "six", "eight", "ten", "twelve"), DURATIONS))
REQUEST = re.compile(
    r"\b(send|forward|keep|retain|preserve|give|provide|show|save|collect|transmit|"
    r"combine|condense|summarize|summarise|make|store|capture|needs?|requires?|wants?|"
    r"requests?|avoid|skip|omit|drop)\b|(?:^|[.,!]\s*|\bplease\s+)(record|report|log|display)\b"
    r"|(?:^|,)\s*please[.!]?$"
)
UNCERTAIN = re.compile(
    r"\b(if|unless|maybe|perhaps|possibly|might|may|pending|undecided|consider|"
    r"should we|could we|did you|did we|have you|was there|would need|would want|"
    r"or)\b"
)
NEGATION = re.compile(r"\b(don't|never|avoid|skip|omit|without|instead of|rather than|drop|no|not)\b")
REPORTED_OR_WITHDRAWN = re.compile(
    r"\b(cancel(?:led|ed)?|rejected|denied|withdrawn|revoke|disregard|ignore|"
    r"previously|yesterday|last night|said|says|quoted|used to|had to|"
    r"(?:was|were) (?:configured|supposed|set) to|"
    r"(?:asked|told|instructed|ordered|requested|directed)(?: \w+){0,3} to)\b"
)
PAST_OR_DELAYED = re.compile(
    r"\b(?:last|past|previous|preceding|prior|recent|earlier|after|in|every|within|before)$"
)
OTHER_ZONE = re.compile(
    r"\b(lobby|corridor|basement|warehouse|garage|office|kitchen|server room|"
    r"other (?:rooms?|zones?)|all (?:rooms?|zones?))\b"
)
RAW_TERMS = re.compile(
    r"\b(raw|individual|unaggregated|separately|sample[ -]by[ -]sample|reading[ -]by[ -]reading|one[ -]by[ -]one|"
    r"(?:each|every) (?:(?:lab|hall) )?(?:reading|measurement|sample))\b"
)
SUMMARY_TERMS = re.compile(r"\b(summary|summaries|aggregates?|averages?|rollups?)\b")
SCOPE_TIME = re.compile(
    r"(?<![\w.+-])(\d+(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"\s*(seconds?|secs?|s|minutes?|mins?|hours?|hrs?)\b"
)
COMPOUND_AMOUNT = re.compile(
    r"(?:\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(?:to|and)|"
    r"\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)(?:\s+and)?|"
    r"\d[.,/]|[+\-–—])\s*$"
)

SYSTEM = """Convert a building operator note into exactly one JSON object with fields zone, action, seconds.
Zones are lab and hall. Action raw means keep individual telemetry readings for review.
Action summary means aggregate readings. Use the requested duration in seconds (2, 4, 6, 8, 10, 12).
Only use an explicit, single zone and supported duration. A clear negative of one action with an
explicit request for the other is permitted. If there is no actionable request, or the scope, duration
or action is missing or ambiguous, output {"zone":"none","action":"none","seconds":0}.
Examples:
"Keep unaggregated lab readings for four seconds." -> {"zone":"lab","action":"raw","seconds":4}
"For eight seconds, send a hall summary only." -> {"zone":"hall","action":"summary","seconds":8}
"Hall ventilation just restarted." -> {"zone":"none","action":"none","seconds":0}
"""


@dataclass(frozen=True)
class Profile:
    zone: str
    action: str
    duration_s: int

    def __post_init__(self):
        if (self.zone not in ("lab", "hall") or self.action not in ("raw", "summary")
                or type(self.duration_s) is not int or self.duration_s not in DURATIONS):
            raise ValueError("Invalid operator profile")


def parse_profile(result):
    if not isinstance(result, dict) or set(result) != {"zone", "action", "seconds"}:
        raise ValueError("Expected zone, action, and seconds")
    zone, action, seconds = (result[key] for key in ("zone", "action", "seconds"))
    if zone == action == "none" and type(seconds) is int and seconds == 0:
        return None
    return Profile(zone, action, seconds)


def request_action(note):
    """Return a clear action, 'model' for a paraphrase, or None to decline."""
    note = " ".join(note.lower().replace("’", "'").split())
    if UNCERTAIN.search(note) or REPORTED_OR_WITHDRAWN.search(note):
        return None
    if "?" in note and not re.search(r"\b(?:can|could|will|would) you\b", note):
        return None
    # A time mentioned in background information cannot supply the request's duration.
    if not any(SCOPE_TIME.search(sentence) and REQUEST.search(sentence.strip())
               for sentence in re.split(r"[.!?;]", note)):
        return None
    requested, excluded = set(), set()
    for clause in re.split(r"[.,;!?]|\bbut\b", note):
        negative = NEGATION.search(clause)
        for action, terms in (("raw", RAW_TERMS), ("summary", SUMMARY_TERMS)):
            for match in terms.finditer(clause):
                if negative and negative.start() < match.start():
                    excluded.add(action)
                else:
                    requested.add(action)
    if not requested and not NEGATION.search(note):
        return "model"
    if len(requested) != 1 or requested & excluded:
        return None
    if NEGATION.search(note) and not excluded:
        return None
    return requested.pop()


def local_draft(note):
    """Resolve deterministic cases before reserving the single inference worker."""
    scope = explicit_scope(note)
    if not scope:
        return None, "scope_declined"
    action = request_action(note)
    if action is None:
        return None, "intent_declined"
    if action == "model":
        return None, "needs_model"
    zone, seconds = scope
    return Profile(zone, action, seconds), "keyword"


def keyword_profile(note):
    return local_draft(note)[0]


def grammar():
    def literal(text):
        return json.dumps(text)

    def profile(zones, actions, seconds):
        enum = lambda options: "(" + " | ".join(literal(json.dumps(option)) for option in options) + ")"
        return " ".join((
            literal('{"zone":'), enum(zones), literal(',"action":'), enum(actions),
            literal(',"seconds":'), enum(seconds), literal("}"),
        ))

    return "root ::= " + profile(("lab", "hall"), ("raw", "summary"), DURATIONS) + " | " + profile(
        ("none",), ("none",), (0,),
    )


def slm_profile(note, port):
    prompt = ("<|im_start|>system\n" + SYSTEM + "<|im_end|>\n"
              "<|im_start|>user\n" + note + "<|im_end|>\n<|im_start|>assistant\n")
    request = Request(f"http://127.0.0.1:{port}/completion", data=json.dumps({
        "prompt": prompt, "grammar": grammar(), "n_predict": 64, "temperature": 0,
        "seed": 1927, "cache_prompt": True,
    }).encode(), headers={"Content-Type": "application/json"})
    started = time.monotonic_ns()
    content = error = profile = None
    try:
        with urlopen(request, timeout=8) as response:
            content = json.load(response)["content"]
        profile = parse_profile(json.loads(content))
    except (HTTPException, OSError, KeyError, ValueError, TypeError) as exc:
        error = type(exc).__name__
    return profile, {"latency_ms": round((time.monotonic_ns() - started) / 1e6, 3),
                     "response": content, "error": error}


def explicit_scope(note):
    """Recognize only a single supported zone and duration before proposing a draft."""
    note = note.lower()
    zones = set(re.findall(r"\b(?:lab|hall)\b", note))
    times = list(SCOPE_TIME.finditer(note))
    if len(zones) != 1 or len(times) != 1 or OTHER_ZONE.search(note):
        return None
    match = times[0]
    prefix = note[:match.start()].rstrip()
    if COMPOUND_AMOUNT.search(prefix):
        return None
    # Only forward-looking durations can be represented by the next-window API.
    if PAST_OR_DELAYED.search(prefix):
        return None
    if re.match(r"\s+(?:ago|later|before|after|from now)\b", note[match.end():]):
        return None
    amount, units = match.groups()
    duration = int(amount) if amount.isdecimal() else NUMBER_WORDS.get(amount)
    if not units.startswith("s") or duration not in DURATIONS:
        return None
    return zones.pop(), duration


def checked_model_draft(note, port):
    profile, audit = slm_profile(note, port)
    detail = {**audit, "source": "model", "called_model": True}
    if profile and (profile.zone, profile.duration_s) != explicit_scope(note):
        return None, {**detail, "source": "scope_mismatch"}
    return profile, detail


def assisted_profile(note, port):
    start = time.monotonic_ns()
    profile, source = local_draft(note)
    detail = {"source": source, "called_model": False}
    if source == "needs_model":
        profile, detail = checked_model_draft(note, port)
    detail["latency_ms"] = round((time.monotonic_ns() - start) / 1e6, 3)
    return profile, detail
