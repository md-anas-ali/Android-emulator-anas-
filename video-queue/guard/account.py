"""Account security: recognise challenges and warnings. It never taps or solves them."""
import re
import xml.etree.ElementTree as ET
from . import Intervention

PATTERNS = {
    "captcha": r"captcha|not a robot|আপনি রোবট নন",
    "security_challenge": r"verify (it.?s|that it.?s) you|verify your (identity|account|phone)|2-step verification|unusual (activity|traffic)|suspicious (activity|sign)|security (alert|check)|আপনার পরিচয় যাচাই",
    "account_warning": r"account (has been |is )?(suspended|disabled|terminated|restricted)|community guidelines (strike|warning)|violates? (our )?(community guidelines|terms)",
    "platform_limit": r"(daily )?(upload|generation) limit|reached (your|the) limit|too many requests|try again (tomorrow|later)",
}

def inspect(xml, ignore=()):
    """Raise Intervention if the screen shows a challenge. Nodes echoing our own text are skipped."""
    for n in ET.fromstring(xml).iter("node"):
        for t in (n.get("text"), n.get("content-desc")):
            if not t or any(v and v in t for v in ignore): continue
            for kind, rx in PATTERNS.items():
                if re.search(rx, t, re.I): raise Intervention(kind, t[:120])
