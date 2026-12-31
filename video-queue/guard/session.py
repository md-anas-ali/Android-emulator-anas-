"""Session health: detect a signed-out app or a revoked API token."""
import re
import xml.etree.ElementTree as ET
from . import Intervention

SIGNED_OUT = r"^sign in$|sign in to (continue|youtube|upload|create)|couldn.?t sign (you )?in|session (has )?expired|^সাইন ?ইন করুন$"

def inspect(xml):
    for n in ET.fromstring(xml).iter("node"):
        for t in (n.get("text"), n.get("content-desc")):
            if t and re.search(SIGNED_OUT, t, re.I): raise Intervention("session_expired", t[:120])
