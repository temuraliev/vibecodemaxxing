"""Local triage for digest candidates. Keep the raw feed and never decide publication."""

from datetime import date
import re

from radar_sources import publication_time


# A new release, incident or correction can give an old URL a new event date.
CHANGE = re.compile(
    r"\b(?:releas\w*|launch\w*|ship(?:s|ped|ping)?|updat\w*|upgrad\w*|revis\w*|patch\w*|"
    r"fix(?:ed|es)?|added|introduc\w*|deprecat\w*|break(?:s|ing)?|rolled out|rollout|"
    r"now|today|yesterday|withdr\w+|retract\w+|published|corrected|отозв\w*|опубликов\w*|"
    r"new (?:version|feature|release|results?|data|model)|is out|(?:v|version\s+)\d+(?:\.\d+)+|"
    r"релиз\w*|выш\w*|обнов\w*|запущ\w*|исправ\w*|добав\w*|новая версия)\b", re.I)
RISK = re.compile(
    r"\b(?:bug\w*|risk\w*|incidents?|fail\w*|wrong|loss|lost|leaks?|errors?|crash\w*|"
    r"regress\w*|outage\w*|vulnerab\w*|secur\w*|cve|warn\w*|broken|worse|slower|limits?|"
    r"negative|flaw\w*|drops?|loses?|dropped|not|never|cannot|unsafe|doesn.t|can.t|ошиб\w*|сбо\w*|уязвим\w*|"
    r"риск\w*|проблем\w*|отказ\w*|хуже|перестал\w*)\b", re.I)
COMMENTARY = re.compile(
    r"(?:(?:reactions?[:. ]+)?(?:wow|amazing|incredible|awesome)|"
    r"(?:teaser(?: and livestream)?[:. ]+)?(?:stay tuned(?: for more)?|tune in(?: for the big reveal)?))"
    r"[!. ]*", re.I)


def screen_reason(item, start):
    """Return a reason to defer deep analysis, or None when evidence is ambiguous."""
    kind, source = item.get("source_type"), item.get("source_id")
    paper = kind == "research" and source == "hf_papers"
    social = kind == "social_reference" and source in ("x", "reddit")
    if not (paper or social or kind == "github_repo"):
        return None
    via = item.get("discovered_via") or []
    if item.get("discussion_url") or len(via) > 1:
        return None
    snippet = (item.get("snippet") or "").strip()
    stamp = item.get("published_at")
    if social:
        # A teaser may also report an incident. Only discard a complete empty
        # reaction when the headline contains no independent information.
        title = item.get("title", "")
        if (via and stamp is None and COMMENTARY.fullmatch(snippet)
                and title in ("", snippet, f"X · {snippet}", f"Reddit · {snippet}")):
            return "commentary"
        return None
    if via and (not paper or via[0].get("source") != "Hugging Face · Daily Papers"):
        return None
    # Only these two collectors provide a creation/publication date distinct
    # from the date a project was found or a paper entered the daily list.
    published = publication_time(stamp)
    if published is not None and published < start:
        text = f"{item.get('title', '')} {snippet}"
        if CHANGE.search(text) or RISK.search(text):
            return None
        # A dated notice can be newer than the project. Its date only triggers
        # analysis. The editor still needs a source for the event and its date.
        for day in re.findall(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", text):
            try:
                if date.fromisoformat(day) >= start.date():
                    return None
            except ValueError:
                continue
        return "old_discovery"
    return None
