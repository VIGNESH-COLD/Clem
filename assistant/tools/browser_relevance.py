"""Conservative lexical matching of search result titles and URLs."""
import re
from urllib.parse import unquote
from assistant.tools.web import validate_url


def relevant_url(query, candidates):
    terms = set(re.findall(r"[a-z0-9]+", query.lower())) - {"a", "an", "the", "for", "and", "to", "of"}
    if not terms:
        return None
    best, best_score = None, 0
    for candidate in candidates or []:
        url = candidate.get("url", "")
        try:
            validate_url(url)
        except ValueError:
            continue
        words = set(re.findall(r"[a-z0-9]+", (candidate.get("title", "") + " " + unquote(url)).lower()))
        score = len(terms & words) / len(terms)
        if score >= .75 and score > best_score:
            best, best_score = url, score
    return best
