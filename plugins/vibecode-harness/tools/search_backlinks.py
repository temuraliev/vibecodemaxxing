"""Reconcile reported source/target pairs with supplied pages. Never request a URL."""

import re
from collections import defaultdict
from urllib.parse import urlsplit

from search_pages import link_url, parse_markup


def status_code(value):
    return value is None or type(value) is int and 100 <= value <= 599


def domain(value):
    if isinstance(value, str):
        name = value.rstrip(".").encode("idna").decode("ascii").lower()
        if "." in name and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", s) for s in name.split(".")):
            return name
    raise ValueError("Укажите подтверждённое имя хоста без пути и протокола")


def owned(url, domains):
    host = urlsplit(url).hostname
    return any(host == name or host.endswith("." + name) for name in domains)


def address(value, domains, *, external=False):
    url = link_url(value)
    if not url or owned(url, domains) == external:
        raise ValueError("Проверьте адрес и направление ссылки между сайтами")
    return url


def source_links(source, domains):
    if not isinstance(source, dict) or set(source) != {"url", "status", "html", "reported"}:
        raise ValueError("Для источника нужны url, status, html, reported")
    url = address(source["url"], domains, external=True)
    status, html = source["status"], source["html"]
    if not (status_code(status) and isinstance(source["reported"], list)
            and (html is None or isinstance(html, str))):
        raise ValueError("Проверьте статус, HTML и адреса из выгрузки")
    reported = {address(target, domains) for target in source["reported"]}
    found = defaultdict(list)
    if status is not None and status != 200:
        state = "source_unavailable"
    elif status is None or not html or not html.strip():
        state = "unverified"
    else:
        state = "inspected"
        for link in parse_markup(html).links(url):
            if owned(link["url"], domains):
                found[link["url"]].append(dict(anchor=link["anchor"], rel=link["rel"]))
    return url, state, reported, found


def review_backlinks(snapshot):
    hosts, targets, sources = snapshot["hosts"], snapshot["targets"], snapshot["sources"]
    if not (isinstance(hosts, list) and hosts and isinstance(targets, dict) and isinstance(sources, list)):
        raise ValueError("Проверьте список своих хостов, целевые адреса и источники")
    domains = {domain(name) for name in hosts}
    statuses = {}
    for value, code in targets.items():
        url = address(value, domains)
        if url in statuses or not status_code(code):
            raise ValueError("Повтор целевой страницы или неизвестный формат статуса")
        statuses[url] = code

    pairs, inspected = [], {}
    flags, referring = set(), set()
    for source in sources:
        url, state, reported, found = source_links(source, domains)
        if url in inspected:
            raise ValueError("Повтор страницы источника. Объедините её цели в один список")
        inspected[url] = state
        if state != "inspected":
            flags.add("incomplete")
        for target in sorted(reported | found.keys()):
            status = statuses.get(target)
            if target in found:
                presence = "observed"
                referring.add(urlsplit(url).hostname)
                if status is None:
                    flags.add("incomplete")
                elif status in (404, 410):
                    flags.add("blocked")
                elif status != 200:
                    flags.add("review")
            elif state == "inspected":
                presence = "not_in_snapshot"
                flags.add("review")
            else:
                presence = state
            pairs.append(dict(source=url, target=target, reported=target in reported, presence=presence,
                              placements=found.get(target, []), target_status=status))
    if not pairs:
        flags.add("incomplete")
    result = next((name for name in ("blocked", "incomplete", "review") if name in flags), "clear")
    return dict(date=snapshot["date"], status=result, sources=inspected, pairs=pairs,
                observed_pairs=sum(p["presence"] == "observed" for p in pairs), referring_hosts=len(referring))
